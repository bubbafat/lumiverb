import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/client")>();
  return { ...real, listLinks: vi.fn(), saveLink: vi.fn() };
});

import { ApiError, listLinks, saveLink, type LinkItem } from "../api/client";
import { LinkModal } from "./LinkModal";

const list = vi.mocked(listLinks);
const save = vi.mocked(saveLink);
const link = (name: string, asset_id: string, mine = true) => ({
  name, kind: "asset", asset_id, library_id: "lib_1", project_id: null, public_page: false, title: `${asset_id}.jpg`,
  mine, made_by: null, created_at: "2026-12-25T00:00:00Z",
}) as LinkItem;

beforeEach(() => {
  list.mockReset().mockResolvedValue({ items: [] });
  save.mockReset().mockImplementation(async (name) => link(name, "ast_1"));
});
afterEach(cleanup);

function open() {
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <LinkModal what="photo" target={{ asset_id: "ast_1" }} onClose={onClose} />
    </QueryClientProvider>,
  );
  return onClose;
}
const field = () => screen.getByLabelText("Name") as HTMLInputElement;
const type = (value: string) => fireEvent.change(field(), { target: { value } });
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

describe("Link to this photo", () => {
  it("shows the address while it's typed, saves it, and then has it to copy", async () => {
    open();
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    type("Picture of me");
    expect(screen.getByText(`${window.location.origin}/media/picture-of-me`)).toBeTruthy();
    press("Save");
    expect((await screen.findByRole("status")).textContent).toBe("picture-of-me opens this photo.");
    expect(save).toHaveBeenCalledWith("picture-of-me", { asset_id: "ast_1" }, false);
    expect(screen.getByRole("button", { name: "Copy link: picture-of-me" })).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Done" }));
  });

  it("asks before a name in use opens this one instead", async () => {
    save.mockRejectedValueOnce(new ApiError(409, "picture-of-me opens b.jpg now.", "link_in_use"));
    open();
    type("picture-of-me");
    press("Save");
    expect((await screen.findByRole("alert")).textContent).toBe("picture-of-me opens b.jpg now.");
    let resolve!: (saved: LinkItem) => void;
    save.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    press("Open this one instead");
    // Until it's saved, the question stays.
    expect((await screen.findByRole("button", { name: "Saving..." }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByLabelText("Name")).toBeNull();
    resolve(link("picture-of-me", "ast_1"));
    await screen.findByRole("status");
    expect(save).toHaveBeenLastCalledWith("picture-of-me", { asset_id: "ast_1" }, true);
  });

  it("goes back to the name when that's not wanted", async () => {
    save.mockRejectedValueOnce(new ApiError(409, "picture-of-me opens b.jpg now.", "link_in_use"));
    open();
    type("picture-of-me");
    press("Save");
    await screen.findByRole("alert");
    press("Cancel");
    await waitFor(() => expect(field().value).toBe("picture-of-me"));
    expect(save).toHaveBeenCalledTimes(1);
  });

  it("starts from the name it has already", async () => {
    list.mockResolvedValue({ items: [link("other", "ast_2"), link("theirs", "ast_1", false), link("me", "ast_1")] });
    open();
    await waitFor(() => expect(field().value).toBe("me"));
    type("");
    expect(field().value).toBe("");
  });

  it("says why it couldn't be saved, and keeps the name", async () => {
    save.mockRejectedValue(new ApiError(409, "That name is taken.", "link_name_taken"));
    open();
    type("me");
    press("Save");
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't save: That name is taken.");
    expect(field().value).toBe("me");
  });

  it("closes on Escape", () => {
    const onClose = open();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});
