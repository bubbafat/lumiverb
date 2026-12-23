import { describe, expect, it } from "vitest";
import type { AssetPageItem } from "../api/types";
import { buildFixedGridRows, buildVirtualRows, withoutEmptyHeaders } from "./virtualRows";

const clip = (id: string) => ({ asset_id: id, width: 400, height: 300 }) as AssetPageItem;
const headers = (rows: ReturnType<typeof buildVirtualRows>) =>
  rows.flatMap((row) => (row.type === "header" ? [row.label] : []));

describe("withoutEmptyHeaders", () => {
  it("drops the header of a group with no words, so a flat grid starts with its first row", () => {
    const flat = [{ label: "", dateIso: null, assets: [clip("a"), clip("b")] }];
    for (const rows of [buildVirtualRows(flat, 800, 200), buildFixedGridRows(flat, 800, 4, 200)]) {
      expect(headers(rows)).toEqual([""]);
      const kept = withoutEmptyHeaders(rows);
      expect(headers(kept)).toEqual([]);
      expect(kept[0].type).toBe("images");
      expect(kept).toHaveLength(rows.length - 1);
    }
  });

  it("keeps every day's header", () => {
    const days = [
      { label: "Friday, June 12, 2024", dateIso: "2024-06-12", assets: [clip("a")] },
      { label: "Unknown date", dateIso: null, assets: [clip("b")] },
    ];
    expect(headers(withoutEmptyHeaders(buildVirtualRows(days, 800, 200)))).toEqual(["Friday, June 12, 2024", "Unknown date"]);
  });
});
