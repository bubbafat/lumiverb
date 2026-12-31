import { describe, expect, it } from "vitest";
import { captionsOf, toVtt } from "./captions";
import cases from "./captions.cases.json";

describe("captionsOf", () => {
  it.each(cases)("$name", ({ srt, captions }) => {
    expect(captionsOf(srt)).toEqual(captions);
  });

  it("no transcript, no captions", () => {
    expect(captionsOf(null)).toEqual([]);
    expect(captionsOf(undefined)).toEqual([]);
  });

  it("never more than two lines of 42, and every word is said", () => {
    const said = Array.from({ length: 90 }, (_, i) => "abcdefghijklm".slice(0, 1 + ((i * 7) % 13))).join(" ");
    const captions = captionsOf(`1\n00:00:00,000 --> 00:00:30,000\n${said}\n`);
    expect(captions.length).toBeGreaterThan(4);
    for (const c of captions) {
      expect(c.lines.length).toBeLessThanOrEqual(2);
      for (const line of c.lines) expect(line.length).toBeLessThanOrEqual(42);
    }
    expect(captions.flatMap((c) => c.lines).join(" ")).toBe(said);
    captions.slice(1).forEach((c, i) => expect(c.from).toBe(captions[i].to));
    expect(captions[captions.length - 1].to).toBe(30);
  });
});

describe("toVtt", () => {
  it("is what a <track> reads, with nothing in the words taken as markup", () => {
    expect(toVtt([{ from: 3723.5, to: 3725.0004, lines: ["5 < 6 & 7", "a --> b"] }])).toBe(
      "WEBVTT\n\n01:02:03.500 --> 01:02:05.000\n5 &lt; 6 &amp; 7\na --&gt; b\n",
    );
  });
});
