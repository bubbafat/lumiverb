import { memo, useState, useRef } from "react";
import { useAuthenticatedImage } from "../api/useAuthenticatedImage";
import type { AssetPageItem, AssetRating } from "../api/types";
import { RatingBadges } from "./RatingControls";
import { THUMBNAIL, VIDEO_PREVIEW } from "../lib/names";
import { foundBy, foundByLine } from "../lib/foundBy";
import { photoName } from "../lib/photoName";

interface AssetCellProps {
  asset: AssetPageItem;
  onClick: () => void;
  aspectRatio?: number;
  isPublic?: boolean;
  publicLibraryId?: string;
  publicProjectId?: string;
  selected?: boolean;
  onSelect?: (e: React.MouseEvent) => void;
  selectionActive?: boolean;
  rating?: AssetRating;
  onFavoriteToggle?: (assetId: string) => void;
  libraryName?: string;
}

function formatDuration(sec: number): string {
  const totalSec = Math.round(sec);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function basename(relPath: string): string {
  const i = relPath.lastIndexOf("/");
  return i >= 0 ? relPath.slice(i + 1) : relPath;
}

function AssetCellInner({
  asset,
  onClick,
  aspectRatio,
  isPublic,
  publicLibraryId,
  publicProjectId,
  selected,
  onSelect,
  selectionActive,
  rating,
  onFavoriteToggle,
  libraryName,
}: AssetCellProps) {
  const { url, isLoading, error } = useAuthenticatedImage(
    asset.asset_id,
    THUMBNAIL,
    { isPublic, publicLibraryId, publicProjectId },
  );
  const [hovered, setHovered] = useState(false);
  const hoverTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const filename = basename(asset.rel_path);
  const isVideo = asset.media_type === "video" || asset.media_type.startsWith("video/");
  const effectiveAspectRatio = aspectRatio ?? 4 / 3;
  const isFavorite = rating?.favorite ?? false;
  // In a search: what found it, flagged when it isn't its description (the text read in it, a note, …).
  const found = foundBy(asset.search_context, isVideo);

  const { url: videoUrl } = useAuthenticatedImage(
    asset.asset_id,
    VIDEO_PREVIEW,
    { enabled: isVideo && hovered, isPublic, publicLibraryId, publicProjectId },
  );

  return (
    <button
      type="button"
      data-asset-id={asset.asset_id}
      onClick={(e) => {
        if (selectionActive && onSelect) {
          onSelect(e);
        } else {
          onClick();
        }
      }}
      onMouseEnter={() => {
        hoverTimerRef.current = setTimeout(() => setHovered(true), 200);
      }}
      onMouseLeave={() => {
        if (hoverTimerRef.current) {
          clearTimeout(hoverTimerRef.current);
          hoverTimerRef.current = null;
        }
        setHovered(false);
      }}
      className="group relative w-full cursor-pointer overflow-hidden rounded-lg bg-gray-900 focus:outline-hidden focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 focus:ring-offset-gray-950"
      style={{ aspectRatio: String(effectiveAspectRatio) }}
    >
      {/* Letterbox/pillarbox dark fill */}
      <div className="absolute inset-0 flex items-center justify-center bg-gray-900">
        {isLoading && (
          <div className="h-full w-full animate-pulse bg-gray-800" aria-hidden />
        )}
        {error && (
          <div className="flex h-full w-full items-center justify-center bg-gray-900">
            <svg
              className="h-10 w-10 text-gray-600"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              aria-hidden
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.5}
                d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z"
              />
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.5}
                d="M12 9v2m0 4h.01"
              />
            </svg>
          </div>
        )}
        {url && !error && (
          <img
            src={url}
            alt={photoName(asset)}
            className="h-full w-full object-cover"
          />
        )}
        {/* Muted hover preview for videos */}
        {isVideo && videoUrl && (
          <video
            src={videoUrl}
            autoPlay
            muted
            loop
            playsInline
            className="absolute inset-0 h-full w-full object-cover"
          />
        )}
      </div>

      {/* Video duration badge */}
      {isVideo && (
        <div className="pointer-events-none absolute right-1.5 top-1.5 flex items-center gap-1 rounded-full bg-black/60 px-1.5 py-0.5">
          <svg className="h-3 w-3 shrink-0 text-white" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
            <path d="M8 5v14l11-7z" />
          </svg>
          {asset.duration_sec != null && (
            <span className="text-xs font-medium tabular-nums text-white">
              {formatDuration(asset.duration_sec)}
            </span>
          )}
        </div>
      )}

      {/* What found it in a search — top-left, giving way to the checkbox and the full line on hover. Beside the
          checkbox where nothing can hover: it's always there. */}
      {found?.flagged && (
        <div
          className={`pointer-events-none absolute ${
            onSelect ? "left-8 max-w-[calc(100%-6rem)] can-hover:left-1.5 can-hover:max-w-[calc(100%-4.5rem)]" : "left-1.5 max-w-[calc(100%-4.5rem)]"
          } top-1.5 truncate rounded-full bg-black/60 px-1.5 py-0.5 text-[11px] font-medium text-white transition-opacity duration-150 group-hover:opacity-0 ${
            selectionActive ? "opacity-0" : ""
          }`}
        >
          {found.label}
        </div>
      )}

      {/* Hover overlay */}
      <div
        className="pointer-events-none absolute inset-0 bg-linear-to-t from-black/70 via-transparent to-transparent opacity-0 transition-opacity duration-150 group-hover:opacity-100"
        aria-hidden
      />
      <div className="pointer-events-none absolute bottom-0 left-0 right-0 p-2 opacity-0 transition-opacity duration-150 group-hover:opacity-100">
        <div className="flex items-center gap-2">
          <span className="truncate text-sm font-medium text-white">
            {filename}
          </span>
          {isVideo && (
            <span className="shrink-0 rounded-sm bg-gray-700/80 px-2 py-0.5 text-xs text-gray-300">
              Video
            </span>
          )}
        </div>
        {libraryName && (
          <div className="mt-0.5 truncate text-xs text-gray-400">{libraryName}</div>
        )}
        {found?.flagged && (
          <div className="mt-0.5 line-clamp-2 text-xs text-gray-200">{foundByLine(found)}</div>
        )}
      </div>

      {/* Selection checkbox — top-left */}
      {onSelect && (
        <div
          role="checkbox"
          aria-checked={selected}
          aria-label="Select"
          className={`absolute left-1.5 top-1.5 z-10 flex h-5 w-5 items-center justify-center rounded border transition-all ${
            selected
              ? "border-indigo-500 bg-indigo-600"
              : `border-white/40 bg-black/30 ${selectionActive ? "" : "can-hover:opacity-0 group-hover:opacity-100"}`
          }`}
          onClick={(e) => {
            e.stopPropagation();
            onSelect(e);
          }}
        >
          {selected && (
            <svg className="h-3 w-3 text-white" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              <polyline points="20 6 9 17 4 12" />
            </svg>
          )}
        </div>
      )}

      {/* Selection ring */}
      {selected && (
        <div className="pointer-events-none absolute inset-0 rounded-lg ring-2 ring-indigo-500 ring-inset" />
      )}

      {/* Heart toggle — bottom-right: a favorite's always there, the others' on hover (always, where nothing can) */}
      {onFavoriteToggle && (
        <div
          role="button"
          aria-label={isFavorite ? "Remove from favorites" : "Add to favorites"}
          title={isFavorite ? "Remove from favorites" : "Add to favorites"}
          className={`absolute right-1.5 bottom-1.5 z-10 flex h-6 w-6 items-center justify-center rounded-full transition-all ${
            isFavorite
              ? "text-red-500"
              : "text-white/50 can-hover:opacity-0 group-hover:opacity-100 hover:text-red-400"
          }`}
          onClick={(e) => {
            e.stopPropagation();
            onFavoriteToggle(asset.asset_id);
          }}
        >
          <svg className="h-4 w-4 drop-shadow-md" viewBox="0 0 24 24" fill={isFavorite ? "currentColor" : "none"} stroke="currentColor" strokeWidth="2" aria-hidden>
            <path strokeLinecap="round" strokeLinejoin="round" d="M20.84 4.61a5.5 5.5 0 00-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 00-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 000-7.78z" />
          </svg>
        </div>
      )}

      {/* Rating indicators (stars, color — heart handled above) */}
      {rating && (
        <RatingBadges
          favorite={false}
          stars={rating.stars}
          color={rating.color}
          isVideo={isVideo}
        />
      )}
    </button>
  );
}

export const AssetCell = memo(AssetCellInner);
