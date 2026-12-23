import { describe, expect, it } from "vitest";
import { tokenFrom } from "./linkToken";

describe("tokenFrom", () => {
  it("reads the token after #", () => {
    expect(tokenFrom("#token=abc", "")).toBe("abc");
  });

  it("reads the token from the query, as older links carry it", () => {
    expect(tokenFrom("", "?token=abc")).toBe("abc");
  });

  it("prefers the one after #", () => {
    expect(tokenFrom("#token=new", "?token=old")).toBe("new");
  });

  it("falls back to the query when the part after # has none, or an empty one", () => {
    expect(tokenFrom("#top", "?token=old")).toBe("old");
    expect(tokenFrom("#token=", "?token=old")).toBe("old");
  });

  it("keeps a token's URL-safe characters as they are", () => {
    expect(tokenFrom("#token=A-b_9", "")).toBe("A-b_9");
  });

  it("is empty without one", () => {
    expect(tokenFrom("", "")).toBe("");
    expect(tokenFrom("#", "?from=x")).toBe("");
  });
});
