/** What a browse page's address called each filter before they were all f=type:value. */
const OLD: Record<string, string> = {
  q: "query", tag: "tag", media_type: "media", library_id: "library",
  camera_make: "camera_make", camera_model: "camera_model", lens_model: "lens", color: "color", person_id: "person",
};
const OLD_YES_NO: Record<string, string> = {
  favorite: "favorite", has_gps: "has_gps", has_faces: "has_faces", has_exposure: "has_exposure",
  has_rating: "has_rating", has_color: "has_color",
};
const OLD_RANGES: [min: string, max: string, type: string][] = [
  ["iso_min", "iso_max", "iso"],
  ["aperture_min", "aperture_max", "aperture"],
  ["focal_length_min", "focal_length_max", "focal_length"],
  ["exposure_min_us", "exposure_max_us", "exposure"],
  ["star_min", "star_max", "stars"],
];

function range(lo: string | null, hi: string | null): string {
  if (lo && hi) return lo === hi ? lo : `${lo}-${hi}`;
  return lo ? `${lo}+` : `-${hi ?? ""}`;
}

/** An old browse address (?q=boat&favorite=true, from a bookmark or a search saved long ago) in today's words
 * (?f=query:boat&f=favorite:yes); null for one with nothing old in it. */
export function fromOldAddress(address: URLSearchParams): URLSearchParams | null {
  const next = new URLSearchParams(address);
  let old = false;
  const take = (...keys: string[]): (string | null)[] => {
    const values = keys.map((key) => next.get(key));
    if (values.some((v) => v !== null)) {
      old = true;
      for (const key of keys) next.delete(key);
    }
    return values;
  };

  for (const [key, type] of Object.entries(OLD)) {
    const [value] = take(key);
    if (value !== null) next.append("f", `${type}:${value}`);
  }
  for (const [key, type] of Object.entries(OLD_YES_NO)) {
    const [value] = take(key);
    if (value !== null) next.append("f", `${type}:${value === "true" ? "yes" : "no"}`);
  }
  for (const [min, max, type] of OLD_RANGES) {
    const [lo, hi] = take(min, max);
    if (lo || hi) next.append("f", `${type}:${range(lo, hi)}`);
  }
  const [from, to] = take("date_from", "date_to");
  if (from || to) next.append("f", `date:${from ?? ""},${to ?? ""}`);
  const [lat, lon, radius] = take("near_lat", "near_lon", "near_radius_km");
  if (lat && lon) next.append("f", `near:${lat},${lon},${radius ?? "1"}`);

  return old ? next : null;
}
