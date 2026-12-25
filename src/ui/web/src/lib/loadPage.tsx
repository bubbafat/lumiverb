import { lazy, type ComponentType } from "react";
import { LoadFailed } from "../components/LoadFailed";

type Page = { default: ComponentType };

/** The app's main file, as a page of the site names it. It has another name in every build. */
const mainFile = (page: Document) => page.querySelector('script[type="module"][src]')?.getAttribute("src");

/** Whether the site has been updated since this page was opened: its start page names another main file. */
async function updatedSince(): Promise<boolean> {
  try {
    const answer = await fetch("/", { cache: "no-store" });
    if (!answer.ok) return false;
    const now = mainFile(new DOMParser().parseFromString(await answer.text(), "text/html"));
    return !!now && now !== mainFile(document);
  } catch {
    return false;
  }
}

/**
 * A page's own file. An update takes away the files of the build before, so a page left open across one may ask for a
 * file that's gone: the address is loaded again, with the new build. (Once: it then runs the main file the site names.)
 * Otherwise it says that it didn't load, with another try.
 */
export async function loadPage(load: () => Promise<Page>): Promise<Page> {
  try {
    return await load();
  } catch (error) {
    if (await updatedSince()) {
      window.location.reload();
      return new Promise(() => {}); // nothing more to draw here
    }
    // The browser may remember that a file didn't load, so another try is the whole page's.
    return {
      default: () => (
        <div className="p-6">
          <LoadFailed what="this page" error={error} onRetry={() => window.location.reload()} />
        </div>
      ),
    };
  }
}

const files: (() => Promise<Page>)[] = [];

/** A page with a file of its own, fetched when it's first shown or by fetchPages. */
export function page(load: () => Promise<Page>) {
  files.push(load);
  return lazy(() => loadPage(load));
}

/** Every page's file, shortly after the first one is shown: going to another never waits, also when the site has been
 * updated since. One that doesn't come is asked for again when it's shown. */
export function fetchPages(): () => void {
  const timer = setTimeout(() => files.forEach((load) => load().catch(() => {})), 2_000);
  return () => clearTimeout(timer);
}
