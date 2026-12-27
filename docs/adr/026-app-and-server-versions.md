# ADR-026: Apps and servers at different versions

## Status

Accepted (2026-12-26), being built. Robert asked whether the design allows for a server that's updated while an app lags weeks or months behind, as "intentional API decisions" and not by chance, with a bias "towards industry best practices, proven patterns, and app solutions that already exist"; and that an app should find out when it first connects.

## Progress

| Part | Description | Status |
|------|-------------|--------|
| 1 | The server says its number, turns away an app too old, and refuses what it doesn't know | Built |
| 2 | The iPhone and Mac apps ask on connecting, say their number, show the messages, and put up with what they don't know | Built |
| 3 | A check that fails the build when a change breaks an app still promised | Built |

## Overview

Everyone runs their own server and updates it when they like; the apps will come from the App Store, which updates most of them by itself. So both cases are ordinary: a new app with a server nobody has touched for a year, and an old app with a server updated today.

The web app isn't in this: it always comes with its server.

## Decisions

| # | Question | Decision | Where it's from |
|---|----------|----------|-----------------|
| 1 | What does `/v1` promise? | It only gains things. Allowed: a new route, a parameter or request field that changes nothing when left out, a new field in an answer, a new value where an answer names one of several. Not: removing, renaming or retyping one, making one required or possibly null, another default or meaning, needing more rights. That holds for what a schema doesn't show too: cursors, signing in, media addresses and formats, error codes an app acts on, filter and sort names. A security hole is closed at once, whatever it breaks | Google's AIP-180, GitHub's list of breaking changes |
| 2 | How long does an app keep working? | At least 12 months after a newer one replaced it in the App Store, and longer when nothing forces a change | GitHub promises 24, to other companies' programs; 12 is a judgment |
| 3 | A new app and an old server? | It works, and leaves out what the server can't do. The app has an oldest server it accepts, raised only when it must be, never past a server less than 12 months old | Immich (its own major version's servers and the one before's), Home Assistant, Jellyfin |
| 4 | How does an app know what a server can do? | One whole number, `api`, one more with each thing an app could want; the app checks it before offering a thing. Not the release's version: that says when, not what | Mastodon's `api_versions`; Lumiverb's own reader protocol |
| 5 | How does a server know an app's? | The app says the number it was written for with every request. Below `oldest_api`: 426 `app_too_old`. A request that says none is never refused | Nextcloud's oldest desktop client; the reader's 426 |
| 6 | Something in a request the server doesn't know? | Refused, and named: 400 `not_understood`. Ignored, it would be an answer that looks right and isn't | Azure's and Zalando's guidelines; JSON:API for a sort |
| 7 | Something in an answer the app doesn't know? | Put up with: a field ignored, a value shown as it is or left out, one odd item never the whole page. Said, not hidden, where something is about to be deleted | Zalando's guidelines |
| 8 | What keeps it so? | A check that fails the build, comparing the API's description with the one kept for each app still promised (oasdiff) | oasdiff |
| 9 | Taking something away? | Said to be going (OpenAPI's `deprecated`, RFC 9745's header, which isn't built yet), kept its 12 months, `oldest_api` raised, then 410 `gone` with what replaced it, as retired routes answer already | GitHub, Mastodon |

Refusing (6) had to come before anyone else had an app: a server can be made less strict later, and stricter only by breaking decision 1.

## Design

### The server (part 1)

- `src/server/api/versions.py`: `API`, `OLDEST_API`, the header `Lumiverb-Api`, and `AppTooOld`, the middleware that answers 426 before sign-in. `/v1/server`, `/health`, signing out and playback links are answered whatever the number.
- `GET /v1/server` (`routers/server.py`): `{"api": 1, "oldest_api": 1}`, no sign-in, never kept by a browser or proxy. It doesn't say which release is running.
- `src/server/api/understood.py`: what's refused, and what isn't checked.

**Adding something an app could want:** raise `API` by one in the same change, and say what it added under "Versions" in `docs/cursor-api.md`.

### What people see (part 2)

The app asks before it sends a password, and again when it comes back to the front. A short message, then links. "Update Lumiverb to use this server." (App Store, once the app is there; Use the web page; Help). "This server needs an update." (Help, which says how to update, and to ask whoever runs it). No Lumiverb at the address is said as that, never as a version. Neither signs anyone out, and other servers stay reachable.

A server from before `/v1/server` refuses the question in Lumiverb's own words (401, or 404 on a demo): the app calls that number 0, and works with it. A list with something in it the app can't read shows the rest and logs the count; one it can't read at all fails, never "nothing here". What's about to be deleted or changed is always read whole.

### The check (part 3)

`scripts/api_check.py` compares `/v1` as the code has it with `docs/api/N.json`, the API as an app written for number N relies on it, and fails on a break. GitHub runs it on every pull request and on main (`.github/workflows/api-check.yml`), against main's copies as well as the pull request's, so a change can't pass by changing what an app relies on. (The script, the workflow and the list of breaks are the pull request's own: changing one shows in its files, for whoever reviews it.) The same script runs before a push, on a Mac or Linux, for who turns that on:

```bash
git config core.hooksPath .githooks
```

- **The API gained something:** `python scripts/api_check.py keep`, and `API` goes up by one if an app could want it; once the app of that number is out, for anything it gains. The check asks for it, so the next app's is never behind.
- **It has to break:** the owner decides first. Then `keep --because "why"` writes each break in `docs/api/breaks.md`, and GitHub still shows it on the pull request, as a warning. A line counts for the change that writes it, and against apps that were out by then.
- **An app goes to the App Store:** `keep --out DATE`, at the commit it's built from. From then on its file never changes, until `OLDEST_API` passes it, itself a break to write down.

The comparing is [oasdiff](https://github.com/oasdiff/oasdiff)'s, one named version, its sha256 in the script. Its own judgment, but for four things: a new value in an answer fits (decision 7); an optional field gone from an answer, or another default in a request (or a new one, or none now), doesn't; what's marked `deprecated` can't go any sooner; and our classes' names, which no app sees, don't count. Filters, what they take, and sorts aren't in an API's description, so the script compares them itself.

**What it can't see:** a field that means something else than it did, a route that needs more rights, how a cursor or signing in works, an error's code, and what's inside the few parts said only as "an object" (a plug-in's settings, how a thing was made). Those are still for whoever makes the change, and its review.

## Not planned

- Matching releases, as Immich does: the app and server would have to move together.
- Dated versions with a layer translating between them (Stripe, GitHub): for thousands of outside programs.
- `/v2`, unless decision 1 can't be kept.
- Going back to an older server after an update.
- A setting to raise `OLDEST_API` for one server: when someone wants one.
