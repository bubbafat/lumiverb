import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import ResetPasswordPage from "./ResetPasswordPage";

const fetchMock = vi.fn();

let posted: { token: string; password: string } | null = null;
let answer: Response | Promise<Response>;

beforeEach(() => {
  posted = null;
  answer = new Response(JSON.stringify({ api_keys_revoked: 0 }), { status: 200 });
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === "/v1/auth/reset-password" && init?.method === "POST") {
      posted = JSON.parse(String(init.body));
      return answer;
    }
    return new Response("{}", { status: 404 });
  });
});

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

/** The router's own address, as the page leaves it. */
function Where() {
  const { pathname, search, hash } = useLocation();
  return <output data-testid="where">{pathname + search + hash}</output>;
}

/** Pasting a link into the address bar while the page is open: only the part after # changes. */
function Paste({ link }: { link: string }) {
  const navigate = useNavigate();
  return <button onClick={() => navigate(link)}>Paste the link</button>;
}

function at(path: string, pasted = "/reset-password#token=tok-pasted") {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="/reset-password"
          element={
            <>
              <ResetPasswordPage />
              <Where />
              <Paste link={pasted} />
            </>
          }
        />
        <Route path="/forgot-password" element={<p>Forgot password</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

function resetWith(password: string, path = "/reset-password?token=tok-from-the-link") {
  at(path);
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Set new password" }));
}

describe("ResetPasswordPage", () => {
  it("sets the new password from the link", async () => {
    resetWith("correct horse battery");
    expect(await screen.findByText("Password updated. You can now sign in.")).toBeTruthy();
    expect(posted).toEqual({ token: "tok-from-the-link", password: "correct horse battery" });
    expect(screen.queryByText(/API key/)).toBeNull();
  });

  it("says the API keys they made were revoked", async () => {
    answer = new Response(JSON.stringify({ api_keys_revoked: 2 }), { status: 200 });
    resetWith("correct horse battery");
    expect(
      await screen.findByText("The 2 API keys you made were revoked. Make new ones in Settings › API Keys."),
    ).toBeTruthy();
  });

  it("says so for one key", async () => {
    answer = new Response(JSON.stringify({ api_keys_revoked: 1 }), { status: 200 });
    resetWith("correct horse battery");
    expect(
      await screen.findByText("The API key you made was revoked. Make a new one in Settings › API Keys."),
    ).toBeTruthy();
  });

  it("says a used or expired link won't do", async () => {
    answer = new Response(JSON.stringify({ error: { code: "bad_request", message: "x", details: {} } }), { status: 400 });
    resetWith("correct horse battery");
    expect(await screen.findByText("This reset link is invalid, expired, or already used.")).toBeTruthy();
  });

  it("reads the token after #, where it never reaches the server", async () => {
    resetWith("correct horse battery", "/reset-password#token=tok-after-the-hash");
    expect(await screen.findByText("Password updated. You can now sign in.")).toBeTruthy();
    expect(posted).toEqual({ token: "tok-after-the-hash", password: "correct horse battery" });
    expect(screen.getByTestId("where").textContent).toBe("/reset-password");
  });

  it("takes the token out of the router's address, from the query too", async () => {
    at("/reset-password?token=tok-from-the-link");
    expect((await screen.findByTestId("where")).textContent).toBe("/reset-password");
    expect(screen.getByLabelText("New password")).toBeTruthy();
  });

  it("without its token, says to copy the whole link and offers a new one", async () => {
    at("/reset-password?from=elsewhere");
    expect(await screen.findByText(/missing its last part/)).toBeTruthy();
    expect(screen.queryByLabelText("New password")).toBeNull();
    expect(screen.getByTestId("where").textContent).toBe("/reset-password?from=elsewhere");
    fireEvent.click(screen.getByRole("link", { name: "Request a new link" }));
    expect(await screen.findByText("Forgot password")).toBeTruthy();
  });

  it("prefers the token after # when a link has both", async () => {
    resetWith("correct horse battery", "/reset-password?token=tok-in-the-query#token=tok-after-the-hash");
    expect(await screen.findByText("Password updated. You can now sign in.")).toBeTruthy();
    expect(posted).toEqual({ token: "tok-after-the-hash", password: "correct horse battery" });
    expect(screen.getByTestId("where").textContent).toBe("/reset-password");
  });

  it("reads a link pasted in while the page is open, and forgets what the old one was told", async () => {
    answer = new Response(JSON.stringify({ error: { code: "bad_request", message: "x", details: {} } }), { status: 400 });
    resetWith("correct horse battery");
    expect(await screen.findByText("This reset link is invalid, expired, or already used.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Paste the link" }));
    await waitFor(() => expect(screen.queryByText("This reset link is invalid, expired, or already used.")).toBeNull());
    expect(screen.getByTestId("where").textContent).toBe("/reset-password");
    answer = new Response(JSON.stringify({ api_keys_revoked: 0 }), { status: 200 });
    fireEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByText("Password updated. You can now sign in.")).toBeTruthy();
    expect(posted).toEqual({ token: "tok-pasted", password: "correct horse battery" });
  });

  it("shows the form again for a link pasted in after a reset went through", async () => {
    answer = new Response(JSON.stringify({ api_keys_revoked: 2 }), { status: 200 });
    resetWith("correct horse battery");
    expect(await screen.findByText("Password updated. You can now sign in.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Paste the link" }));
    expect(await screen.findByLabelText("New password")).toBeTruthy();
    expect(screen.queryByText("Password updated. You can now sign in.")).toBeNull();
    expect(screen.queryByText(/API keys you made/)).toBeNull();
  });

  it("doesn't put an old link's late failure on the one pasted in since", async () => {
    let answerOld!: (r: Response) => void;
    answer = new Promise<Response>((resolve) => (answerOld = resolve));
    resetWith("correct horse battery");
    await waitFor(() => expect(posted?.token).toBe("tok-from-the-link"));
    fireEvent.click(screen.getByRole("button", { name: "Paste the link" }));
    answerOld(new Response(JSON.stringify({ error: { code: "bad_request", message: "x", details: {} } }), { status: 400 }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Set new password" }).hasAttribute("disabled")).toBe(false),
    );
    expect(screen.queryByText("This reset link is invalid, expired, or already used.")).toBeNull();
    answer = new Response(JSON.stringify({ api_keys_revoked: 0 }), { status: 200 });
    fireEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByText("Password updated. You can now sign in.")).toBeTruthy();
    expect(posted).toEqual({ token: "tok-pasted", password: "correct horse battery" });
  });

  it("says so when the old link's reset goes through after another is pasted in", async () => {
    // That set the password and ended the person's other unused links: what's true is that it went through.
    let answerOld!: (r: Response) => void;
    answer = new Promise<Response>((resolve) => (answerOld = resolve));
    resetWith("correct horse battery");
    await waitFor(() => expect(posted?.token).toBe("tok-from-the-link"));
    fireEvent.click(screen.getByRole("button", { name: "Paste the link" }));
    answerOld(new Response(JSON.stringify({ api_keys_revoked: 0 }), { status: 200 }));
    expect(await screen.findByText("Password updated. You can now sign in.")).toBeTruthy();
  });

  it("still says when the link pasted in doesn't work", async () => {
    answer = new Response(JSON.stringify({ error: { code: "bad_request", message: "x", details: {} } }), { status: 400 });
    at("/reset-password");
    fireEvent.click(screen.getByRole("button", { name: "Paste the link" }));
    fireEvent.change(await screen.findByLabelText("New password"), { target: { value: "correct horse battery" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "correct horse battery" } });
    fireEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByText("This reset link is invalid, expired, or already used.")).toBeTruthy();
    expect(posted?.token).toBe("tok-pasted");
  });
});
