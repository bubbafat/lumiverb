import { describe, expect, it } from "vitest";
import { AI_PRESETS, meantUrl } from "./aiPresets";

describe("meantUrl", () => {
  it.each([
    ["https://api.anthropic.com", "https://api.anthropic.com/v1"],
    ["https://api.openai.com/", "https://api.openai.com/v1"],
    ["http://api.openai.com/v1", "https://api.openai.com/v1"], // a provider's is https
    ["https://api.openai.com/v1/chat/completions", "https://api.openai.com/v1"],
    ["https://generativelanguage.googleapis.com", "https://generativelanguage.googleapis.com/v1beta/openai"],
    [" http://192.168.1.20:11434 ", "http://192.168.1.20:11434/v1"],
    ["http://localhost:11434/", "http://localhost:11434/v1"],
  ])("%s is probably %s", (typed, meant) => {
    expect(meantUrl(typed)).toBe(meant);
  });

  it("suggests nothing for an address that's already whole, or that isn't one", () => {
    for (const preset of AI_PRESETS) expect(meantUrl(preset.url)).toBeNull();
    for (const typed of ["https://api.anthropic.com/v1/", "http://nowhere:1/v1", "http://box:8000/models-here", "",
                         "api.openai.com", "ftp://box", "http://me:secret@box", "http://box/?a=b"]) {
      expect(meantUrl(typed)).toBeNull();
    }
  });
});
