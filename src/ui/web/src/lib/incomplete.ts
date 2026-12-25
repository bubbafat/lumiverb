/** Files whose end is missing, as a copy that stopped leaves them (the server's cut_off: src/processing/cut_off.py). */

/** The guide's section on them (docs/guide/troubleshooting.md): tests/test_docs_site.py checks it's there. */
export const INCOMPLETE_HELP = "https://docs.lumiverb.io/troubleshooting.html#incomplete-files";

/** All photos, only these. */
export const INCOMPLETE_FILTER = { type: "cut_off", value: "yes" };
