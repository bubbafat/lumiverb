import { useMemo } from "react";
import { parseSrt } from "../lib/srt";

/**
 * `onSeek`, when given, makes each line jump the video to its time; lines
 * from `seekableUntil` on (past what plays) stay plain.
 */
export default function TranscriptViewer({
  srt,
  onSeek,
  seekableUntil,
}: {
  srt: string;
  onSeek?: (seconds: number) => void;
  seekableUntil?: number | null;
}) {
  const entries = useMemo(() => parseSrt(srt), [srt]);

  if (entries.length === 0) {
    return <p className="text-sm italic text-gray-500">Could not parse transcript.</p>;
  }

  return (
    <div className="max-h-60 overflow-auto rounded-sm border border-gray-700 bg-gray-950 p-2 text-sm">
      {entries.map((entry, i) =>
        onSeek && (seekableUntil == null || entry.from < seekableUntil) ? (
          <button
            key={i}
            type="button"
            onClick={() => onSeek(entry.from)}
            className="flex w-full gap-3 rounded-sm py-0.5 text-left hover:bg-gray-800/80"
          >
            <span className="shrink-0 font-mono text-xs text-indigo-300">{entry.startTime}</span>
            <span className="text-gray-300">{entry.lines.join(" ")}</span>
          </button>
        ) : (
          <div key={i} className="flex gap-3 py-0.5">
            <span className="shrink-0 font-mono text-xs text-gray-500">
              {entry.startTime}
            </span>
            <span className="text-gray-300">{entry.lines.join(" ")}</span>
          </div>
        ),
      )}
    </div>
  );
}
