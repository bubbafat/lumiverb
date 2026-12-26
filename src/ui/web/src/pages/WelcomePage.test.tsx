import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import WelcomePage from "./WelcomePage";

const fetchMock = vi.fn();
const STEPS = ["storage", "network", "find", "ai", "people", "library"];
let role = "admin";
// The install's admin too: an account admin who isn't has no say in where previews live or who can open it.
let serverAdmin = true;
let done: string[] = [];
let detail = "normal";
// The account's folders on this server (a server admin's to give); null: every folder the server reads.
let folders: string[] | null = null;
let foldersHere = true; // on the Mac itself, or another device
// The face model's license: a server admin's to accept, once for the server.
let accepted = true;
let licenseVersion = "1";
const sent: { method: string; path: string; body: unknown }[] = [];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function producer(artifact: string, fields: unknown[]) {
  return { artifact, version: "1", title: artifact, media: ["image"], uniform: false, settings: {},
           settings_hash: "", fields, counts: null, scheduled: true, redoable: true, why_not: null, redo_stopped: false,
           redo_stopped_by: null, redo_stopped_at: null, paused: false, paused_by: null, paused_at: null, waiting: null };
}

function levelField(value: string) {
  return { key: "detail", label: "Detail", kind: "level", value, default: value, minimum: null, maximum: null, unit: "",
           advanced: false, fixed: null, remakes: false, choices: ["off", "low", "normal", "high"] };
}

function ai() {
  return { machines: [], jobs: [{
    job: "faces", label: "Faces", model: "buffalo_l", machines: 1, offering: 1, choices: ["buffalo_l"], built_in: true, fixed: "One model.",
    license: { model: "buffalo_l", version: licenseVersion, title: "InsightFace's license", text: `For research only, text ${licenseVersion}.`,
               links: [{ label: "Read InsightFace's license", url: "https://example.com/license" }],
               accepted, accepted_at: accepted ? "2026-12-24T12:00:00+00:00" : null, accepted_by: accepted ? "a@b.c" : null },
  }] };
}

beforeEach(() => {
  role = "admin";
  serverAdmin = true;
  done = [];
  detail = "normal";
  folders = null;
  foldersHere = true;
  accepted = true;
  licenseVersion = "1";
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("scrollTo", () => {});
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const path = new URL(url, "http://x").pathname.replace(/^\/v1/, "");
    sent.push({ method, path, body });
    // The caller's steps, as the server says (routers/tenant.py).
    const steps = serverAdmin ? STEPS : STEPS.slice(2);
    const progress = () => ({ steps, done, dismissed: false, finished: steps.every((s) => done.includes(s)) });
    if (path === "/me") return json({ email: "a@b.c", role, server_admin: role === "admin" && serverAdmin });
    if (path === "/tenant/setup" && method === "GET") return json(progress());
    if (path === "/tenant/setup") {
      done = body.done ?? done;
      return json(progress());
    }
    if (path === "/system/storage") {
      return json({ previews: "/d", data: "/d", previews_available: true, previews_free: 1, previews_total: 2,
                    data_free: 1, data_total: 2, same_disk: true, moving: null, changeable_here: true, libraries: [] });
    }
    if (path === "/system/backups") {
      return json({ folder: "/d/backups", default_folder: "/d/backups", changeable_here: true, running: null,
                    last_error: null, last_failed_at: null, next_at: new Date().toISOString(), backups: [] });
    }
    if (path === "/system/network") return json({ available: true, other_devices: false, addresses: [] });
    if (path === "/tenant/settings") return json({ trash_days: 30, folders, library_folders_here: foldersHere });
    if (path === "/ai" && method === "GET") return json(ai());
    if (path === "/ai/jobs/faces/license") {
      if (body.accepted !== licenseVersion) {
        return json({ error: { code: "acknowledgment_required", message: "Read it, then accept.", details: ai().jobs[0].license } }, 409);
      }
      accepted = true;
      return json(ai());
    }
    if (path === "/producers") {
      return json({ producers: [producer("lumiverb.image.faces", [levelField(detail)]), producer("lumiverb.video.faces", [levelField("low")]),
                                producer("lumiverb.location.guess", [{ key: "inference_minutes", label: "Inference window", kind: "int",
                                                        value: 360, default: 360, minimum: 5, maximum: 1440, unit: "min",
                                                        advanced: false, fixed: null }])] });
    }
    if (path === "/producers/lumiverb.image.faces/settings") {
      detail = body.settings.detail;
      return json(producer("lumiverb.image.faces", [levelField(detail)]));
    }
    if (path === "/libraries" && method === "POST") {
      return json({ library_id: "lib_1", name: body.name, root_path: body.root_path, is_public: false, cover_asset_id: null });
    }
    return json({}, 404);
  });
});

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  sent.length = 0;
});

function renderPage(path = "/welcome") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/welcome" element={<WelcomePage />} />
          <Route path="/" element={<p>Libraries page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const stepTitle = () => document.getElementById("step-title")?.textContent;

describe("WelcomePage", () => {
  it("starts with where previews live, says why and what skipping costs, and goes on", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { level: 2, name: "Where previews live" })).toBeTruthy();
    expect(screen.getByText(/Moving them later copies them all/)).toBeTruthy();
    expect(screen.getByText(/They stay in the data folder/)).toBeTruthy();
    expect(await screen.findByText("Backups")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Who can open it" })).toBeTruthy();
    expect(sent.find((s) => s.method === "PUT" && s.path === "/tenant/setup")?.body).toEqual({ done: ["storage"] });
  });

  it("picks up at the first step not done, and every step can be visited", async () => {
    done = ["storage", "network"];
    renderPage();
    expect(await screen.findByRole("heading", { level: 2, name: "What to find" })).toBeTruthy();
    const steps = screen.getByRole("list", { name: "Steps" });
    expect(within(steps).getByRole("button", { name: "✓ Where previews live" })).toBeTruthy();
    fireEvent.click(within(steps).getByRole("button", { name: "5. People" }));
    expect(stepTitle()).toBe("People");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(stepTitle()).toBe("AI machines");
  });

  it("sets how faces are found", async () => {
    done = ["storage", "network"];
    renderPage();
    const photos = await screen.findByRole("combobox", { name: "Faces in photos" });
    expect(screen.queryByRole("checkbox", { name: /Guess places/ })).toBeNull(); // each library's, as it's added
    expect((photos as HTMLSelectElement).value).toBe("normal");
    fireEvent.change(photos, { target: { value: "high" } });
    await vi.waitFor(() => expect(sent.some((s) => s.path === "/producers/lumiverb.image.faces/settings")).toBe(true));
    expect(sent.find((s) => s.path === "/producers/lumiverb.image.faces/settings")?.body).toEqual({ settings: { detail: "high" } });
  });

  it("asks for the face model's license before how faces are found, and stays on the step once it's accepted", async () => {
    done = ["storage", "network"];
    accepted = false;
    renderPage();
    const box = await screen.findByRole("region", { name: "InsightFace's license" });
    expect(within(box).getByText("For research only, text 1.")).toBeTruthy();
    expect(within(box).getByRole("link", { name: "Read InsightFace's license" }).getAttribute("href")).toBe("https://example.com/license");
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.getByText(/No faces are found until the license is accepted, here or later/)).toBeTruthy();
    fireEvent.click(await within(box).findByRole("button", { name: "Accept" }));
    expect(await screen.findByRole("combobox", { name: "Faces in photos" })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Faces in videos" })).toBeTruthy();
    expect(stepTitle()).toBe("What to find");
    expect(screen.getByRole("status").textContent).toMatch(/Accepted\. Faces start within a minute/);
    expect(screen.getByText(/Faces are found at Normal in photos/)).toBeTruthy();
    expect(sent.find((s) => s.path === "/ai/jobs/faces/license")).toEqual({ method: "PUT", path: "/ai/jobs/faces/license", body: { accepted: "1" } });
  });

  it("goes on without accepting: nothing is sent, and faces wait", async () => {
    done = ["storage", "network"];
    accepted = false;
    sent.length = 0;
    renderPage();
    await screen.findByRole("region", { name: "InsightFace's license" });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "AI machines" })).toBeTruthy();
    expect(sent.some((s) => s.path === "/ai/jobs/faces/license")).toBe(false);
  });

  it("shows the newer text when it changed since the page opened", async () => {
    done = ["storage", "network"];
    accepted = false;
    renderPage();
    const accept = await screen.findByRole("button", { name: "Accept" });
    licenseVersion = "2";
    fireEvent.click(accept);
    expect(await screen.findByText("For research only, text 2.")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/Its text changed/);
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(await screen.findByRole("combobox", { name: "Faces in photos" })).toBeTruthy();
  });

  it("leaves the license to the server admin: an account admin reads it and has no button", async () => {
    serverAdmin = false;
    accepted = false;
    renderPage();
    const box = await screen.findByRole("region", { name: "InsightFace's license" });
    expect(await within(box).findByText("Faces wait until this server's admin accepts it.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });

  it("adds the first library, then finishing goes to it", async () => {
    done = STEPS.slice(0, 5);
    renderPage();
    expect(await screen.findByRole("heading", { level: 2, name: "Your first library" })).toBeTruthy();
    fireEvent.change(await screen.findByRole("textbox", { name: "Library name" }), { target: { value: "Family" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Library folder" }), { target: { value: "/Volumes/Media/Photos" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /Guess places/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add library" }));
    expect((await screen.findByRole("status")).textContent).toContain("Family is added");
    expect(sent.find((s) => s.method === "POST" && s.path === "/libraries")?.body).toEqual(
      { name: "Family", root_path: "/Volumes/Media/Photos", infer_location: true });
    fireEvent.click(screen.getByRole("button", { name: "Finish" }));
    expect(await screen.findByText("Libraries page")).toBeTruthy();
    expect(done).toEqual(STEPS);
  });

  it("says where to add the first library from another device than the Mac", async () => {
    foldersHere = false;
    done = STEPS.slice(0, 5);
    renderPage();
    expect(await screen.findByText(/^Add it on the computer Lumiverb is installed on/)).toBeTruthy();
    expect(screen.queryByLabelText("Library folder")).toBeNull();
  });

  it("says where its first library may be when a server admin gave the account folders", async () => {
    done = STEPS.slice(0, 5);
    folders = ["/srv/media/ana"];
    renderPage();
    expect(await screen.findByText("/srv/media/ana")).toBeTruthy();
    expect(screen.getByText(/This account's folders:/)).toBeTruthy();
  });

  it("says nothing of folders where the account may choose any the server reads", async () => {
    done = STEPS.slice(0, 5);
    renderPage();
    expect(await screen.findByRole("heading", { level: 2, name: "Your first library" })).toBeTruthy();
    await vi.waitFor(() => expect(sent.some((s) => s.path === "/tenant/settings")).toBe(true));
    expect(screen.queryByText(/This account/)).toBeNull();
  });

  it("can be left and finished later", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "I'll finish later" }));
    expect(await screen.findByText("Libraries page")).toBeTruthy();
    expect(sent.some((s) => s.method === "PUT")).toBe(false);
  });

  it("leaves where previews live and who can open it to the server admin", async () => {
    serverAdmin = false;
    renderPage();
    expect(await screen.findByRole("heading", { level: 2, name: "What to find" })).toBeTruthy();
    const steps = screen.getByRole("list", { name: "Steps" });
    expect(within(steps).getAllByRole("button").map((b) => b.textContent)).toEqual(
      ["1. What to find", "2. AI machines", "3. People", "4. Your first library"]);
    expect(sent.some((s) => s.path === "/system/storage" || s.path === "/system/network")).toBe(false);
  });

  it("is an admin's", async () => {
    role = "editor";
    renderPage();
    expect(await screen.findByText("Only an admin sets Lumiverb up.")).toBeTruthy();
  });
});
