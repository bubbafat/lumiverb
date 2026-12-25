import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import type { Eta, NotCountedWhy, SchedulerStatus } from "../../api/client";
import { headline, NotRunning } from "./NotRunning";

afterEach(cleanup);

/** An eta with these left out: [title, why]. */
function eta(caught_up: number | null, ...left: [string, NotCountedWhy][]): Eta {
  return { producers: {}, pools: {}, caught_up, jobs: [],
           not_counted: left.map(([title, why]) => ({ artifact: title, title, why })) };
}

// Robert's own install, Dec 25.
const FIVE = eta(0, ["Descriptions and tags", "off"], ["Text in images (OCR)", "off"], ["Scene descriptions", "off"],
                 ["Faces", "license"], ["Faces in videos", "license"]);

function show(e: Eta, { admin = true, serverAdmin = true, state = "running" as SchedulerStatus["state"] } = {}) {
  render(<MemoryRouter><NotRunning eta={e} state={state} admin={admin} serverAdmin={serverAdmin} /></MemoryRouter>);
}

const lines = () => screen.getAllByRole("listitem").map((li) => li.textContent);

describe("headline", () => {
  it.each([
    ["nothing left out", eta(0), "Caught up."],
    ["five off", FIVE, "Caught up. 5 features are off."],
    ["work left", eta(600, ["Faces", "license"]), "About 10 min left. 1 feature is off."],
    ["seconds left", eta(20), "Under a minute left."],
    ["weeks left", eta(40 * 86400), "Over a month left."],
    ["one paused", eta(null, ["Faces", "paused"]), "Caught up. 1 feature is paused."],
    ["one off, one paused", eta(null, ["Faces", "off"], ["Transcripts", "paused"]), "Caught up. 2 features aren't running."],
    ["its machine offline: work's stuck", eta(0, ["Faces", "offline"]), "1 feature isn't running."],
    ["work left and a machine that can't be used", eta(600, ["Faces", "unusable"]), "About 10 min left. 1 feature isn't running."],
    ["no pace yet", eta(null, ["Faces", "not_known_yet"]), "Working out how long is left."],
    ["no pace yet, and one off", eta(null, ["Faces", "off"], ["Transcripts", "not_known_yet"]),
     "Working out how long is left. 1 feature is off."],
  ])("%s", (_, e, says) => expect(headline(e, "partly")).toBe(says));

  it("says only Paused when everything is", () => expect(headline(FIVE, "paused")).toBe("Paused."));
});

describe("NotRunning", () => {
  it("counts each cause, with a link to what can be done about it", () => {
    show(FIVE);
    expect(lines()).toEqual(["3 need an AI modelChoose a model", "2 need a license acceptedSee the license"]);
    for (const name of ["Choose a model", "See the license"]) {
      expect(screen.getByRole("link", { name }).getAttribute("href")).toBe("/settings/ai");
    }
    expect(screen.getByRole("link", { name: /^Help/ }).getAttribute("href")).toContain("#features-that-are-off");
  });

  it("shows which they are when asked", () => {
    show(FIVE);
    expect(screen.queryByText(/Scene descriptions/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show which" }));
    expect(screen.getByText("Descriptions and tags, Text in images (OCR), Scene descriptions")).toBeTruthy();
    expect(screen.getByText("Faces, Faces in videos")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Hide which" }));
    expect(screen.queryByText("Faces, Faces in videos")).toBeNull();
  });

  it("links only to what the person can do: an account admin chooses models, a server admin accepts licenses", () => {
    show(FIVE, { serverAdmin: false });
    expect(screen.getByRole("link", { name: "Choose a model" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "See the license" })).toBeNull();
    cleanup();
    show(FIVE, { admin: false, serverAdmin: false });
    expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual(["Help"]);
    expect(lines()).toEqual(["3 need an AI model", "2 need a license accepted"]);
  });

  it("is one line when nothing is left out, or everything is paused", () => {
    show(eta(0));
    expect(screen.queryByRole("list")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    cleanup();
    show(FIVE, { state: "paused" });
    expect(screen.getByText("Paused.")).toBeTruthy();
    expect(screen.queryByRole("list")).toBeNull();
  });
});
