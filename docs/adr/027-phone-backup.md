# ADR-027: Backing up a phone

## Status

Accepted (2026-12-31), being built. Robert: what's missing is getting what a phone records on a trip into Lumiverb, by itself, at full quality ("not stripped down").

## Progress

| Part | Description | Status |
|------|-------------|--------|
| 1 | The server takes a phone's originals, checks them and files them in a library | Built |
| 2 | The iPhone app sends while it's open, and shows how each file is doing | Built |
| 3 | iOS sends while the app is closed | Being built |

## Overview

A server admin chooses one library for phones. The iPhone app then sends every photo and video on the phone to it, byte for byte, and the scanner takes them in as it does any file. The phone's own copies are never touched, and nothing deleted on the phone is deleted here.

This is the one place Lumiverb writes into a library's folder, so it's an exception to ADR-016 principle 1 (originals are read-only). It's held to this: it only adds files, in one library a server admin chose, under names nothing there has; it never opens an existing original for writing, renames one or deletes one.

## Decisions

| # | Question | Decision |
|---|----------|----------|
| 1 | What is sent? | The originals: HEIC, DNG, ProRes, a Live Photo's still and moving part, each file as the phone has it. Never a converted copy |
| 2 | Where do they go? | One library, chosen by a server admin in Settings › Phone backup, that this server reads and that isn't public. A library phones back up into can't be made public |
| 3 | Under what names? | `2026/2026-12/IMG_1234.HEIC`: the month it was taken, in the phone's own time zone, and its name on the phone. A photo's files share a name; a taken name gives the whole photo another (`IMG_1234-2`) |
| 4 | When is a photo safe? | When every one of its files has been read back from the disk, has its name, and has the hash the phone worked out for itself. The app says "backed up" for nothing less |
| 5 | What does deleting do? | On the phone: nothing here. A file that never all arrived goes 30 days after its last byte (a setting) |
| 6 | What can a phone do? | Send files and ask how they're doing. Its key reads, lists and deletes nothing, and every other route turns it away |
| 7 | Who sets a phone up? | A server admin who is an admin of the account, signed in on the phone, with their password again |
| 8 | Over what? | HTTPS only: the key and the photos never cross a network in the clear |
| 9 | What if the drive is away or full? | Nothing is taken (503 `library_away`, 507 `drive_full`), nothing is lost, and the phone tries again. Lumiverb never makes the library's folder: an empty mount point isn't the drive. 10 GB is left free (`LUMIVERB_PHONE_RESERVE_GB`) |

## Design

`src/server/phone_backup/` (its `__init__.py` maps the modules) and `routers/phone_backup.py`.

### A file's way in

1. **Arriving.** Its bytes go to `.lumiverb-incoming/<file id>.part` in the library's own folder, so that giving it its name is a rename and not a copy. The scanner leaves hidden folders alone. What's written down as received is on the disk (flushed first), and a phone goes on from there after a dropped connection, a restart, or a day.
2. **Checked.** The whole file is read back from the disk and compared with the hash worked out as it came in, and with the phone's. A file that differs starts over. One the library's phone files already have (size and hash, read again now) isn't kept twice, which is what makes a new phone, or the app installed again, send nothing again.
3. **Named.** The name is written in the database, claimed on the disk with a file that holds only this file's id, and the part renamed over it. This works on a network share, which has neither hard links nor a rename that refuses to replace. A restart in between is settled from what's on the disk.
4. **Scanned.** A scan of the library is asked for when nothing has arrived for a minute, or after ten minutes of steady arriving.

**The hash** is SHA-256 over the SHA-256 of each 16 MB: a file can be hashed as it arrives, in pieces, and gone on with after a restart from what's kept in its row.

**Two senders.** A piece whose connection dropped can still be coming in when the app goes on with the file. The last to begin takes over, and the other's next write is refused (409 `sent_elsewhere`): both send the same bytes to the same places.

### With the app closed

iOS sends by itself (its background upload, iOS 26.1 and later; the app uses it from iOS 27). A part of the app that iOS wakes, never for long, chooses what's next and hands iOS the files; iOS sends them when it likes.

- **Begun first, as always.** The phone reads a file's hash straight from its photos, begins it (`POST files`), and hands iOS the file's own address. So a file is checked against the one on the phone whoever sends it, and there is one way to say what a file is. A big file goes on from what had arrived, whoever sent that; one under 16 MB starts over.
- **A port of its own.** iOS makes the request, so the server speaks its language: the file whole in a `PUT`, answered `104` with the same address for a big one, where iOS asks how much has arrived (`HEAD`) and sends the rest (`PATCH`): draft-ietf-httpbis-resumable-upload, interop version 6. iOS goes on from an address only over HTTP/1.1, and Lumiverb's HTTPS port speaks HTTP/2, so a Mac's nginx has a port for it (6466, `WEB_PHONES_PORT`; `lifecycle/network.py`), open only while phones back up and other devices are served HTTPS. It carries `/v1/phone-backup/files/…` and nothing else, and answers iOS's first question, whether a file can be gone on with, itself: iOS leaves the phone's key out of it.
- **The ordinary address, where there's no such port.** A Linux server's nginx isn't Lumiverb's own, and may sit behind another (Tailscale Serve, cloudflared, Caddy). iOS sends there too, each file whole in one request of up to 100 MB, which is what nginx lets through (`LUMIVERB_PHONE_WHOLE_MB`; `background_limit`). After a cut the file starts over, and after three in a row it's tried less and less often. A photo with a bigger file waits for the open app, whole. `OPTIONS` is answered 501 there: nothing can be gone on with.
- **HTTPS ended by a proxy counts when the proxy is on the same machine.** Then nothing crosses a network in the clear. nginx believes `X-Forwarded-Proto` from this machine's own addresses alone (`lumiverb_scheme`, `lifecycle/site_update.py`); from anywhere else it's the sender's word, and a phone is refused. Linux only: a Mac's nginx serves HTTPS itself.
- **Any server.** An app names one address for background uploads when it's built (`BackgroundUploadURLBase`), but each upload says its own. Lumiverb names `https://lumiverb.io`, to which nothing is sent.
- **One sender at a time.** The open app calls iOS's uploads off once it can send itself, and hands over again when it's left. It says every half minute that it's open. Swiped away, it has no time to hand over: a minute or so later that no longer counts, and iOS's part can go on.
- **What fails waits, and holds up nothing else.** A file the server says no to waits 15 minutes, an hour, four, then a day; one nobody answered for, or that came while the drive was away, five minutes. iOS calls by itself only when there's a new photo, so it's asked to call again while anything is due within the hour. Before it's given files, the phones' port is asked whether it can be reached.
- **Only in the open app:** a photo whose original is only in iCloud, and one with a file over 100 MB where there's no port for iOS.

## Edge cases

| Scenario | Behavior |
|----------|----------|
| The photo is edited on the phone | The original was sent; edits stay on the phone |
| A photo is only in iCloud | The phone fetches the original to send it |
| The file changes on the phone while it's sent, or arrives damaged | It starts over, and what was kept stays; after five times it's refused for a day, and the app says it failed |
| The drive goes while a file is checked | It's checked again when the drive is back |
| The library is deleted, or another is chosen | What arrived stays where it is; the rest goes to the new one |
| The person who set the phone up changes their password and ends their keys | The phone's key ends too; it's set up again |

## What this does not include

- The port for iOS on a Linux server, whose nginx isn't Lumiverb's own: until then, with the app closed, a file there is 100 MB at most and starts over after a cut.
- Android.
- Deleting from the phone what's safe here.
- Sending into more than one library.
- Backing up edits made on the phone.
