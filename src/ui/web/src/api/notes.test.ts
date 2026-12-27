import { afterEach, describe, expect, it, vi } from "vitest";
import { deleteNote, updateNote } from "./client";

/** A note is written over, or deleted as, the one its writer saw: the request says which (`replaces`). */

const T1 = "2026-01-02T03:04:05+00:00";

function stubFetch(body: unknown) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
  return calls;
}

const sent = (call: { init?: RequestInit }) => JSON.parse(String(call.init?.body));

afterEach(() => vi.unstubAllGlobals());

describe("updateNote", () => {
  it("says which note it's written over, and that there was none", async () => {
    const calls = stubFetch({ note: "Beach day", note_author: null, note_updated_at: T1 });
    await updateNote("ast_1", "Beach day", T1);
    await updateNote("ast_1", "Beach day", null);
    expect(calls.map((c) => [c.url, c.init?.method])).toEqual([
      ["/v1/assets/ast_1/note", "PUT"],
      ["/v1/assets/ast_1/note", "PUT"],
    ]);
    expect(calls.map(sent)).toEqual([
      { text: "Beach day", replaces: T1 },
      { text: "Beach day", replaces: null },
    ]);
  });

  it("leaves it out when not told, which saves over whatever is there", async () => {
    const calls = stubFetch({ note: "Beach day", note_author: null, note_updated_at: T1 });
    await updateNote("ast_1", "Beach day");
    expect(sent(calls[0])).toEqual({ text: "Beach day" });
  });
});

describe("deleteNote", () => {
  it("deletes the note it names and no other: an empty note saved over that one", async () => {
    const calls = stubFetch({ note: null, note_author: null, note_updated_at: null });
    const now = await deleteNote("ast_1", T1);
    expect(calls[0].url).toBe("/v1/assets/ast_1/note");
    expect(calls[0].init?.method).toBe("PUT");
    expect(sent(calls[0])).toEqual({ text: "", replaces: T1 });
    expect(now.note).toBeNull();
  });
});
