import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, getLibrary, setLibraryFindFaces } from "../api/client";
import { runsIt } from "../lib/libraryRoles";

const HELP = "https://docs.lumiverb.io/people.html#turning-faces-off-for-one-library";

/** Whether faces are looked for in the library's photos and videos (Find faces, each library's; on unless turned
 * off). Its admin turns it on or off; turning it off removes the faces found in it, named ones too, asked first
 * (409 faces_exist: details.found, details.named). Everyone else who sees the library sees whether it's on. */
export default function LibraryFacesSection({ libraryId }: { libraryId: string }) {
  const queryClient = useQueryClient();
  const { data: library } = useQuery({ queryKey: ["library", libraryId], queryFn: () => getLibrary(libraryId) });
  // What turning it off removes, while that's asked: the faces found in it, and how many of them are named.
  const [asking, setAsking] = useState<{ found: number; named: number } | null>(null);
  const change = useMutation({
    mutationFn: ({ on, remove = false }: { on: boolean; remove?: boolean }) =>
      setLibraryFindFaces(libraryId, on, remove),
    onSuccess: () => {
      setAsking(null);
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: ["library", libraryId] }),
        queryClient.invalidateQueries({ queryKey: ["libraries"] }),
        queryClient.invalidateQueries({ queryKey: ["producers"] }),
        queryClient.invalidateQueries({ queryKey: ["people"] }),
        queryClient.invalidateQueries({ queryKey: ["face-clusters"] }),
      ]);
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "faces_exist") {
        setAsking({ found: Number(e.details?.found ?? 0), named: Number(e.details?.named ?? 0) });
      }
    },
  });
  // A server from before Find faces was each library's doesn't say.
  if (!library || library.find_faces === undefined) return null;
  const on = library.find_faces;
  const error = change.error instanceof ApiError && change.error.code === "faces_exist" ? null : change.error;

  return (
    <div className="space-y-2 rounded-lg border border-gray-700/50 bg-gray-900/50 px-4 py-3" aria-label="Faces">
      <h2 className="text-lg font-semibold text-gray-100">Faces</h2>
      <p className="text-sm text-gray-400">
        With this on, faces are looked for in this library&apos;s photos and videos, so the people in them can be named. How hard
        Lumiverb looks is set for every library at once, in Settings › Processing.
      </p>
      {runsIt(library.role ?? undefined) ? (
        <label className="flex items-center gap-2 text-sm text-gray-200">
          <input
            type="checkbox"
            checked={on}
            disabled={change.isPending || asking !== null}
            onChange={(e) => change.mutate({ on: e.target.checked })}
          />
          Find faces
        </label>
      ) : (
        <p className="text-sm text-gray-300">Find faces: {on ? "On" : "Off"}</p>
      )}
      {asking !== null && (
        <div role="alert" className="space-y-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
          <p className="text-amber-100">
            Turning it off removes the {asking.found.toLocaleString()} face{asking.found === 1 ? "" : "s"} found in
            this library{asking.named > 0 ? `, ${asking.named.toLocaleString()} of them named` : ""}.
          </p>
          <div className="flex flex-wrap gap-4">
            <button
              type="button"
              disabled={change.isPending}
              onClick={() => change.mutate({ on: false, remove: true })}
              className="text-indigo-300 hover:underline disabled:opacity-50"
            >
              Remove faces
            </button>
            <button type="button" onClick={() => setAsking(null)} className="text-indigo-300 hover:underline">
              Keep it on
            </button>
            <a href={HELP} target="_blank" rel="noopener noreferrer" className="text-indigo-300 hover:underline">
              What&apos;s removed
            </a>
          </div>
        </div>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-300">
          {error instanceof ApiError ? error.message : "Couldn't reach the server. Try again."}
        </p>
      )}
    </div>
  );
}
