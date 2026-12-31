/** One entry of an SRT: when it's said, in seconds, and its lines as the file has them. */
export interface SrtEntry {
  /** "00:00:05", as the transcript shows it. */
  startTime: string;
  from: number;
  to: number;
  lines: string[];
}

const TIMES = /((\d{2}):(\d{2}):(\d{2}))[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})/;

function seconds(h: string, m: string, s: string, ms: string): number {
  return Number(h) * 3600 + Number(m) * 60 + Number(s) + Number(ms) / 1000;
}

/** An SRT's entries in its order; one with no times or no words is left out. */
export function parseSrt(srt: string): SrtEntry[] {
  const entries: SrtEntry[] = [];
  for (const block of srt.trim().split(/\r?\n[^\S\n]*\r?\n/)) {
    // A number, the times, then what's said.
    const lines = block.trim().split("\n");
    const t = lines[1]?.match(TIMES);
    if (!t) continue;
    const said = lines.slice(2).map((line) => line.trim()).filter(Boolean);
    if (said.length === 0) continue;
    entries.push({ startTime: t[1], from: seconds(t[2], t[3], t[4], t[5]), to: seconds(t[6], t[7], t[8], t[9]), lines: said });
  }
  return entries;
}
