import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { toVtt, type Caption } from "./captions";

/**
 * Captions as the browser's own: a <track> of the video, so they're drawn in
 * full screen (an iPhone's too) and look the way the person has set captions
 * to. `on` is ours; a choice made in the browser's own caption menu comes back
 * through `onChange`, so the two never disagree.
 */
export function useCaptionTrack(
  video: RefObject<HTMLVideoElement | null>,
  src: string,
  captions: Caption[] | undefined,
  on: boolean,
  onChange?: (on: boolean) => void,
) {
  const ref = useRef<HTMLTrackElement | null>(null);
  const vtt = useMemo(() => (captions && captions.length > 0 ? toVtt(captions) : null), [captions]);
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    const made = vtt === null ? null : URL.createObjectURL(new Blob([vtt], { type: "text/vtt" }));
    setUrl(made);
    return () => {
      if (made) URL.revokeObjectURL(made);
    };
  }, [vtt]);

  const now = useRef({ on, onChange });
  useEffect(() => {
    now.current = { on, onChange };
  });

  useEffect(() => {
    const track = ref.current?.track;
    if (track) track.mode = on ? "showing" : "disabled";
  }, [on, url]);

  useEffect(() => {
    const el = video.current;
    const tracks = el?.textTracks;
    if (!url || !el || !tracks?.addEventListener) return;
    // A browser chooses for itself as a source loads: that's no choice of the person's.
    let loading = el.readyState < 1;
    const loaded = () => {
      loading = false;
      const track = ref.current?.track;
      if (track) track.mode = now.current.on ? "showing" : "disabled";
    };
    const changed = () => {
      const track = ref.current?.track;
      if (!track || loading) return;
      const showing = track.mode === "showing";
      if (showing !== now.current.on) now.current.onChange?.(showing);
    };
    el.addEventListener("loadedmetadata", loaded);
    tracks.addEventListener("change", changed);
    return () => {
      el.removeEventListener("loadedmetadata", loaded);
      tracks.removeEventListener("change", changed);
    };
  }, [video, url, src]);

  return { ref, url };
}
