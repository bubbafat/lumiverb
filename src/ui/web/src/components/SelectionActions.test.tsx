import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { UseSelectionReturn } from "../lib/useSelection";
import { SharePicked } from "./SelectionActions";

afterEach(cleanup);

const button = () => screen.queryByRole("button", { name: "Share" });

function picked(ids: string[], canMakeProject: boolean) {
  const onShare = vi.fn();
  render(
    <SharePicked
      selection={{ count: ids.length, toArray: () => ids } as UseSelectionReturn}
      canMakeProject={canMakeProject}
      onShare={onShare}
    />,
  );
  return onShare;
}

describe("SharePicked", () => {
  it("shares one for anyone", () => {
    const onShare = picked(["ast_1"], false);
    fireEvent.click(button()!);
    expect(onShare).toHaveBeenCalledWith(["ast_1"]);
  });

  it("shares several for whoever can make a project", () => {
    const onShare = picked(["ast_1", "ast_2"], true);
    fireEvent.click(button()!);
    expect(onShare).toHaveBeenCalledWith(["ast_1", "ast_2"]);
  });

  it("isn't there for a viewer with several", () => {
    picked(["ast_1", "ast_2"], false);
    expect(button()).toBeNull();
  });
});
