import type { QueryItem } from "../api/client";
import type { BrowseItem } from "../api/types";

/** A query's clip as the grid and lightbox take it. */
export function queryClip(item: QueryItem): BrowseItem {
  return {
    asset_id: item.asset_id,
    library_id: item.library_id,
    library_name: item.library_name,
    rel_path: item.rel_path,
    file_size: item.file_size,
    file_mtime: null,
    content_hash: null,
    media_type: item.media_type,
    width: item.width,
    height: item.height,
    taken_at: item.taken_at,
    status: item.status,
    duration_sec: item.duration_sec,
    camera_make: item.camera_make,
    camera_model: item.camera_model,
    iso: item.iso,
    aperture: item.aperture,
    focal_length: item.focal_length,
    focal_length_35mm: item.focal_length_35mm,
    lens_model: item.lens_model,
    flash_fired: item.flash_fired,
    gps_lat: item.gps_lat,
    gps_lon: item.gps_lon,
    // Whether it has faces: the lightbox's faces button, and a video's People.
    face_count: item.face_count,
    created_at: item.created_at,
    changed_at: item.changed_at ?? null,
    search_context: item.search_context,
  };
}
