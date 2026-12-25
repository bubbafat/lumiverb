import { lazy, type ComponentType } from "react";
import { LoadFailed } from "../components/LoadFailed";

type Page = { default: ComponentType };
type Load = () => Promise<Page>;

/** The app's main file, as a page of the site names it. It has another name in every build. (A browser extension may
 * have put a script of its own before it.) */
const mainFile = (page: Document) => page.querySelector('script[type="module"][src^="/assets/"]')?.getAttribute("src");

/** The main file the site names now. Null when the site can't be reached, or something else answers for it. */
async function mainFileNow(): Promise<string | null> {
  try {
    const answer = await fetch("/", { cache: "no-store" });
    if (!answer.ok) return null;
    return mainFile(new DOMParser().parseFromString(await answer.text(), "text/html")) ?? null;
  } catch {
    return null;
  }
}

/** The page's file, once it's asked for in advance (fetchPages) and didn't come. */
const missed = new Set<Load>();

/**
 * A page's own file. When it doesn't come though the site is there, the address is loaded again:
 * - An update takes away the files of the build before, so a page left open across one may ask for a file that's gone.
 *   Loaded again, it has the new build.
 * - It didn't come in advance either: some browsers remember that, and don't ask the site again.
 * Neither can go on and on: the page loaded again runs the build the site names, and has missed nothing yet.
 * Otherwise it says that it didn't load, with another try.
 */
export async function loadPage(load: Load): Promise<Page> {
  try {
    return await load();
  } catch (error) {
    const now = await mainFileNow();
    if (now && (now !== mainFile(document) || missed.has(load))) {
      window.location.reload();
      return new Promise(() => {}); // nothing more to draw here
    }
    // Another try is the whole page's, for the same reason. Not while the site is away: that would lose the app too.
    const tryAgain = async () => {
      if (await mainFileNow()) window.location.reload();
    };
    return {
      default: () => (
        <div className="p-6">
          <LoadFailed what="this page" error={error} onRetry={() => void tryAgain()} />
        </div>
      ),
    };
  }
}

const files: Load[] = [];

/** A page with a file of its own, fetched when it's first shown or by fetchPages. */
export function page(load: Load) {
  files.push(load);
  return lazy(() => loadPage(load));
}

/** Every page's file, shortly after the first one is shown: going to another never waits, also when the site has been
 * updated since. */
export function fetchPages(): () => void {
  const timer = setTimeout(() => {
    for (const load of files) load().then(() => missed.delete(load), () => missed.add(load));
  }, 2_000);
  return () => clearTimeout(timer);
}
