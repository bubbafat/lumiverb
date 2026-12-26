import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { API_KEY_STORAGE_KEY, ApiError, changePassword, createAccount, updateUserRole } from "../api/client";
import PasswordWindow from "./PasswordWindow";

const PASSWORD = "correct horse battery";
const token = (sub: string, more: Record<string, unknown> = {}) =>
  `h.${btoa(JSON.stringify({ sub, tenant_id: "t1", ...more }))}.s`;
const MINE = token("me");
const REMEMBERED = token("me", { pw: true });

/** What each request asked of the server: its path, token and body. */
const sent: { path: string; token: string; body: unknown }[] = [];
let held = false;

function refuse(status: number, code: string, message: string) {
  return new Response(JSON.stringify({ error: { code, message, details: {} } }), { status });
}

/** The server's rule (routers/auth.py check_password): every change here gives more. */
function serve(url: string, init: RequestInit = {}) {
  const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
  const bearer = String((init.headers as Record<string, string>).Authorization).replace("Bearer ", "");
  sent.push({ path: url.replace("/v1", ""), token: bearer, body });
  if (!(bearer === REMEMBERED && !url.endsWith("/me/password"))) {
    if (!body?.current_password) return refuse(400, "password_needed", "Type your password to do this.");
    if (held) return refuse(429, "error", "Too many requests. Please try again later.");
    if (body.current_password !== PASSWORD) return refuse(400, "wrong_password", "That isn't your current password.");
  }
  if (url.endsWith("/me/password/remember")) {
    return new Response(JSON.stringify({ access_token: REMEMBERED, token_type: "bearer", expires_in: 3600 }));
  }
  if (body?.role === "nobody") return refuse(409, "last_admin", "Someone has to be an admin.");
  return new Response(JSON.stringify({ user_id: url.split("/").pop(), role: body?.role }));
}

beforeEach(() => {
  localStorage.setItem(API_KEY_STORAGE_KEY, MINE);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => serve(url, init)));
});

afterEach(() => {
  cleanup();
  sent.length = 0;
  held = false;
  localStorage.clear();
  vi.unstubAllGlobals();
});

const field = () => screen.getByLabelText("Your password") as HTMLInputElement;
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

async function give(password: string) {
  await screen.findByRole("dialog", { name: "Confirm it's you" });
  fireEvent.change(field(), { target: { value: password } });
  press("Continue");
}

describe("PasswordWindow", () => {
  it("asks for the password a change needs and sends the change again with it", async () => {
    render(<PasswordWindow />);
    expect(screen.queryByRole("dialog")).toBeNull();
    const change = updateUserRole("u1", "admin");
    await screen.findByRole("dialog", { name: "Confirm it's you" });
    // Not the moment it appears: on a busy machine the focus comes just after.
    await waitFor(() => expect(document.activeElement).toBe(field()));
    expect(field().getAttribute("autocomplete")).toBe("current-password");
    expect((screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement).disabled).toBe(true);
    await give(PASSWORD);
    expect(await change).toEqual({ user_id: "u1", role: "admin" });
    expect(sent.map((r) => r.body)).toEqual([{ role: "admin" }, { role: "admin", current_password: PASSWORD }]);
    expect(localStorage.getItem(API_KEY_STORAGE_KEY)).toBe(MINE);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("stays open while it's the password that's refused, saying so under it", async () => {
    render(<PasswordWindow />);
    const change = updateUserRole("u1", "admin");
    await give("not it");
    const said = await screen.findByRole("alert");
    expect(said.textContent).toBe("That isn't your current password.");
    expect(field().getAttribute("aria-invalid")).toBe("true");
    expect(field().getAttribute("aria-describedby")).toBe(said.id);
    expect(field().value).toBe("not it");
    held = true;
    await give(PASSWORD);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Wait a while (up to 15 minutes)"));
    held = false;
    await give(PASSWORD);
    expect(await change).toEqual({ user_id: "u1", role: "admin" });
  });

  it("isn't asked again once \"don't ask again\" is ticked", async () => {
    render(<PasswordWindow />);
    const change = updateUserRole("u1", "admin");
    await screen.findByRole("dialog");
    const tick = screen.getByRole("checkbox", { name: "Don't ask again until I sign out" }) as HTMLInputElement;
    expect(tick.checked).toBe(false);
    fireEvent.click(tick);
    await give(PASSWORD);
    await change;
    expect(sent.map((r) => [r.path, r.token])).toEqual([
      ["/users/u1", MINE], ["/me/password/remember", MINE], ["/users/u1", REMEMBERED]]);
    expect(localStorage.getItem(API_KEY_STORAGE_KEY)).toBe(REMEMBERED);
    await updateUserRole("u2", "admin");
    expect(sent[sent.length - 1]).toEqual({ path: "/users/u2", token: REMEMBERED, body: { role: "admin" } });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("remembers nothing for a wrong password", async () => {
    render(<PasswordWindow />);
    void updateUserRole("u1", "admin");
    await screen.findByRole("dialog");
    fireEvent.click(screen.getByRole("checkbox"));
    await give("not it");
    expect((await screen.findByRole("alert")).textContent).toBe("That isn't your current password.");
    expect(sent.map((r) => r.path)).toEqual(["/users/u1", "/me/password/remember"]);
    expect(localStorage.getItem(API_KEY_STORAGE_KEY)).toBe(MINE);
  });

  it("closes on any other answer, which is the form's to show", async () => {
    render(<PasswordWindow />);
    const change = updateUserRole("u1", "nobody").catch((e: unknown) => e);
    await give(PASSWORD);
    expect(await change).toMatchObject({ status: 409, code: "last_admin" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("changes nothing when it's cancelled, by its button or Escape", async () => {
    render(<PasswordWindow />);
    for (const cancel of [() => press("Cancel"), () => fireEvent.keyDown(field(), { key: "Escape" })]) {
      sent.length = 0;
      const change = updateUserRole("u1", "admin").catch((e: unknown) => e);
      await screen.findByRole("dialog");
      cancel();
      const refused = await change;
      expect(refused).toBeInstanceOf(ApiError);
      expect(refused).toMatchObject({ code: "password_not_given", message: "It needed your password, so nothing changed." });
      expect(sent).toHaveLength(1);
      expect(screen.queryByRole("dialog")).toBeNull();
    }
  });

  it("asks for two changes one after the other, each in a window of its own", async () => {
    render(<PasswordWindow />);
    const first = updateUserRole("u1", "admin");
    const second = createAccount("Studio", "b@example.com");
    await give(PASSWORD);
    expect(await first).toMatchObject({ user_id: "u1" });
    await waitFor(() => expect(field().value).toBe(""));
    await give(PASSWORD);
    await second;
    expect(sent[sent.length - 1].body).toEqual({ name: "Studio", email: "b@example.com", current_password: PASSWORD });
  });

  it("keeps its keys to itself: the page's shortcuts don't hear them", async () => {
    const heard = vi.fn();
    window.addEventListener("keydown", heard);
    render(<PasswordWindow />);
    void updateUserRole("u1", "admin").catch(() => undefined);
    await screen.findByRole("dialog");
    fireEvent.keyDown(field(), { key: "?" });
    fireEvent.keyDown(field(), { key: "Escape" });
    window.removeEventListener("keydown", heard);
    expect(heard).not.toHaveBeenCalled();
  });

  it("leaves the password's own page to say what it needs", async () => {
    render(<PasswordWindow />);
    await expect(changePassword("", "a new long password")).rejects.toMatchObject({ code: "password_needed" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("isn't there to ask: the form shows the server's words", async () => {
    await expect(updateUserRole("u1", "admin")).rejects.toMatchObject({ code: "password_needed",
                                                                         message: "Type your password to do this." });
  });
});
