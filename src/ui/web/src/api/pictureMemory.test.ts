/** The pictures a tab keeps in memory: what's kept, under what, and what goes first. */
import { describe, expect, it } from "vitest";
import {
  BUDGET, LARGEST, forgetPictures, isPictureKept, keepPicture, keptBytes, keptPicture, pictureEra, pictureKey,
} from "./pictureMemory";
import { PREVIEW, THUMBNAIL, VIDEO_PREVIEW } from "../lib/names";

const MB = 1024 * 1024;
const image = (bytes: number) => new Blob([new Uint8Array(bytes)], { type: "image/webp" });
const thumb = (id: string) => pictureKey(id, THUMBNAIL, "signed-in");
const preview = (id: string) => pictureKey(id, PREVIEW, "signed-in");

describe("pictureMemory", () => {
  it("keeps a picture that loaded, under its key", () => {
    const blob = image(10);
    keepPicture(thumb("ast_1"), blob, pictureEra());
    expect(keptPicture(thumb("ast_1"))).toBe(blob);
    expect(keptPicture(thumb("ast_2"))).toBeUndefined();
    expect(keptPicture(preview("ast_1"))).toBeUndefined();
  });

  it("keeps a public page's pictures apart from a signed-in page's, and each shared project's apart", () => {
    keepPicture(thumb("ast_1"), image(10), pictureEra());
    expect(isPictureKept(pictureKey("ast_1", THUMBNAIL, { publicProjectId: "prj_1" }))).toBe(false);
    keepPicture(pictureKey("ast_1", THUMBNAIL, { publicProjectId: "prj_1" }), image(10), pictureEra());
    expect(isPictureKept(pictureKey("ast_1", THUMBNAIL, { publicProjectId: "prj_1" }))).toBe(true);
    expect(isPictureKept(pictureKey("ast_1", THUMBNAIL, { publicProjectId: "prj_2" }))).toBe(false);
    expect(isPictureKept(pictureKey("ast_1", THUMBNAIL, { publicLibraryId: "prj_1" }))).toBe(false);
  });

  it("keeps thumbnails and previews only", () => {
    expect(pictureKey("ast_1", VIDEO_PREVIEW, "signed-in")).toBeNull();
    expect(pictureKey("ast_1", "lumiverb.face.crop", "signed-in")).toBeNull();
    expect(pictureKey("", THUMBNAIL, "signed-in")).toBeNull();
    keepPicture(null, image(10), pictureEra());
    expect(keptBytes()).toEqual({ [THUMBNAIL]: 0, [PREVIEW]: 0 });
  });

  it("keeps nothing that isn't an image, nor an empty one, nor anything over its largest", () => {
    keepPicture(thumb("ast_0"), image(0), pictureEra());
    expect(isPictureKept(thumb("ast_0"))).toBe(false);
    keepPicture(thumb("ast_1"), new Blob(["<html>"], { type: "text/html" }), pictureEra());
    keepPicture(thumb("ast_2"), new Blob([new Uint8Array(LARGEST + 1)], { type: "image/webp" }), pictureEra());
    keepPicture(thumb("ast_3"), image(LARGEST), pictureEra());
    expect([isPictureKept(thumb("ast_1")), isPictureKept(thumb("ast_2")), isPictureKept(thumb("ast_3"))])
      .toEqual([false, false, true]);
  });

  it("lets the least recently shown go first once past the budget, by bytes", () => {
    const each = 4 * MB;
    const fit = BUDGET[THUMBNAIL] / each;  // 6
    for (let i = 0; i < fit; i++) keepPicture(thumb(`ast_${i}`), image(each), pictureEra());
    expect(keptBytes()[THUMBNAIL]).toBe(BUDGET[THUMBNAIL]);
    keptPicture(thumb("ast_0"));  // shown again: back of the line
    keepPicture(thumb("ast_new"), image(each), pictureEra());
    expect(isPictureKept(thumb("ast_0"))).toBe(true);
    expect(isPictureKept(thumb("ast_1"))).toBe(false);
    expect(isPictureKept(thumb("ast_new"))).toBe(true);
    expect(keptBytes()[THUMBNAIL]).toBe(BUDGET[THUMBNAIL]);
  });

  it("doesn't count a look as shown", () => {
    for (let i = 0; i < 6; i++) keepPicture(thumb(`ast_${i}`), image(4 * MB), pictureEra());
    isPictureKept(thumb("ast_0"));
    keepPicture(thumb("ast_new"), image(4 * MB), pictureEra());
    expect(isPictureKept(thumb("ast_0"))).toBe(false);
  });

  it("gives previews their own budget, so they don't push thumbnails out", () => {
    keepPicture(thumb("ast_t"), image(MB), pictureEra());
    for (let i = 0; i < 10; i++) keepPicture(preview(`ast_${i}`), image(4 * MB), pictureEra());
    expect(isPictureKept(thumb("ast_t"))).toBe(true);
    expect(keptBytes()[PREVIEW]).toBe(BUDGET[PREVIEW]);
    expect(keptBytes()[THUMBNAIL]).toBe(MB);
  });

  it("counts a picture kept again once", () => {
    keepPicture(thumb("ast_1"), image(MB), pictureEra());
    keepPicture(thumb("ast_1"), image(2 * MB), pictureEra());
    expect(keptBytes()[THUMBNAIL]).toBe(2 * MB);
    expect(keptPicture(thumb("ast_1"))?.size).toBe(2 * MB);
  });

  it("lets everything go when the person changes, and doesn't keep a download asked for before", () => {
    const before = pictureEra();
    keepPicture(thumb("ast_1"), image(10), before);
    keepPicture(preview("ast_1"), image(10), before);
    forgetPictures();
    expect(keptBytes()).toEqual({ [THUMBNAIL]: 0, [PREVIEW]: 0 });
    expect(isPictureKept(thumb("ast_1"))).toBe(false);
    keepPicture(thumb("ast_2"), image(10), before);  // on its way during the change
    expect(isPictureKept(thumb("ast_2"))).toBe(false);
    keepPicture(thumb("ast_2"), image(10), pictureEra());
    expect(isPictureKept(thumb("ast_2"))).toBe(true);
  });
});
