import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import ApiKeysSection from "./ApiKeysSection";

const fetchMock = vi.fn();
const minutesAgo = (m: number) => new Date(Date.now() - m * 60_000).toISOString();
const KEY = "lv_01M53_new-key";
const daysFromNow = (d: number) => new Date(Date.now() + d * 24 * 3600_000).toISOString();
let role = "admin";
let idleDays: number | null = null;
let endsAt: string | null = null;
const patches: unknown[] = [];
const PASSWORD = "correct horse battery";
const asked: unknown[] = [];
let held = false;

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

/** The browser's copy command, copying or not. */
function copyCommand(works: boolean) {
  const exec = vi.fn(() => works);
  Object.defineProperty(document, "execCommand", { value: exec, configurable: true });
  return exec;
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/v1/me")) return json({ email: "a@b.c", role });
    if (url.endsWith("/v1/keys") && (init?.method ?? "GET") === "GET") {
      return json({
        keys: [
          { key_id: "k1", label: "laptop", role: "editor", created_at: minutesAgo(3 * 24 * 60), last_used_at: minutesAgo(5),
            ends_at: endsAt },
        ],
      });
    }
    if (url.endsWith("/v1/tenant/settings") && (init?.method ?? "GET") === "GET") return json({ key_idle_days: idleDays });
    if (url.endsWith("/v1/tenant/settings")) {
      const body = JSON.parse(String(init?.body));
      patches.push(body);
      // The server's rule (routers/tenant.py): turning them on ends the old script's key, so it asks first.
      if (body.key_idle_days !== null && !body.confirm_end_keys) {
        return json({ error: { code: "keys_would_end", message: "…",
                               details: { key_idle_days: body.key_idle_days,
                                          keys: [{ key_id: "k9", label: "old script", role: "editor", last_used_at: null }] } } },
                    409);
      }
      idleDays = body.key_idle_days;
      return json({ key_idle_days: idleDays });
    }
    if (url.endsWith("/v1/keys")) {
      const body = JSON.parse(String(init?.body));
      asked.push(body);
      // The server's rule (routers/auth.py check_password).
      if (held) return json({ error: { code: "error", message: "Too many requests. Please try again later.", details: {} } }, 429);
      if (body.label === "scheduler") {
        return json({ error: { code: "scheduler_label", message: "That label is Lumiverb's own.", details: {} } }, 400);
      }
      if (body.current_password !== PASSWORD) {
        return json({ error: { code: "wrong_password", message: "That isn't your current password.", details: {} } }, 400);
      }
      return json({ key_id: "k2", label: "cli", role: "admin", last_used_at: null, created_at: minutesAgo(0),
                    plaintext: KEY });
    }
    return new Response("{}", { status: 404 });
  });
  // A page over plain http on the network (a Mac's install by its name): no Clipboard API.
  Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
});

afterEach(() => {
  role = "admin";
  idleDays = null;
  endsAt = null;
  patches.length = 0;
  asked.length = 0;
  held = false;
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ApiKeysSection />
    </QueryClientProvider>,
  );
}

function fill(label: string, password: string) {
  fireEvent.change(screen.getByLabelText("Label"), { target: { value: label } });
  fireEvent.change(screen.getByLabelText("Your password"), { target: { value: password } });
}

const value = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;

async function createKey() {
  renderSection();
  fill("cli", PASSWORD);
  fireEvent.click(screen.getByRole("button", { name: "Create key" }));
  expect(await screen.findByText(KEY)).toBeTruthy();
}

describe("ApiKeysSection", () => {
  it("makes a key only with your password, and keeps it nowhere once made", async () => {
    renderSection();
    const create = screen.getByRole("button", { name: "Create key" }) as HTMLButtonElement;
    fill("cli", "");
    expect(create.disabled).toBe(true);
    expect(screen.getByLabelText("Your password").getAttribute("autocomplete")).toBe("current-password");
    fill("cli", PASSWORD);
    fireEvent.click(create);
    expect(await screen.findByText(KEY)).toBeTruthy();
    expect(asked).toEqual([{ label: "cli", current_password: PASSWORD }]);
    expect([value("Label"), value("Your password")]).toEqual(["", ""]);
  });

  it("says a wrong password under it, clearing nothing and signing nobody out", async () => {
    const signedOut = vi.spyOn(Storage.prototype, "removeItem");
    renderSection();
    fill("cli", "not it");
    await screen.findByRole("option", { name: "Viewer" });  // once it knows your role
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "viewer" } });
    fireEvent.click(screen.getByRole("button", { name: "Create key" }));
    const said = await screen.findByRole("alert");
    expect(said.textContent).toBe("That isn't your current password.");
    const field = screen.getByLabelText("Your password");
    expect(field.getAttribute("aria-invalid")).toBe("true");
    expect(field.getAttribute("aria-describedby")).toBe(said.id);
    expect([value("Label"), value("Role"), value("Your password")]).toEqual(["cli", "viewer", "not it"]);
    expect(signedOut).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: PASSWORD } });
    fireEvent.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByText(KEY)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says to wait once too many were tried", async () => {
    held = true;
    renderSection();
    fill("cli", PASSWORD);
    fireEvent.click(screen.getByRole("button", { name: "Create key" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Wait a while (up to 15 minutes)");
  });

  it("says any other refusal once, not as the password's", async () => {
    renderSection();
    fill("scheduler", PASSWORD);
    fireEvent.click(screen.getByRole("button", { name: "Create key" }));
    expect((await screen.findByRole("alert")).textContent).toBe("That label is Lumiverb's own.");
    expect(screen.getByLabelText("Your password").getAttribute("aria-invalid")).toBe("false");
  });

  it("spells out when a key was made and last used", async () => {
    renderSection();
    expect(await screen.findByText("3 days ago")).toBeTruthy();
    expect(screen.getByText("5 minutes ago")).toBeTruthy();
  });

  it("says when a key ends unless it's used", async () => {
    idleDays = 90;
    endsAt = daysFromNow(89);
    renderSection();
    expect(await screen.findByText(`Ends ${new Date(endsAt).toLocaleDateString()} unless used`)).toBeTruthy();
  });

  it("lets an admin end unused keys, asking first when some would end at once", async () => {
    renderSection();
    const on = await screen.findByRole("checkbox");
    expect((on as HTMLInputElement).checked).toBe(false);
    fireEvent.click(on);
    expect((screen.getByLabelText("Days unused") as HTMLInputElement).value).toBe("90");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const asked = await screen.findByRole("alertdialog", { name: "End them now?" });
    expect(asked.textContent).toContain("1 key hasn't been used for longer than 90 days");
    expect(asked.textContent).toContain("old script");
    expect(idleDays).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save and end them" }));
    expect(await screen.findByText("Saved")).toBeTruthy();
    expect(patches).toEqual([{ key_idle_days: 90 }, { key_idle_days: 90, confirm_end_keys: true }]);
    expect(idleDays).toBe(90);
  });

  it("refuses days it can't use", async () => {
    renderSection();
    fireEvent.click(await screen.findByRole("checkbox"));
    fireEvent.change(screen.getByLabelText("Days unused"), { target: { value: "0" } });
    expect(screen.getByRole("alert").textContent).toContain("from 1 to 3,650");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("tells someone who isn't an admin what it is", async () => {
    role = "editor";
    idleDays = 30;
    renderSection();
    expect(await screen.findByText("A key ends once nobody has used it for 30 days.")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("copies a new key with one click, no dialog, where the page can't use the Clipboard API", async () => {
    const prompt = vi.spyOn(window, "prompt");
    const exec = copyCommand(true);
    await createKey();
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeTruthy();
    expect(exec).toHaveBeenCalledWith("copy");
    expect(prompt).not.toHaveBeenCalled();
  });

  it("selects the key to copy by hand, and says so, when the browser won't copy at all", async () => {
    const prompt = vi.spyOn(window, "prompt");
    copyCommand(false);
    await createKey();
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    expect(await screen.findByText(/the key is selected, so press ⌘C/)).toBeTruthy();
    expect(window.getSelection()?.toString()).toBe(KEY);
    expect(prompt).not.toHaveBeenCalled();
  });
});
