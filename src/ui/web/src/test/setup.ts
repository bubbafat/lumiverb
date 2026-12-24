// Node 25 and later have a Web Storage of their own: its global localStorage
// (and sessionStorage) is undefined without --localstorage-file, and it shadows
// jsdom's, so a test's token or setting went nowhere. Use jsdom's.
const own = (globalThis as unknown as { jsdom?: { window: Window } }).jsdom?.window;
for (const name of ["localStorage", "sessionStorage"] as const) {
  if (own && typeof (globalThis as Record<string, unknown>)[name] !== "object") {
    Object.defineProperty(globalThis, name, { value: own[name], configurable: true, writable: true });
  }
}

// Pictures a test's page kept in memory never reach the next test.
import { afterEach } from "vitest";
import { forgetPictures } from "../api/pictureMemory";
afterEach(() => forgetPictures());

// Two siblings with one key: React only warns, and later leaves the old one on the page beside the new. A passing
// test's output often isn't shown, so the test fails instead.
const sameKey: unknown[] = [];
const consoleError = console.error;
console.error = (...args: unknown[]) => {
  if (String(args[0]).includes("two children with the same key")) sameKey.push(args[1]);
  consoleError(...args);
};
afterEach(() => {
  const keys = sameKey.splice(0);
  if (keys.length > 0) throw new Error(`Siblings with the same key: ${[...new Set(keys)].join(", ")}`);
});
