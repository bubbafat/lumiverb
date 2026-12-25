import { describe, expect, it } from "vitest";
import { photoName } from "./photoName";

describe("photoName", () => {
  it("is the file's name", () => {
    expect(photoName({ rel_path: "2024/Paris/a.jpg", media_type: "image/jpeg", taken_at: "2024-06-12T10:00:00Z" })).toBe("a.jpg");
    expect(photoName({ rel_path: "b.mov", media_type: "video" })).toBe("b.mov");
  });

  it("without one, as for a visitor, is what it is and its day", () => {
    const name = photoName({ rel_path: "", media_type: "image", taken_at: "2024-06-12T10:00:00Z" });
    expect(name).toMatch(/^Photo, /);
    expect(name).toContain("2024");
    expect(photoName({ rel_path: "", media_type: "video", taken_at: null })).toBe("Video");
  });
});
