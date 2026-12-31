import { parseSrt } from "./srt";

/**
 * A transcript as captions: what's drawn over the video, and when.
 *
 * Whisper can put half a minute of speech in one entry, which would cover the
 * picture. So an entry that's more than two lines is shown as several captions
 * in turn, each for its share of the entry's time. The transcript itself stays
 * as it is. One that fits is shown as its file has it.
 *
 * The apps do the same (`Captions.swift`): both are held to `captions.cases.json`.
 */
export interface Caption {
  from: number;
  to: number;
  lines: string[];
}

const LINE = 42; // characters: what subtitles are held to, for reading at a glance
const LINES = 2;

const WIDE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\u3000-\u303f\uff01-\uff60]/u;

function width(text: string): number {
  let n = 0;
  for (const c of text) n += WIDE.test(c) ? 2 : 1;
  return n;
}

/** The words, one longer than a line (or a language without spaces) cut where a line ends. */
function words(text: string): { word: string; joined: boolean }[] {
  const out: { word: string; joined: boolean }[] = [];
  for (const word of text.split(/\s+/).filter(Boolean)) {
    let part = "";
    let joined = false;
    for (const c of word) {
      if (part && width(part + c) > LINE) {
        out.push({ word: part, joined });
        part = "";
        joined = true;
      }
      part += c;
    }
    out.push({ word: part, joined });
  }
  return out;
}

function fill(parts: ReturnType<typeof words>, line: number): string[] {
  const lines: string[] = [];
  for (const { word, joined } of parts) {
    const last = lines[lines.length - 1];
    const next = last === undefined ? word : last + (joined ? "" : " ") + word;
    if (last !== undefined && width(next) <= line) lines[lines.length - 1] = next;
    else lines.push(word);
  }
  return lines;
}

/** Lines of much the same length: as few as there can be, then as short as that many can be. */
function wrap(text: string): string[] {
  const parts = words(text);
  let lines = fill(parts, LINE);
  for (let line = LINE - 1; line > 0; line--) {
    const shorter = fill(parts, line);
    if (shorter.length > lines.length) break;
    lines = shorter;
  }
  return lines;
}

/** What an SRT may carry that isn't said: <i>, <font …>, {\an8}. */
function plain(line: string): string {
  return line.replace(/<\/?[a-z][^<>]*>|\{\\[^{}]*\}/gi, "").trim();
}

export function captionsOf(srt: string | null | undefined): Caption[] {
  if (!srt) return [];
  const captions: Caption[] = [];
  for (const { from, to, lines: written } of parseSrt(srt)) {
    let lines = written.map(plain).filter(Boolean);
    if (lines.length === 0 || to <= from) continue;
    if (lines.length > LINES || lines.some((line) => width(line) > LINE)) lines = wrap(lines.join(" "));
    const all = lines.reduce((n, line) => n + width(line), 0);
    let said = 0;
    for (let i = 0; i < lines.length; i += LINES) {
      const some = lines.slice(i, i + LINES);
      const starts = from + ((to - from) * said) / all;
      said += some.reduce((n, line) => n + width(line), 0);
      captions.push({ from: starts, to: from + ((to - from) * said) / all, lines: some });
    }
  }
  // In order, whatever the file's: a person's own may not be.
  return captions.sort((a, b) => a.from - b.from);
}

function stamp(seconds: number): string {
  const ms = Math.round(seconds * 1000);
  const two = (n: number) => String(Math.floor(n)).padStart(2, "0");
  return `${two(ms / 3600000)}:${two((ms / 60000) % 60)}:${two((ms / 1000) % 60)}.${String(ms % 1000).padStart(3, "0")}`;
}

/** The captions as the file a <track> reads (WebVTT). */
export function toVtt(captions: Caption[]): string {
  const safe = (line: string) => line.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return ["WEBVTT", ...captions.map((c) => `${stamp(c.from)} --> ${stamp(c.to)}\n${c.lines.map(safe).join("\n")}`)].join("\n\n") + "\n";
}
