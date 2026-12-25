// Long enough for any browser (Safari included) to start the download.
const REVOKE_URL_MS = 60_000;

/** Have the browser save a file the page asked the server for (a plain link to it couldn't say who's asking). */
export function saveFile({ blob, filename }: { blob: Blob; filename: string }) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), REVOKE_URL_MS);
}
