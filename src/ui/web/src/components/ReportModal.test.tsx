import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { setApiKey } from "../api/client";
import { ReportModal } from "./ReportModal";

const onClose = vi.fn();
const fetched = vi.fn();
vi.stubGlobal("fetch", fetched);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

function open(page = { publicProjectId: "col_1" } as { publicProjectId?: string; publicLibraryId?: string }) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ReportModal what="photo" assetId="ast_1" page={page} onClose={onClose} />
    </QueryClientProvider>,
  );
}

const send = () => screen.getByRole("button", { name: "Send" });

describe("ReportModal", () => {
  it("sends the reason and the note from the page it's seen on, as nobody", async () => {
    setApiKey("someone");
    fetched.mockResolvedValue(new Response(null, { status: 204 }));
    open();
    expect(screen.getByRole("dialog", { name: "Report this photo" })).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("I'm in this")); // the keyboard's already there
    expect((send() as HTMLButtonElement).disabled).toBe(true); // a reason first
    fireEvent.click(screen.getByLabelText("It's mine"));
    fireEvent.change(screen.getByLabelText("Anything to add? (optional)"), { target: { value: "From my site" } });
    fireEvent.click(send());
    expect((await screen.findByRole("status")).textContent).toBe("Thanks. An admin will look at it.");
    const [url, asked] = fetched.mock.calls[0];
    expect(url).toBe("/v1/public/reports?public_project_id=col_1");
    expect(JSON.parse(asked.body)).toEqual({ asset_id: "ast_1", reason: "mine", note: "From my site" });
    expect(Object.keys(asked.headers)).toEqual(["Content-Type"]);
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("says a library's page, and that it couldn't be sent, keeping what was typed", async () => {
    fetched.mockRejectedValue(new TypeError("Failed to fetch"));
    open({ publicLibraryId: "lib_1" });
    fireEvent.click(screen.getByLabelText("I'm in this"));
    fireEvent.change(screen.getByLabelText("Anything to add? (optional)"), { target: { value: "Please" } });
    fireEvent.click(send());
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't send it. Try again.");
    expect(fetched.mock.calls[0][0]).toBe("/v1/public/reports?public_library_id=lib_1");
    expect((screen.getByLabelText("Anything to add? (optional)") as HTMLTextAreaElement).value).toBe("Please");
    await waitFor(() => expect((send() as HTMLButtonElement).disabled).toBe(false));
  });

  it("closes on Escape, sending nothing", () => {
    open();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(fetched).not.toHaveBeenCalled();
  });
});
