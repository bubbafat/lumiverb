import { describe, expect, it } from "vitest";

const sources = import.meta.glob("../**/*.tsx", { query: "?raw", import: "default", eager: true }) as Record<
  string,
  string
>;

describe("what shows on hover", () => {
  it("is hidden only where something can hover, when it can be tapped", () => {
    // A phone or tablet never hovers: a control hidden by a bare opacity-0 is never seen there, yet still takes
    // taps. Only what takes none (pointer-events-none: a caption, a shade) may be.
    const wrong = Object.entries(sources)
      .filter(([path]) => !path.includes(".test."))
      .flatMap(([path, text]) =>
        text
          .split("\n")
          .map((line, i) => ({ line, at: `${path}:${i + 1}` }))
          .filter(({ line }) => /group-hover(\/\w+)?:opacity-100/.test(line))
          .filter(({ line }) => /(^|[\s"'`])opacity-0(?=[\s"'`]|$)/.test(line) && !line.includes("pointer-events-none"))
          .map(({ at }) => at),
      );
    expect(wrong, "use can-hover:opacity-0 (src/index.css)").toEqual([]);
  });
});
