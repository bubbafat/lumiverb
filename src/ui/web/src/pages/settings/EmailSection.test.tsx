import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import EmailSection, { emailHasProblem } from "./EmailSection";
import type { EmailSettings } from "../../api/client";
import type { PluginSetting } from "../../api/types";

const fetchMock = vi.fn();
let serverAdmin = true;
let state: EmailSettings;
let refusal: { status: number; code: string; message: string; details: unknown } | null = null;
let tested: { to: string; sent: boolean; why: string | null };
const sent: { method: string; path: string; body: Record<string, unknown> }[] = [];

function setting(over: Partial<PluginSetting> & Pick<PluginSetting, "key" | "type" | "label">): PluginSetting {
  return { help: "", default: "", value: null, set: false, choices: [], scope: "server", advanced: false,
           remakes: false, editable: true, ...over };
}

function email(over: Partial<EmailSettings> = {}): EmailSettings {
  return {
    sender: null, from_address: "", from_name: "Lumiverb", problem: null, running: null, last_at: null,
    last_error: null, links_open_at: "https://photos.example.com", links_only_here: false, env_unused: false,
    default_sender: "smtp",
    senders: [
      { plugin_id: "resend", title: "Resend", description: "An email service.", author: "Lumiverb", homepage: null,
        settings: [setting({ key: "api_key", type: "secret", label: "API key", required: true })] },
      { plugin_id: "smtp", title: "SMTP", description: "A mail server.", author: "Lumiverb", homepage: null,
        settings: [
          setting({ key: "host", type: "text", label: "Mail server", value: "", required: true }),
          setting({ key: "port", type: "int", label: "Port", default: 587, value: 587, minimum: 1, maximum: 65535 }),
          setting({ key: "password", type: "secret", label: "Password", set: true }),
        ] },
    ],
    ...over,
  };
}

const RESEND = { sender: "resend", from_address: "noreply@example.com", running: { state: "ready" as const } };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

beforeEach(() => {
  state = email();
  tested = { to: "ada@example.com", sent: true, why: null };
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    sent.push({ method, path, body });
    if (path === "/me") return json({ email: "ada@example.com", role: "admin", server_admin: serverAdmin });
    if (path === "/system/email" && method === "GET") return json(state);
    if (path === "/system/email" && method === "PUT") {
      if (refusal) {
        const { status, ...error } = refusal;
        return json({ error }, status);
      }
      state = { ...state, sender: body.sender, ...(body.sender ? { from_address: body.from_address,
        from_name: body.from_name, running: { state: "starting" } } : { running: null }) };
      return json(state);
    }
    if (path === "/system/email/test") return json(tested);
    return json({}, 404);
  });
});

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  serverAdmin = true;
  refusal = null;
  sent.length = 0;
});

function show() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><EmailSection /></MemoryRouter>
    </QueryClientProvider>,
  );
}

const puts = () => sent.filter((s) => s.method === "PUT").map((s) => s.body);
const save = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
const pick = (id: string) => fireEvent.change(screen.getByLabelText("Send with"), { target: { value: id } });
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("Settings › Email", () => {
  it("is off until one is set up, offers SMTP first, and says it's starting", async () => {
    show();
    expect(await screen.findByText("Email is off.")).toBeTruthy();
    const list = screen.getByLabelText("Send with") as HTMLSelectElement;
    expect([list.value, ...Array.from(list.options, (o) => o.text)]).toEqual(["smtp", "Resend", "SMTP"]);
    expect(screen.getByLabelText("Mail server")).toBeTruthy();
    for (const name of ["Send me a test email", "Turn off"]) expect(screen.queryByRole("button", { name })).toBeNull();
    pick("resend");
    expect(screen.queryByLabelText("Mail server")).toBeNull();
    type("API key", "re_1");
    type("From address", "noreply@example.com");
    fireEvent.click(save());
    expect(await screen.findByText("Starting…")).toBeTruthy();
    expect(puts()).toEqual([{ sender: "resend", from_address: "noreply@example.com", from_name: "Lumiverb",
                              settings: { api_key: "re_1" } }]);
    expect((screen.getByRole("button", { name: "Send me a test email" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByLabelText("API key") as HTMLInputElement).value, "a saved key isn't kept in the page").toBe("");
  });

  it("keeps what's typed for each while they're compared, and sends only the chosen one's", async () => {
    show();
    await screen.findByLabelText("Send with");
    type("Mail server", "smtp.example.com");
    type("Port", "465");
    pick("resend");
    type("API key", "re_1");
    pick("smtp");
    expect((screen.getByLabelText("Mail server") as HTMLInputElement).value).toBe("smtp.example.com");
    // One it can do without can be taken away; the change is sent with the rest.
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.getByPlaceholderText("Cleared once you save")).toBeTruthy();
    fireEvent.click(save());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].settings).toEqual({ host: "smtp.example.com", port: 465, password: null });
  });

  it("says what's wrong beside its field", async () => {
    show();
    await screen.findByLabelText("Send with");
    pick("resend");
    refusal = { status: 422, code: "invalid_from", message: "Enter the address email comes from.",
                details: { field: "from_address" } };
    fireEvent.click(save());
    expect((await screen.findByRole("alert")).textContent).toBe("Enter the address email comes from.");
    expect(screen.getByLabelText("From address").getAttribute("aria-invalid")).toBe("true");
    refusal = { status: 422, code: "invalid_settings", message: "More.", details: { errors: { api_key: "It's needed" } } };
    fireEvent.click(save());
    expect(await screen.findByText("It's needed")).toBeTruthy();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    refusal = { status: 500, code: "internal", message: "Something went wrong.", details: {} };
    fireEvent.click(save());
    expect(await screen.findByText("Something went wrong.")).toBeTruthy();
  });

  it("sends a test to whoever asks, and says why one didn't go", async () => {
    state = email(RESEND);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Send me a test email" }));
    expect((await screen.findByRole("status")).textContent).toContain("Sent to ada@example.com.");
    tested = { to: "ada@example.com", sent: false, why: "Resend answered: The domain is not verified." };
    fireEvent.click(screen.getByRole("button", { name: "Send me a test email" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The domain is not verified.");
    expect(within(alert).getByRole("link", { name: "Help" }).getAttribute("href"))
      .toBe("https://docs.lumiverb.io/email.html#if-no-email-comes");
  });

  it("forgets how the last test went once something else is chosen", async () => {
    state = email(RESEND);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Send me a test email" }));
    expect(await screen.findByText(/^Sent to ada@example.com/)).toBeTruthy();
    pick("smtp");
    type("Mail server", "smtp.example.com");
    fireEvent.click(save());
    expect(await screen.findByText("Starting…")).toBeTruthy();
    expect(screen.queryByText(/^Sent to ada@example.com/)).toBeNull();
  });

  it("is turned off without a word of its settings", async () => {
    state = email(RESEND);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Turn off" }));
    expect(await screen.findByText("Email is off.")).toBeTruthy();
    expect(puts()).toEqual([{ sender: null }]);
    expect(screen.queryByRole("button", { name: "Send me a test email" })).toBeNull();
  });

  it("says when its links are no use to anyone else", async () => {
    state = email({ ...RESEND, links_open_at: "http://localhost:6464", links_only_here: true });
    show();
    expect((await screen.findByRole("link", { name: "Let other devices in" })).getAttribute("href")).toBe("/settings/network");
    cleanup();
    state = email({ ...RESEND, links_open_at: null });
    show();
    expect(await screen.findByText(/doesn't know its own address/)).toBeTruthy();
  });

  it("says one that's gone can't send, and lets another be chosen", async () => {
    state = email({ sender: "pigeon", problem: "The plug-in pigeon isn't installed, or doesn't send email", env_unused: true });
    show();
    expect((await screen.findByRole("alert")).textContent).toContain("pigeon isn't installed");
    expect((screen.getByLabelText("Send with") as HTMLSelectElement).value).toBe("smtp");
    expect(save().disabled, "another can be saved in its place").toBe(false);
    expect(screen.getByRole("button", { name: "Turn off" })).toBeTruthy();
    expect(screen.getByText(/lines in this server's env file aren't used any more/)).toBeTruthy();
  });

  it("says so when none is installed", async () => {
    state = email({ senders: [], default_sender: null });
    show();
    expect(await screen.findByText(/No plug-in that sends email is installed/)).toBeTruthy();
    expect(screen.queryByLabelText("Send with")).toBeNull();
  });

  it("is a server admin's", async () => {
    serverAdmin = false;
    show();
    expect(await screen.findByText("Only a server admin sets up email.")).toBeTruthy();
    expect(sent.map((s) => s.path)).not.toContain("/system/email");
  });
});

it("is flagged in Settings when it can't send, or the last one didn't go", () => {
  expect(emailHasProblem(undefined)).toBe(false);
  expect(emailHasProblem(email())).toBe(false);
  expect(emailHasProblem(email({ ...RESEND, running: { state: "starting" } }))).toBe(false);
  for (const state of ["stopped", "off", "not_running"] as const) {
    expect(emailHasProblem(email({ ...RESEND, running: { state } }))).toBe(true);
  }
  expect(emailHasProblem(email({ ...RESEND, links_open_at: null }))).toBe(true);
  expect(emailHasProblem(email({ links_open_at: null })), "off is a choice").toBe(false);
  expect(emailHasProblem(email({ ...RESEND, last_error: "No." }))).toBe(true);
  expect(emailHasProblem(email({ sender: "resend", problem: "No key" }))).toBe(true);
});
