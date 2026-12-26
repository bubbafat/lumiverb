/** What's in the app's first file, which everyone gets, a visitor with a shared link too: main.tsx and all it imports
 * outright. A page with a file of its own (loadPage.tsx) that one of them imports as well would come along. */
import { expect, it } from "vitest";

const sources = import.meta.glob("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

/** The files `file` imports outright: not its types, nor what it loads later (`import(...)`). */
function importsOf(file: string): string[] {
  const from = [...sources[file].matchAll(/^(?:import|export)\s(?!type\s)[^;]*?from\s+"(\.[^"]+)"/gm)].map((m) => m[1]);
  return from.flatMap((path) => {
    const at = new URL(path, `http://x/${file}`).pathname.slice(1);
    return [`./${at}.tsx`, `./${at}.ts`, `./${at}/index.ts`].filter((name) => name in sources);
  });
}

function firstFile(): Set<string> {
  const all = new Set(["./main.tsx"]);
  for (const file of all) for (const next of importsOf(file)) all.add(next);
  return all;
}

it("holds the pages a shared link opens, the grid and signing in, and no others", () => {
  const all = [...firstFile()];
  expect(all.filter((f) => f.startsWith("./pages/")).sort()).toEqual([
    "./pages/AllPhotosPage.tsx", "./pages/BrowsePage.tsx", "./pages/LoginPage.tsx", "./pages/NamedLinkPage.tsx",
    "./pages/PublicProjectPage.tsx",
  ]);
  expect(all).toContain("./components/Lightbox.tsx"); // it does follow imports
});

it("leaves out what's around the pages of someone signed in", () => {
  const all = firstFile();
  for (const name of ["AppShell", "Sidebar", "BottomNav", "CommandPalette", "PasswordWindow"]) {
    expect(`./components/${name}.tsx` in sources, name).toBe(true);
    expect(all.has(`./components/${name}.tsx`), name).toBe(false);
  }
});
