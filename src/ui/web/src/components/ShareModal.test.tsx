import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("../api/client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/client")>();
  return { ...real, createProject: vi.fn(), getAsset: vi.fn() };
});
vi.mock("../lib/copyText", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/copyText")>()), copyText: vi.fn(),
}));

import { ApiError, createProject, getAsset } from "../api/client";
import type { AssetDetail, ProjectItem } from "../api/types";
import { copyText } from "../lib/copyText";
import { ShareModal } from "./ShareModal";

const create = vi.mocked(createProject);
const detail = vi.mocked(getAsset);
const copy = vi.mocked(copyText);
const onClose = vi.fn();
const onMade = vi.fn();

beforeEach(() => {
  vi.clearAllMocks();
  copy.mockResolvedValue(true);
});
afterEach(cleanup);

function share(assetIds: string[], days = "Dec 19, 2026") {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ShareModal what={{ assetIds, days }} onClose={onClose} onMade={onMade} />
    </QueryClientProvider>,
  );
}

describe("ShareModal", () => {
  it("gives one photo's own link, and makes nothing", async () => {
    detail.mockResolvedValue({ asset_id: "ast_1", library_id: "lib_1" } as AssetDetail);
    share(["ast_1"]);
    const link = `${window.location.origin}/libraries/lib_1/browse?asset=ast_1`;
    expect(await screen.findByText(link)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Copy link" }));
    await waitFor(() => expect(screen.getByText("Copied")).toBeTruthy());
    expect(copy).toHaveBeenCalledWith(link);
    expect(create).not.toHaveBeenCalled();
    expect(onMade).not.toHaveBeenCalled();
  });

  it("makes several a shared project, named after their days, and gives its link", async () => {
    create.mockResolvedValue({ project_id: "prj_1" } as ProjectItem);
    share(["ast_1", "ast_2"]);
    expect(screen.getByRole("dialog", { name: "Share 2 items" })).toBeTruthy();
    expect(create).not.toHaveBeenCalled(); // only on asking
    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    fireEvent.submit(screen.getByRole("dialog")); // a second Enter makes no second project
    expect(await screen.findByText(`${window.location.origin}/projects/prj_1`)).toBeTruthy();
    expect(create.mock.calls).toEqual([
      ["Dec 19, 2026", { asset_ids: ["ast_1", "ast_2"], visibility: "shared", sort_order: "taken_at" }],
    ]);
    expect(onMade).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Copy link" }));
  });

  it("takes another name, and has one for clips with no date", async () => {
    create.mockResolvedValue({ project_id: "prj_1" } as ProjectItem);
    share(["ast_1", "ast_2"], "");
    const name = screen.getByLabelText("Name") as HTMLInputElement;
    expect(name.value).toBe("Shared photos");
    fireEvent.change(name, { target: { value: "  " } });
    expect(screen.getByRole("button", { name: "Share" }).matches(":disabled")).toBe(true);
    fireEvent.change(name, { target: { value: " Beach " } });
    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    await waitFor(() => expect(create.mock.calls[0]?.[0]).toBe("Beach"));
  });

  it("says why it couldn't, keeps the name, and tries again", async () => {
    create.mockRejectedValueOnce(new ApiError(403, "Editor access required"));
    create.mockResolvedValueOnce({ project_id: "prj_1" } as ProjectItem);
    share(["ast_1", "ast_2"]);
    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Editor access required");
    expect(onMade).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    expect(await screen.findByText(`${window.location.origin}/projects/prj_1`)).toBeTruthy();
  });

  it("says when one's link can't be had", async () => {
    detail.mockRejectedValue(new ApiError(404, "Not found", "not_found"));
    share(["ast_1"]);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Copy link" })).toBeNull();
  });
});
