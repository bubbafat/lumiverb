import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/client")>();
  return { ...real, createSavedView: vi.fn() };
});

import { ApiError, createSavedView } from "../api/client";
import type { SavedViewItem } from "../api/client";
import { SaveSearchModal } from "./SaveSearchModal";

const create = vi.mocked(createSavedView);
const search = "f=camera_make%3ACanon&sort=taken_at";

beforeEach(() => {
  create.mockReset();
});
afterEach(cleanup);

let unmount = () => {};
let client = new QueryClient();

function modal() {
  const onClose = vi.fn();
  client = new QueryClient();
  ({ unmount } = render(
    <QueryClientProvider client={client}>
      <SaveSearchModal queryParams={search} onClose={onClose} />
    </QueryClientProvider>,
  ));
  return onClose;
}

function name(value: string) {
  fireEvent.change(screen.getByPlaceholderText("Search name"), { target: { value } });
}

describe("SaveSearchModal", () => {
  it("saves the search under its name and closes", async () => {
    create.mockResolvedValue({ view_id: "view_1" } as SavedViewItem);
    const onClose = modal();
    name("  Canon  ");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(create).toHaveBeenCalledWith("Canon", search);
  });

  it("says why the server refused, and keeps the dialog and the name", async () => {
    create.mockRejectedValue(new ApiError(422, "Name is required"));
    const onClose = modal();
    name("Canon");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't save: Name is required");
    expect(onClose).not.toHaveBeenCalled();
    expect((screen.getByPlaceholderText("Search name") as HTMLInputElement).value).toBe("Canon");
    // Save is offered again, for another try.
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("says when the server can't be reached", async () => {
    create.mockRejectedValue(new TypeError("Load failed"));
    const onClose = modal();
    name("Canon");
    fireEvent.keyDown(screen.getByPlaceholderText("Search name"), { key: "Enter" });
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't reach Lumiverb. Try again.");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("forgets the old failure once the name changes, and a second try can work", async () => {
    create.mockRejectedValueOnce(new TypeError("Load failed"));
    create.mockResolvedValueOnce({ view_id: "view_1" } as SavedViewItem);
    const onClose = modal();
    name("Canon");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("alert");
    name("Canon shots");
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(create).toHaveBeenLastCalledWith("Canon shots", search);
  });

  it("saves once when Enter is pressed again while the first save is on its way", async () => {
    let finish: (v: SavedViewItem) => void = () => {};
    create.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const onClose = modal();
    name("Canon");
    const input = screen.getByPlaceholderText("Search name");
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect((screen.getByRole("button", { name: "Saving..." }) as HTMLButtonElement).disabled).toBe(true);
    expect(create).toHaveBeenCalledTimes(1);
    await act(async () => finish({ view_id: "view_1" } as SavedViewItem));
    expect(onClose).toHaveBeenCalled();
  });

  it("says the server's status when it gave no reason", async () => {
    // A proxy's HTML error page over HTTP/2: no JSON, no status text.
    create.mockRejectedValue(new ApiError(502, ""));
    modal();
    name("Canon");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't save: the server answered 502. Try again.");
  });

  it("doesn't say the server was unreachable when it answered", async () => {
    // A garbled answer: the search may well have been saved.
    create.mockRejectedValue(new SyntaxError("Unexpected token <"));
    modal();
    name("Canon");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't tell whether it was saved. Check before saving again.");
  });

  it("stays open on a stray click outside while saving; Cancel still closes it", async () => {
    create.mockImplementation(() => new Promise(() => {}));
    const onClose = modal();
    name("Canon");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.click(screen.getByRole("dialog").parentElement!);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes on a click outside when nothing is on its way", () => {
    const onClose = modal();
    fireEvent.click(screen.getByRole("dialog").parentElement!);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("a save that lands after the dialog was closed doesn't close another", async () => {
    let finish: (v: SavedViewItem) => void = () => {};
    create.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const onClose = modal();
    const refresh = vi.spyOn(client, "invalidateQueries");
    name("Canon");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    unmount();  // Cancel: the page takes the dialog away
    await act(async () => finish({ view_id: "view_1" } as SavedViewItem));
    expect(onClose).not.toHaveBeenCalled();
    expect(refresh).toHaveBeenCalledWith({ queryKey: ["saved-views"] });  // the sidebar still learns of it
  });

  it("Enter that finishes composing a word doesn't save", () => {
    modal();
    name("東京");
    const input = screen.getByPlaceholderText("Search name");
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    fireEvent.keyDown(input, { key: "Enter", keyCode: 229 });  // Safari's way
    expect(create).not.toHaveBeenCalled();
  });

  it("needs a name", () => {
    modal();
    name("   ");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.keyDown(screen.getByPlaceholderText("Search name"), { key: "Enter" });
    expect(create).not.toHaveBeenCalled();
  });
});
