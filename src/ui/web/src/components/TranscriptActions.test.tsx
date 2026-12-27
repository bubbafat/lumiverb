import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/client")>();
  return { ...real, deleteTranscript: vi.fn(), uploadTranscript: vi.fn(), getAsset: vi.fn() };
});

import { ApiError, deleteTranscript, getAsset, uploadTranscript } from "../api/client";
import { NoTranscript, TranscriptActions } from "./TranscriptActions";

const remove = vi.mocked(deleteTranscript);
const upload = vi.mocked(uploadTranscript);
const read = vi.mocked(getAsset);

const SRT = "1\n00:00:00,000 --> 00:00:01,000\nhello\n";
/** The clip as the server has it just before its transcript goes. */
const shows = (source: string | null, srt: string | null = SRT) =>
  ({ asset_id: "ast_1", transcript_srt: srt, transcript_language: "en", transcript_source: source }) as never;

beforeEach(() => {
  remove.mockReset();
  upload.mockReset();
  read.mockReset();
  read.mockResolvedValue(shows("manual"));
});
afterEach(cleanup);

function actions(props: Partial<Parameters<typeof TranscriptActions>[0]> = {}) {
  const onChanged = vi.fn();
  render(
    <TranscriptActions assetId="ast_1" source="whisper" canEdit
      onDownload={vi.fn()} onChanged={onChanged} {...props} />,
  );
  return onChanged;
}

describe("TranscriptActions", () => {
  it("removes the machine's, saying it's the machine's", async () => {
    remove.mockResolvedValue(undefined);
    const onChanged = actions();
    fireEvent.click(screen.getByRole("button", { name: "Remove the machine's transcript for good" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("ast_1", "machine"));
    expect(onChanged).toHaveBeenCalled();
  });

  it("removing a person's says the machine makes one again", async () => {
    // Robert, Oct 9: one transcript, no machine copy kept under a person's.
    remove.mockResolvedValue(undefined);
    actions({ source: "manual" });
    const button = screen.getByRole("button", { name: "Remove your transcript (the machine makes one again)" });
    expect(button.textContent).toBe("Remove");
    fireEvent.click(button);
    await waitFor(() => expect(remove).toHaveBeenCalledWith("ast_1", "manual"));
    expect(screen.queryByText(/Use the machine's/)).toBeNull();
  });

  it("reads a person's transcript just before removing it, and hands it over to be put back", async () => {
    const order: string[] = [];
    read.mockImplementation(async () => (order.push("read"), shows("manual")));
    remove.mockImplementation(async () => void order.push("remove"));
    const onRemoved = vi.fn();
    const onChanged = actions({ source: "manual", onRemoved });
    fireEvent.click(screen.getByRole("button", { name: /Remove your transcript/ }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(order).toEqual(["read", "remove"]);
    expect(read).toHaveBeenCalledWith("ast_1");
    // Pressed with the keyboard (a click with no mouse press in it): Undo takes the focus.
    expect(onRemoved).toHaveBeenCalledWith({ srt: SRT, language: "en" }, true);
  });

  it("says when Remove was clicked with the mouse, so Undo leaves the focus alone", async () => {
    remove.mockResolvedValue(undefined);
    const onRemoved = vi.fn();
    actions({ source: "manual", onRemoved });
    fireEvent.click(screen.getByRole("button", { name: /Remove your transcript/ }), { detail: 1 });
    await waitFor(() => expect(onRemoved).toHaveBeenCalledWith({ srt: SRT, language: "en" }, false));
  });

  it("removes nothing when a person's transcript couldn't be read first", async () => {
    read.mockRejectedValue(new ApiError(503, "Try again in a moment"));
    const onRemoved = vi.fn();
    const onChanged = actions({ source: "manual", onRemoved });
    fireEvent.click(screen.getByRole("button", { name: /Remove your transcript/ }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't remove it: Try again in a moment");
    expect(remove).not.toHaveBeenCalled();
    expect(onRemoved).not.toHaveBeenCalled();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("offers nothing to put back when removing a person's failed", async () => {
    remove.mockRejectedValue(new ApiError(403, "Editor access required"));
    const onRemoved = vi.fn();
    actions({ source: "manual", onRemoved });
    fireEvent.click(screen.getByRole("button", { name: /Remove your transcript/ }));
    await screen.findByRole("alert");
    expect(onRemoved).not.toHaveBeenCalled();
  });

  it("offers nothing to put back for the machine's: it's removed for good", async () => {
    remove.mockResolvedValue(undefined);
    const onRemoved = vi.fn();
    const onChanged = actions({ onRemoved });
    fireEvent.click(screen.getByRole("button", { name: "Remove the machine's transcript for good" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(read).not.toHaveBeenCalled();
    expect(onRemoved).not.toHaveBeenCalled();
  });

  it("a transcript from before sources were kept is the machine's", async () => {
    remove.mockResolvedValue(undefined);
    actions({ source: null });
    fireEvent.click(screen.getByRole("button", { name: "Remove the machine's transcript for good" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("ast_1", "machine"));
  });

  it("can't be clicked twice while removing", async () => {
    let finish: () => void = () => {};
    remove.mockReturnValue(new Promise<void>((resolve) => (finish = resolve)));
    actions({ source: "manual" });
    const button = screen.getByRole("button", { name: /Remove your transcript/ });
    fireEvent.click(button);
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(button);
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
    expect(read).toHaveBeenCalledTimes(1);
    finish();
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
  });

  it("when it changed meanwhile, says nothing was removed and shows the new one", async () => {
    remove.mockRejectedValue(new ApiError(409, "The clip now shows the machine's transcript", "transcript_changed"));
    const onChanged = actions({ source: "manual" });
    fireEvent.click(screen.getByRole("button", { name: /Remove your transcript/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("nothing was removed");
    expect(onChanged).toHaveBeenCalled();
  });

  it("says when removing fails", async () => {
    remove.mockRejectedValue(new ApiError(403, "Editor access required"));
    const onChanged = actions();
    fireEvent.click(screen.getByRole("button", { name: "Remove the machine's transcript for good" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Editor access required");
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("offers only Download to someone who can't edit", () => {
    actions({ canEdit: false });
    expect(screen.getByRole("button", { name: "Download" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    expect(screen.queryByLabelText("Replace")).toBeNull();
  });

  it("says when replacing fails", async () => {
    upload.mockRejectedValue(new ApiError(400, "Invalid SRT format"));
    actions();
    const file = new File(["not srt"], "x.srt", { type: "text/plain" });
    fireEvent.change(screen.getByLabelText("Replace"), { target: { files: [file] } });
    expect((await screen.findByRole("alert")).textContent).toContain("Invalid SRT format");
  });
});

describe("NoTranscript", () => {
  it("lets an editor upload one", async () => {
    upload.mockResolvedValue(undefined as never);
    const onChanged = vi.fn();
    render(<NoTranscript assetId="ast_1" canEdit onChanged={onChanged} />);
    const file = new File(["1\n00:00:00,000 --> 00:00:01,000\nhi\n"], "x.srt", { type: "text/plain" });
    fireEvent.change(screen.getByLabelText("Upload SRT"), { target: { files: [file] } });
    await waitFor(() => expect(upload).toHaveBeenCalledWith("ast_1", expect.stringContaining("hi")));
    expect(onChanged).toHaveBeenCalled();
  });

  it("just says there's none to someone who can't edit", () => {
    render(<NoTranscript assetId="ast_1" canEdit={false} onChanged={vi.fn()} />);
    expect(screen.getByText("No transcript")).toBeTruthy();
    expect(screen.queryByLabelText("Upload SRT")).toBeNull();
  });
});
