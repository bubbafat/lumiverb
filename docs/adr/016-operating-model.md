# ADR-016: Operating Model

## Status

Accepted. Phases 0 to 4 are done: phase 4's last endpoints, CLIP and faces, run on AI machines too since ADR-022 (Lumiverb's AI worker). Phase 1's native-app leftovers wait with the native apps (paused).

This ADR sets the direction for Lumiverb. Where another doc in this repo disagrees with it, this ADR wins and that doc is out of date. The working version, with discussion and the decision log, is the "Lumiverb Operating Model" doc (https://claude.ai/artifact/UuLm2upRoZKRbrvR59SvqM).

## Progress

| Phase | Description | Status |
|-------|-------------|--------|
| 0 | Groundwork and safety: this ADR, doc updates, stop overwriting human data, safe scanning | Done |
| 1 | Projects and send to editor (v1) | Done on the server and the web, with project trash. Left, with the native apps (paused): real editor imports on a Mac; renaming collections to projects in the macOS and iOS apps |
| 2 | One server: one machine schedules all processing and reads storage read-only | Done: the scheduler does all processing (a Mac's Homebrew install runs it; media's Lumiverb is stopped since Oct 11). The macOS app's AI and its scan are retired (Oct 14): it browses, and reports no changes (the full scan every 15 minutes finds them); a library may be read by a device instead (ADR-018) |
| 3 | Lineage and reconciliation | Done: lineage and the reconciler; one producer per artifact (OCR apart from descriptions); the models chosen in Settings → AI; a change of settings or model asks what becomes of what was made (ADR-018 decision 6) |
| 4 | Producers and endpoints | Producers done: each is one folder (spec and work), run by one runner; pools, AI jobs, flags and cascades come from the spec, so a producer ships as one folder with no pipeline edits (tested); the scheduler is the only orchestrator (`lumiverb enrich` asks it). Endpoints: the account's AI machines, each with its jobs and how many requests it takes at once: descriptions, transcripts on a server's, and CLIP and faces on Lumiverb's AI worker (ADR-022), the built-in machine doing them as before |

## Overview

Lumiverb is the step between "I shot 400 clips" and "the right clips are in my editor." Its job is find, collect, send: search and enrichment exist so footage can be found fast, and the hand-off to Resolve, Premiere or Final Cut is where that work pays off.

Two principles shape everything else. Lumiverb never owns originals: it reads media where it lives and owns only what it derives and what the user tells it. Everything Lumiverb derives is rebuildable: proxies, thumbnails, transcripts, descriptions and embeddings are a cache of the footage, not a record of it.

Today processing happens wherever a client happens to run (the Python CLI or the macOS app), several artifacts have two producers that overwrite each other, nothing records how a derived file was made, and human data is overwritten in five places. This ADR replaces that with one machine (the server) that schedules all processing, one producer per artifact, lineage on every derived artifact, and reconciliation instead of manual enqueueing.

## Motivation

- **Human data gets lost.** Re-running face detection deletes confirmed person assignments. Un-assigning a face leaves no record, so upkeep re-assigns it within 5 minutes. Dismissed people are forgotten after re-detection. A rescan un-trashes files the user trashed. Manual transcripts get overwritten. (Code references below.)
- **Two producers, last write wins.** Faces, CLIP embeddings and transcripts are each produced by both the Python CLI and the macOS app, with different runtimes or models. Whichever ran last owns the value. Mac-only models (Apple Vision, FeaturePrint) can't run anywhere else, which matters most for embeddings that must be uniform.
- **Nothing knows what is stale.** Only vision, CLIP and face detection record a model. Proxies, previews, scenes, transcripts and OCR record nothing, and no settings are recorded anywhere. After a model or setting change there is no way to find what needs rebuilding.
- **Processing depends on which machine is awake.** Enrichment runs only while a client is running on a machine that can read the files, so footage on a sleeping Mac waits.
- **The hand-off doesn't exist.** There is no way to get a set of clips into an editor, and video "proxies" are one still frame plus a 10-second preview, not full length.

## Design

### Principles

These are the rules other docs defer to.

1. **Originals are read-only.** Lumiverb reads originals in place. It never writes, moves or renames them, and never uploads them to the API or object storage. Only proxies and derived data are stored. *One exception:* a phone's photos and videos are added to the one library a server admin chose for them, and nothing already there is touched ([ADR-027](027-phone-backup.md)).
2. **Three kinds of data.** Every piece of data is exactly one of these:

   | Kind | Examples | Owner | Regenerable? |
   |---|---|---|---|
   | Originals | Camera video, audio, stills | Storage | No. Lumiverb only reads them. |
   | Human data | Projects, labels, person names, corrections, trash, path filters, settings | The user | No. Never overwritten automatically. |
   | Derived data | Probes, proxies, thumbnails, embeddings, transcripts, descriptions, faces | Lumiverb | Yes, at any time. |

3. **Human data is never overwritten automatically.** A correction to a derived value (naming a face cluster, fixing a description, un-assigning a face) is human data layered over the derived value. When the derived value is regenerated, the correction still wins.
4. **Derived data is a cache with lineage.** Every derived artifact is a function of four inputs: the original (its content hash, naming its scheme: `sha256:` for a file up to 64 MiB, `fp1:` for a sampled 3 MiB of a bigger one, `src/shared/content_hash.py`), the producer, the producer's version, and the settings that affect its output. Each artifact records that lineage. If any input changes, the artifact is stale and can be rebuilt without anyone deciding what the right value was.
5. **Desired-state reconciliation.** The system compares what should exist with what does and sorts every artifact into missing, stale or current. Missing work runs right away at high priority. Stale work is flagged and upgraded in the background when the user approves. Retries, failures, partial runs and empty outputs collapse into one idea: an artifact that isn't current yet.
6. **One producer per artifact kind.** A producer declares the milestone it needs (never another producer by name), which assets it applies to (a condition such as "only video"), which of its settings change its output, and which scarce resources it uses. AI producers also name a model and an endpoint. Producers are first-party for now. *As built:* a producer declares by name the data it reads and makes (ADR-024), and what it waits for is worked out from what it reads; an installed plug-in's work is a producer too (ADR-023).
7. **Milestones, not a chain of workers.** Discovered (the asset exists and has an identity) → Probed (technical facts known) → Rendered (proxies and thumbnails exist) → Enriched (AI outputs exist) → Indexed (searchable). A producer whose prerequisites can never exist is disabled with a stated reason instead of failing on every asset. *As built:* the milestones are the named data themselves (ADR-024): a producer waits until what it reads is made, and every wait says why (`src/shared/waits.py`).
8. **Paths are resolved, not stored.** The catalog stores a library root and each asset's path relative to it, Unicode-normalized to NFC. A full path is built when needed, for whoever needs it: the server's mount, an edit station's mount, or an export prefix. No machine-specific absolute path is treated as truth.
9. **Surprising outcomes need explicit agreement.** When an action may do something the user doesn't expect (re-embedding a whole library, replacing edited values), the prompt spells out the outcome and the confirm button names the action ("Re-embed all 12,408 assets"), not a default Yes. **The API requires that agreement, not just the UI:** the request must carry the user's choice, or it's refused (409, with the facts), so every client (web, CLI, macOS, iOS) has to show the facts and ask. Moving an asset or a project to the trash is reversible and needs none.
10. **Deleting goes through the trash.** Assets, projects and libraries follow one pattern: delete → trash → restore or delete forever. Deleting for good is a separate, explicit step, and it says what else it touches (the projects a clip is in) before it runs.
11. **A change keeps what exists until it's replaced.** Through any change that corrects itself (new settings, a new producer version or model, a remake, a re-scan, a move, a restore), every derived artifact stays as it was, served and searchable, until its replacement is saved; then the two are swapped in one step. If the replacement fails, the old one stays. Embeddings can't mix two models in one search, so a model change keeps searching with the old model until the new one covers the library, then switches over. This is about changes that correct themselves, not removal a person asked for (turning a feature off, the trash). Robert, 2026-10-12: "always keep existing data when going through a change that will eventually self-correct. This keeps the system functional as long as possible."

### Roles

Lumiverb has three roles. They can be separate machines or share one.

| Role | Does | Today |
|---|---|---|
| Storage | Holds the originals. Lumiverb reads from it and never writes to it. | A Mac Studio's NVMe DAS |
| Server | Runs the catalog (API, Postgres with its own search: ADR-019 replaced Quickwit), schedules all producers, holds derived media, serves the web UI. Reaches storage over the network, read-only. | A Linux box with an NVIDIA GPU |
| Edit stations | Where cutting happens, and where the web UI is used to find and collect. | The Mac Studio (masters), a MacBook (proxies) |

The macOS app keeps browsing. Its built-in AI (Apple Vision faces and OCR, CoreML ArcFace, FeaturePrint, whisper.cpp) retired in phase 2 (Oct 14), and its scan with it: it scans nothing and reports no changes. The server can't watch a network mount for changes, so it scans each library in full every 15 minutes, and scans changes reported to it (`POST /v1/changes`, `lumiverb library report-changes`) at once.

### AI inference runs at named endpoints

Where inference runs is configuration, not architecture.

- A named endpoint has a URL, an optional key and a concurrency limit. Any API URL can be used, including Ollama on a Mac. One endpoint can pool several machines serving the same model.
- Each AI producer picks a model and an endpoint, optionally per media type. Local GPU and encoder slots are scheduled the same way.
- Lineage records the model, not the endpoint, so moving work between machines makes nothing stale. Changing an endpoint or a concurrency limit is not an output-affecting change.
- No model may be platform-specific: no Apple Vision, CoreML or FeaturePrint.
- Embedding models (CLIP, faces) must be uniform: one per library, served from any number of endpoints. Descriptions, OCR and transcripts can vary by media type.

### Projects and collections

These are two different things, and the names are reserved:

- A **project** is transient and many-to-many: a named, unordered set of whole assets for one job, such as "Customer Video 123". Create it, find media, send it to the editor, relink if needed, then archive or delete it. Archive means done but kept: it leaves the lists and pickers and still opens and exports. Delete moves it to the trash; restoring it can bring back its trashed clips too, and deleting it for good never touches its clips. A clip can be in many projects. A project holds the clips put in it (Robert, Oct 9: projects are explicit); a search is kept as a saved search, and can be saved as a project of the clips it finds then. **What the code calls "collections" today are projects**, and phase 1 renames them everywhere (tables, API routes, CLI, web, macOS and iOS).
- A **collection** is a long-lived container where each piece of media lives once. It doesn't exist yet; the name is kept free for it.

### v1: find, collect, send

v1 gets whole clips into the editor. Find is today's search, similarity and enrichment. Collect is projects. Send exports a project as a bin of master clips: FCP7 XML (shown as "DaVinci Resolve / Premiere Pro") or FCPXML ("Final Cut Pro"), pointing at `file://{prefix}/{rel_path}`, where the prefix is the library's ingest root unless the export supplies another (a travel SSD). No per-machine path state is kept on the server, and proxies are never exported.

The editor owns ordering, in/out points, subclips, markers, timelines and camera clock correction. Lumiverb hands off file references and does not carry editorial decisions or fix capture metadata.

### Analysis proxies

DAM proxies are full-length analysis proxies (low resolution, with audio) for transcription, scene detection and vision. They are not edit proxies; the editor's proxies are managed outside Lumiverb.

### Upgrades and corrections (phase 3)

Only output-affecting changes (a model, a prompt, a setting in the lineage hash) start an upgrade:

1. "NNN assets were made with the old model or settings. Upgrade them now?" No means not now: they stay listed as stale, with an Upgrade action on the producer.
2. If any carry user edits: "M of them have your edits." **Keep my edits** (the default: regenerate underneath and re-apply them), **Replace my edits** (kept in history), or **Skip edited assets**.
3. A uniform model (CLIP, faces) can't be upgraded in part. The prompt says every asset will be re-embedded in the background, similarity and clustering use the old model until it finishes, and face names carry over. The confirm button names the action; Cancel keeps the current model.

Decided (Robert, Oct 9): changing a setting or a model is the approval (stale work is redone after anything missing, with a Stop per producer), and edits keep only the latest: a person's description, tags, OCR text or transcript is the one copy, the machine's is dropped and never comes back over it, and a tag edit fixes the whole list. Removing what a person wrote leaves none, and the machine makes it again. Earlier proposal, superseded for those: whole-value overrides that keep the regenerated value underneath, and tag edits as adds and removes on top of model output. Still proposed: corrections tied to a region (faces, transcript words, scenes) are anchored in media terms (a time range or bounding box), re-applied by overlap after regeneration, and each ends as re-applied, satisfied or needs review, never dropped silently. Faces get full anchoring first, including "not this person".

### What changes from today

| Today | Under this ADR |
|---|---|
| Processing runs on the machine that holds the files (CLI or macOS app) | The server schedules all processing; storage is mounted read-only |
| macOS app enriches with Apple Vision, CoreML, FeaturePrint, whisper.cpp | Retired in phase 2, with the app's scan; the app browses |
| Two producers each for faces, CLIP and transcripts | One producer per artifact |
| `lumiverb enrich` and `MISSING_CONDITIONS` decide what runs | A reconciler computes missing, stale and current |
| Library scanner | Discovery: gives each asset its identity. Not a producer |
| Workers: EXIF, proxies, video index, vision, CLIP, transcription, faces, search sync | Producers at Probed (EXIF), Rendered (proxies, video index), Enriched (vision, CLIP, transcription, faces) and Indexed (search sync) |
| Asset trash, path filters, person names | Human data |
| "Collections" | Projects |
| Tenant isolation, API keys, roles | Unchanged |

## Edge Cases

| Scenario | Behavior |
|---|---|
| User trashes an asset, then a rescan finds the file still on disk | Stays trashed. Trash is human data. |
| A file goes missing (unmounted share, moved), then comes back | Proposed: restored automatically. Missing-on-disk is a fact about storage, not a user decision, so it is stored apart from user trash. Today both use `deleted_at`, which is why ingest clears it. |
| Storage unmounted, or mounted but empty, during a scan | No deletions. The server asks first (409 `mass_missing`) before marking more than 50 clips and more than half of a library's clips in sight missing; scanners send a scan's missing clips in one request, and skip them unless told the files are gone (Oct 9: moved from the clients, which had 5% on the Mac and half in Python, to one rule on the server). The scheduler never answers it: a person does, with `lumiverb scan --allow-mass-delete`. |
| Same file name in NFD (macOS) and NFC (Linux) form | One asset. `rel_path` is NFC everywhere. |
| Face re-detection on an asset with confirmed faces | Confirmed assignments, "not this person" records and dismissals survive. |
| User un-assigns a face | A negative record keeps upkeep from re-assigning it to that person. |
| Re-transcription of a video with a manual transcript | The manual transcript stays. |
| Endpoint or concurrency limit changes | Nothing becomes stale. |
| CLIP or face model changes | The whole library is re-embedded after explicit agreement; there is no partial state. |
| Storage asleep (Mac Studio off) | Proposed: enrichment continues from analysis proxies; only discovery, probing and rendering wait. |
| Producer whose prerequisites can never exist | Disabled with a stated reason, not failing per asset. |

Known limitations after phase 0 (accepted for now; each is a follow-up):

| Limitation | Effect | Follow-up |
|---|---|---|
| A "not this person" on a face that re-detection doesn't find again is dropped with the face | If a later detection of the same face isn't paired, it can be auto-assigned to that person again | Narrow; revisit with region-anchored corrections (phase 3) |
| Re-detection pairs a face with its old self only within embedding distance 0.4 | The same face seen more than 0.4 apart becomes a second face next to the kept confirmed one (nothing is lost); identical twins closer than 0.4 can still be paired | Tune the gate on real Apple Vision vs InsightFace data |
| Trash is tracked by path | A trashed file that is renamed or moved on disk comes back as a new asset | Use the stored content hash to recognise it |
| The macOS scanner doesn't read the trashed list | It re-uploads trashed files and logs a 409 for each, every scan; no data changes | Resolved (Oct 14): the macOS app scans nothing; the server's scheduler scans every library |
| Assets marked missing have no listing or purge UI | They wait, with their human data, until the file returns or someone purges them by id | A "missing files" view |
| Two rows whose paths differ only in Unicode form are left as they are by the migration | The NFD one is marked missing on the next scan | Merge them by hand; the migration logs the count |

## Code References

Phase 0 targets, read from the repo on 2026-10-07:

| Area | File | Notes |
|---|---|---|
| Face re-detect wipes confirmations | `src/server/repository/faces.py` `submit_faces` | Deletes all faces and their `face_person_matches`, confirmed or not |
| Un-assign leaves no record | `src/server/repository/people.py` `unassign_face` | Upkeep's propagation re-assigns within 5 minutes |
| Dismissals lost after re-detect | `src/server/repository/people.py` `cleanup_empty_dismissed`; `POST /v1/upkeep/cleanup-dismissed` (`lumiverb maintenance cleanup-dismissed`; a faces redo no longer calls it) | Dismissed people with zero matches are deleted |
| Rescan un-trashes | `src/server/api/routers/ingest.py` (`existing.deleted_at = None`) | Scanner soft-deletes missing files with the same `deleted_at` as user trash (`src/processing/scan.py` `_detect_deletions`) |
| Manual transcripts overwritten | `src/server/api/routers/assets.py` `submit_transcript` | `source` is accepted but never stored |
| No mass-deletion guard in Python | `src/processing/scan.py` `run_scan` | macOS had one in its scan (5% / 50 files). Resolved: one rule on the server (409 `mass_missing`, Oct 9), and the macOS app's scan is gone (Oct 14) |
| No NFC normalization in Python | `src/processing/ingest.py` (file discovery, `rel_path`) | macOS normalized in its scan. Resolved: `rel_path` is NFC everywhere, and the macOS app's scan is gone (Oct 14) |
| What runs today | `src/server/repository/assets.py` `MISSING_CONDITIONS` | Replaced by the reconciler in phase 3 |
| Closest model for reconciliation | `src/server/upgrade/` | Upgrade-step registry |
| Projects (formerly "collections") | `src/server/api/routers/projects.py` | Smart evaluation caps at 1,000 assets with no `next_cursor` |

## Doc References

Updated alongside this ADR so they no longer contradict it:

- `docs/architecture.md` — principles and processing model
- `docs/adr/014-native-clients.md` — macOS enrichment and "inference stays client-side" superseded
- `docs/cursor-cli.md`, `.cursor/rules/cli.mdc` — where the CLI runs; source files are never uploaded
- `.cursor/rules/architecture.mdc` — this ADR wins on conflict; stale "Phase 1 scope" rules removed
- `CLAUDE.md` — topology
- `README.md` — privacy line

Each phase updates `docs/cursor-api.md` and `docs/cursor-cli.md` for the endpoints and commands it changes.

## Build Phases

### Requirements

Every phase follows the requirements in `docs/adr/000-template.md`: tests for every endpoint and repository method, the full suite passing, the web build clean, docs and this table updated, and read-ahead into later phases. Each phase ends at a gate that can be checked on prod, and no phase needs anything from a later one.

### Phase 0 — Groundwork and safety

Make the repo agree with this ADR and stop losing human data before anything new is built.

**Deliverables:**
- This ADR and the doc updates listed above
- Fix the five human-data overwrites (Code References)
- Safe scanning from a network mount: port the macOS mass-deletion guard (skip deletions above 5% of assets and 50 files) to `src/processing/scan.py`; normalize `rel_path` to NFC in Python
- Land open work: the stale `/v1/browse` and `/v1/search` tests and the broken CLI `search` command; the `maintenance cleanup` 500

**Done when:**
- [ ] The test suite passes with no known failures
- [ ] Tests show that re-running faces or transcripts keeps confirmed assignments, un-assigns, dismissals, trash and manual edits
- [ ] A Python scan of an unmounted or empty root deletes nothing

### Phase 1 — Projects and send to editor (v1)

A project becomes a bin in Resolve, Premiere or Final Cut, with media online.

**Deliverables:**
- Rename "collections" to projects everywhere: tables, API routes, CLI, web, macOS and iOS UI, docs
- Project lifecycle: active, archived, deleted. Archived projects leave the sidebar and pickers but keep their clips and can still be exported
- Probe video and audio with one `ffprobe -show_streams -show_format` pass at ingest; store duration, frame rate (including drop-frame), start timecode, codec, rotation-aware dimensions, audio channels and sample rate in typed facets; backfill existing assets
- Evaluate smart projects with real pagination: fix the 1,000-asset cap, the `taken_at` cursor (it encodes `added_at`), and rating filters that differ per viewer
- Export providers for FCP7 XML and FCPXML, registered by id
- An export endpoint writing `file://{prefix}/{rel_path}`; a per-user default format that starts empty
- A split Export button on the project page (first use opens the format chooser with "Make default") and a CLI export command

**Done when:** one project mixing two cameras and frame rates imports into Resolve, Premiere and Final Cut with every clip online at the right duration; a smart project over 1,000 clips exports whole; an archived project can still be exported.

**Where it stands:** built, and the full suite passes with every marker. Tests show a project over 1,000 clips exporting whole and an archived project exporting. Smart projects are gone since (Robert, Oct 9: projects are explicit): a search is kept as a saved search, or saved as a project of the clips it finds then. Both export files are read back by OpenTimelineIO's FCP7 and FCPXML adapters with every clip finding its media, but the real imports into Resolve, Premiere and Final Cut still need a check on a Mac. The macOS and iOS apps aren't renamed (they can't be built here); since Oct 9 the API is what it should be, without `/v1/collections` or `collection_id` for them. Browsing the result on a phone led to fixes for phone layouts and to project trash (principles 9 and 10): delete, trash, restore or delete forever, with the API requiring the user's say before surprising deletes and restores.

### Phase 2 — One server processes everything

The server reads storage, schedules all rendering and enrichment, and is where Lumiverb lives.

**Deliverables:**
- Install the production stack on `media` (`scripts/deploy-api.sh`, `scripts/deploy-web.sh`), reachable over the LAN and Tailscale
- Mount storage read-only; map each library's root to that mount in the server's own config, not the database
- Render full-length analysis proxies at the Rendered milestone; transcription, scenes and vision read these instead of originals
- Run scan and enrich as a service on the server (since phase 4, the scheduler); a full scan of each library every 15 minutes finds the changes on storage, and changes reported to it are scanned at once
- Retire the macOS app's built-in AI steps and its scan (done Oct 14: the app browses, and scans and processes nothing)
- Ingest the whole library fresh

**Done when:** footage copied to storage becomes searchable and transcribed without starting anything on an edit station, and enrichment continues from proxies while storage sleeps.

**Where it stands:** the code is built and checked on the dev stack. A clip copied into a mapped library and reported (`POST /v1/changes`) was transcribed and searchable 12 seconds later. With the storage unreachable, the worker scanned nothing, kept the report, and still transcribed and found scenes in a clip from its analysis proxy. When the storage came back, it scanned the reported folder. Production, dev and tests run Postgres 18, which Ubuntu 26.04 ships with pgvector. `docs/linux-server.md` has the install, which needs sudo. The macOS app's built-in AI is gone (Oct 14): enrichment, re-enrich and the vision and Whisper settings, with the CoreML conversion scripts; and so is its scan (Oct 14): it reports no changes either, as the full scan every 15 minutes finds them. Prod is installed from this branch and ingesting its first library. Playback grew out of it: the web plays whole videos from their analysis proxies (a mix of every audio track first), public pages 10 seconds unless raised, and public pages show visitors only what the page itself does. Five independent review rounds; the last found nothing blocking.

### Phase 3 — Lineage and reconciliation

Every derived artifact says how it was made, and the system works out what is missing or stale.

**Deliverables:**
- A lineage record on every artifact kind (probe, proxy, thumbnail, preview, scenes, vision, OCR, CLIP, faces, transcripts, search documents): producer, producer version, output-affecting settings hash, source content hash
- A reconciler replacing `MISSING_CONDITIONS` and the `enrich` repair loop
- One producer per artifact; OCR stored apart from vision descriptions
- Human corrections are the one copy: the derived value they replace is dropped and never regenerated over them (Robert, Oct 9)
- Per-producer counts of current, missing and stale, with the upgrade flow above

**Done when:** changing one producer setting marks exactly the artifacts it affects as stale, approving rebuilds them at low priority, no human data changes, and named faces keep their names through a face-model switch.

**Where it stands:** lineage is built. The registry (`src/shared/producers.py`) names one producer per artifact kind with its version and the settings that affect its output; the account's settings live on the server, and the worker reads them and makes artifacts with them. Every write records its lineage (`artifact_lineage`); a write that doesn't say (the macOS app today) counts as an unknown producer's, so it's stale. The migration fills lineage in from what existing artifacts already say. Settings that are a machine's way of working (the analysis proxy's encoder, like an endpoint) stay out of the hash, and a worker keeps no setting that changes output: the vision endpoint and model are chosen in Settings → AI, which lists what the endpoint offers. The reconciler hands the worker what's missing (judged by whether the artifact exists) and what was made from a file whose content has since changed; stale from a settings change waits for approval. Failures back off on the server (5 minutes, doubling to a day); a vision endpoint that can't be used pauses vision work without charging any clip, and Settings shows why. One producer per artifact (OCR stored apart from descriptions) and corrections followed. The producers page (Settings → Processing, `lumiverb producers`) shows each producer's current, missing, stale and failing counts and its settings; an admin upgrades what's stale, everywhere or in one library or project, answering the API's questions about clips with edits (keep, replace into history, skip) and, for CLIP and faces, confirming the count. An upgrade is the clips stale when it's approved, made after anything missing; a settings change before it finishes drops the rest. Not yet: making scenes, proxies and previews again in place, and keeping the old CLIP or face model searchable while an upgrade runs (CLIP and face models can't be changed from settings yet).

### Phase 4 — Producers and endpoints

Today's workers become producers that declare what they need.

**Deliverables:**
- The producer contract: milestone, applicability condition, output-affecting settings, scarce resources, and for AI producers a model and endpoint (optionally per media type)
- Settings declared on the producer class generate the settings page and its validation; output-affecting settings feed the lineage hash
- Named endpoints and local GPU and encoder slots, each with a concurrency limit; missing beats stale, and anything the user is waiting on beats background work
- CLIP, faces and Whisper move behind endpoints
- Producers live in versioned folders

**Done when:** a new producer, such as audio waveform thumbnails, ships as one folder with no pipeline edits, its settings page renders from the class, and a producer whose prerequisites can never exist shows as disabled with the reason.

**Orchestration (decided Oct 9):** the server runs all processing. A scheduler service on the server (`src/server/scheduler/`, `lumiverb-scheduler.service`), beside the API and sharing its database, keeps one ranked queue of every job in every library and account: tiers first (1 see it: scans, previews, probes; 2 prepare: analysis copies; 3 find it: the AI and the rest that makes clips findable; 4 redo stale work), then oldest first. Each resource is a pool with so many slots (probes, renders, CLIP, the face process, scenes, and each account's AI machines); a free slot takes the best job that can use it, so a lower tier fills what a higher one leaves idle. It replaces the worker: distribution comes from storage and AI machines, not from workers on other machines. Producers become plug-ins it runs, with a public interface so outside producers can be added.

**Where it stands:** the scheduler is built (piece 1): the queue straight from each account's database (the reconciler's due clips), the dispatcher, scans from reported changes and a full scan of each library (moved from the worker; daily until Oct 13, then every 15 minutes, `LUMIVERB_FULL_SCAN_EVERY_MIN`), and a runner per kind that reuses the worker's per-clip code and saves through the API's routes, with a key the scheduler makes itself. The update script replaces `lumiverb-worker` with it. Redo on change is built (piece 2): stale work is the scheduler's tier 4, a new model in Settings → AI asks once with the count and is the approval, admins can stop and resume a producer's redo, and the upgrade step (approvals, narrowing, the edits question, correction history) is gone. Failures you can see is built (piece 3): a clip is given up after 10 tries, and Processing and the CLI list failing clips with their errors and can try them again. Sharing the server's GPU and the queue on screen are built (piece 4): an AI machine marked as sharing the GPU takes fewer requests while video is decoded there, and Processing shows what's running and what's next. Pausing is built (Robert, Oct 9): each processing action has a pause switch (Scans, Upkeep, each producer), Pause all and Resume all flip every one, and the account's state is derived from them (green running, yellow partly paused, red paused). Only an explicit switch lifts a pause. Next: the producer plug-ins.

## Alternatives Considered

**Keep processing on the machine that holds the files (ADR-014's model).** It needs that machine awake, gives faces, CLIP and transcripts two producers with different runtimes or models, and ties embeddings to platform-specific models. Rejected in favor of a server that schedules everything and endpoints that can still run on a Mac.

**Keep explicit runs (`lumiverb enrich`, enqueue, retry-failed).** Missing-only checks have no notion of stale output after a model change, and failures, retries and empty outputs each need their own handling. Rejected in favor of reconciliation.

## What This Does NOT Include

Deferred until whole clips prove too coarse: in/out points and subclips, markers carrying scene or transcript moments, ordered projects and stringouts, nested bins, and round-trip from the editor.

Later, in any order: an "in use in N projects" counter, long-lived collections, merging related files (RAW+JPG, INSV pairs, sidecars), custom metadata fields, new media handlers (audio waveforms, 360° video), preview polish, MCP access, third-party producers.

Non-goals: correcting camera clocks or capture metadata; writing to, moving or renaming originals; editing inside Lumiverb.

## Open Questions

Proposed answers; each needs a decision before its phase.

| Question | Proposed answer | Phase |
|---|---|---|
| When does the old DAM (ResourceSpace) switch off? | After phase 2, once find, projects and send work on prod against the whole library | 2 |
| Storage unreachable? | Keep enriching from analysis proxies; only discovery, probing and rendering wait | 2 |
| Re-sending a project? | A new bin each time, since the export is a file | 1 |
| Can a project span libraries? | Yes; the code already allows it | 1 |
| How do corrections survive output that changes shape? | Anchored in media terms and re-applied by overlap (see Upgrades and corrections) | 3 |
| Can an upgrade be narrowed to one library or project? | Yes | 3 |
| Third-party producers? | Not for now; first-party only | 4 |
