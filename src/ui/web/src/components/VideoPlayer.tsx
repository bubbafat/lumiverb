import { useLayoutEffect, useRef, useState, type MutableRefObject, type ReactNode } from "react";
import type { Caption } from "../lib/captions";
import { ANALYSIS_PROXY, VIDEO_PREVIEW } from "../lib/names";
import { useCaptionTrack } from "../lib/useCaptionTrack";
import { useLocalStorage } from "../lib/useLocalStorage";

/**
 * The lightbox's video, framed by how much of it plays: amber while it's the
 * short preview, green once the whole video is ready (or the preview is the
 * whole clip: a short one, `whole`). The note under it says
 * the same in words. When the source changes mid-play (the whole video
 * arrives, or a failed link is renewed), it carries on from the same moment.
 *
 * iOS loads nothing until a tap, so the clip's still shows first; with no
 * still, a #t fragment makes it paint the first frame.
 *
 * startAt (a person's moment, from People) is where it opens: once a source
 * reaches it, so past the short preview it waits for the whole video.
 *
 * A video plays once. Loop, beside the note, plays it again and again; it's
 * for every video, and remembered in this browser.
 *
 * CC, beside it when something's said, shows the transcript as captions, in
 * the browser's own way: in full screen too, and with its own menu for them,
 * which says the same as the button.
 */
function seconds(n: number): string {
  return n === 1 ? "1 second" : `${n} seconds`;
}

/** A button for how every video plays: on or off. */
function Toggle({ on, title, name, onClick, children }: {
  on: boolean;
  title: string;
  /** Said for it, when what it shows isn't enough. */
  name?: string;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={name}
      title={title}
      onClick={onClick}
      // No taller than the note, whose room the video leaves; a finger gets more around it, up to the video.
      className={`relative -my-1 flex shrink-0 items-center gap-1 rounded-full px-2 py-1 text-xs leading-4 transition-colors after:absolute after:-inset-x-2 after:-bottom-2 after:-top-1 after:content-[''] ${
        on ? "bg-indigo-600 text-white hover:bg-indigo-500" : "text-gray-300 hover:bg-gray-700/80 hover:text-white"
      }`}
    >
      {children}
    </button>
  );
}

export default function VideoPlayer({
  src: link,
  poster,
  source,
  whole = false,
  maxSeconds,
  videoRef,
  onRenew,
  failed: renewFailed = false,
  fill = false,
  startAt,
  captions,
  language,
  captionsOn = false,
  onCaptions,
}: {
  src: string;
  /** The clip's still, shown before it plays. */
  poster?: string;
  source: typeof ANALYSIS_PROXY | typeof VIDEO_PREVIEW | null;
  /** What plays is the whole clip (the server says: a short clip's preview is). */
  whole?: boolean;
  maxSeconds: number | null;
  videoRef?: MutableRefObject<HTMLVideoElement | null>;
  /** Ask for a fresh link: this one failed (expired, say). */
  onRenew?: () => void;
  /** No fresh link could be had. */
  failed?: boolean;
  /** Fullscreen: as tall as the screen allows, on a phone too. */
  fill?: boolean;
  /** Seconds in to open at. */
  startAt?: number;
  /** What's said, and when: none, no CC. */
  captions?: Caption[];
  /** What it's said in: "en". */
  language?: string | null;
  captionsOn?: boolean;
  onCaptions?: (on: boolean) => void;
}) {
  const src = poster || link.includes("#") ? link : `${link}#t=0.001`;
  const ownRef = useRef<HTMLVideoElement | null>(null);
  const ref = videoRef ?? ownRef;
  const last = useRef({ time: 0, playing: false });
  const resumeOn = useRef<string | null>(null);
  const shown = useRef(src);
  // A fresh link was asked for and hasn't loaded yet.
  const renewing = useRef(false);
  const [failed, setFailed] = useState(false);
  const [duration, setDuration] = useState<number | null>(null);
  const [loop, setLoop] = useLocalStorage("lv_loop_videos", false);
  const track = useCaptionTrack(ref, src, captions, captionsOn, onCaptions);
  // Where to open, until a source reaches it.
  const start = useRef<number | null>(startAt ?? null);

  // Before the browser can load the new source: its metadata event must find this.
  useLayoutEffect(() => {
    if (shown.current !== src) {
      resumeOn.current = src;
      shown.current = src;
    }
  }, [src]);

  const full = whole || source === ANALYSIS_PROXY;
  const previewSeconds = Math.min(10, maxSeconds ?? 10, duration ? Math.round(duration) : 10);
  const ring = full ? "ring-emerald-500/60" : "ring-amber-500/60";

  return (
    <div className="flex max-w-full flex-col items-center gap-2">
      <div
        data-testid="video-frame"
        data-playback={full ? "full" : "preview"}
        className={`overflow-hidden rounded-md ring-2 ${ring} transition-shadow duration-500`}
      >
        <video
          ref={ref}
          src={src}
          poster={poster}
          controls
          loop={loop}
          playsInline
          preload="metadata"
          // Sideways: the photo's room (the screen less the viewer's padding and
          // closed Details bar, 5.5rem) less the gap and caption below (1.5rem).
          // Captions: a browser makes them a share of the video, too small to read in a phone's.
          className={`block max-w-full [&::cue]:text-[max(1em,15px)] ${fill ? "max-h-[calc(100svh-6rem)]" : "max-h-[55svh] lg:max-h-[calc(100svh-6rem)] sideways:max-h-[calc(100svh-7rem)]"}`}
          onTimeUpdate={(e) => {
            // A new source starts at 0 and says so; keep where the old one was.
            if (resumeOn.current === null) last.current.time = e.currentTarget.currentTime;
          }}
          onPlay={() => {
            last.current.playing = true;
          }}
          onPause={() => {
            last.current.playing = false;
          }}
          onError={() => {
            // One fresh link per failure; if that fails too, say so.
            if (onRenew && !renewing.current) {
              renewing.current = true;
              onRenew();
            } else {
              setFailed(true);
            }
          }}
          onLoadedMetadata={(e) => {
            const video = e.currentTarget;
            renewing.current = false;
            setFailed(false);
            setDuration(Number.isFinite(video.duration) ? video.duration : null);
            if (start.current !== null && Number.isFinite(video.duration) && start.current < video.duration) {
              video.currentTime = start.current;
              last.current.time = start.current;
              start.current = null;
              resumeOn.current = null;
              return;
            }
            if (resumeOn.current !== src) return;
            resumeOn.current = null;
            const length = Number.isFinite(video.duration) ? video.duration : last.current.time;
            video.currentTime = Math.min(last.current.time, length);
            if (last.current.playing) video.play().catch(() => {});
          }}
        >
          {track.url && <track ref={track.ref} key={track.url} kind="captions" label="Captions" srcLang={language ?? undefined} src={track.url} />}
        </video>
      </div>
      {failed || renewFailed ? (
        <p className="text-xs text-red-300">This video can't play right now. Try again later.</p>
      ) : (
        <div className="flex items-center gap-4">
          {full ? (
            <p className="text-xs text-emerald-300/90">
              {maxSeconds != null ? `Plays the first ${seconds(maxSeconds)}` : "Full video"}
            </p>
          ) : (
            <p className="text-xs text-amber-300/90">
              Short preview: first {seconds(previewSeconds)}.
              {maxSeconds == null || maxSeconds > 10 ? " The full video plays once it's processed." : null}
            </p>
          )}
          <Toggle on={loop} title="Play videos again and again" onClick={() => setLoop(!loop)}>
            <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" className="h-3.5 w-3.5">
              <path d="M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3" />
            </svg>
            Loop
          </Toggle>
          {track.url && onCaptions && (
            <Toggle on={captionsOn} title="Captions (C)" name="CC, captions" onClick={() => onCaptions(!captionsOn)}>
              CC
            </Toggle>
          )}
        </div>
      )}
    </div>
  );
}
