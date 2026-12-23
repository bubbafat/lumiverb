import { useEffect, useState } from "react";
import { authFetch } from "./client";
import { apiPath } from "./paths";

/**
 * Fetch a face's crop (`/v1/faces/{faceId}/crop`) with auth and return an
 * object URL. `url` stays null when the face has no crop. A 401 refreshes
 * the token and retries (authFetch). A crop no longer wanted (its card went away) is called off, so it doesn't
 * hold up the ones still on screen.
 */
export function useFaceCrop(faceId: string): { url: string | null; isLoading: boolean } {
  const [url, setUrl] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(!!faceId);

  useEffect(() => {
    if (!faceId) {
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    let objectUrl: string | null = null;
    let cancelled = false;
    const stop = new AbortController();

    // The id one path segment (paths.ts): one that can't be is no crop, as a failed request is.
    Promise.resolve()
      .then(() => authFetch(apiPath`/faces/${faceId}/crop`, { signal: stop.signal }))
      .then(async (res) => {
        if (cancelled || !res.ok) return; // no crop: stay null
        const blob = await res.blob();
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => {
        // network error: no crop
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
      stop.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      setUrl(null);
    };
  }, [faceId]);

  return { url, isLoading };
}
