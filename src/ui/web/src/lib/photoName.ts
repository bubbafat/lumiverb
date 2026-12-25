import { photoTitle } from "./pageTitle";

/** What a photo is called where it can't be seen (a screen reader): its file's name, or, for a visitor, who isn't
 * told file names, what it is and the day it was taken. */
export function photoName(clip: { rel_path: string; media_type: string; taken_at?: string | null }): string {
  const file = clip.rel_path.slice(clip.rel_path.lastIndexOf("/") + 1);
  if (file) return file;
  const kind = photoTitle(null, clip.media_type);
  const title = photoTitle(clip.taken_at, clip.media_type);
  return title === kind ? kind : `${kind}, ${title}`;
}
