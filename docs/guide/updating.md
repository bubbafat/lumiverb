# Updating

An update is one command. Lumiverb backs up its databases before any update that changes them, and never remakes
what it already made without an admin's say.

## On a Mac

```bash
brew upgrade lumiverb
```

Lumiverb restarts itself into the new version: there's no need to restart the service. It's away for a few
seconds while it does. When the new version changes the database, it backs it up first.

## On a Linux server

```bash
sudo bash /opt/lumiverb/scripts/update.sh
```

It brings the newest release from GitHub, then installs what's new, backs up the databases when the update
changes them, updates them, and restarts the services. One update runs at a time.

Now and then an update also brings a newer release of Python, with its fixes. It downloads it, and the few GB
of packages that go with it, while Lumiverb keeps running, then stops Lumiverb for about a minute to swap them in.

Everything it does is shown and also written to `/var/log/lumiverb/update-latest.log`, which ends with
`Result: OK` or `Result: FAILED`. It keeps the settings in `/etc/lumiverb/env` and any changes you made to nginx's
site.

The software Lumiverb runs on (nginx, PostgreSQL, ffmpeg, libvips) comes from the machine's package manager, and its
fixes arrive that way, not with Lumiverb's updates. On Linux, an update ends with a warning when this machine is set
up to miss Ubuntu's fixes for ffmpeg and libvips (Ubuntu Pro's ESM Apps off), or is waiting to restart for fixes it
has: the server guide's "The software under Lumiverb" says what to do, and how to check the rest. On a Mac,
`brew upgrade` brings them, then `brew services restart lumiverb`.

## The app or the server needs an update

The iPhone and Mac apps update on their own; a server is updated by whoever runs it. They don't have to match: an app
works with older servers, and with newer ones for at least a year after the App Store replaces that app. When one of
them is too old, the app says which:

- **Update Lumiverb to use this server.** The server no longer works with an app this old. Update the app, or use the
  server's web page in a browser until then.
- **This server needs an update.** The app needs a newer server. If you run the server, update it as above. If someone
  else does, ask them.
- **This server needs an update to do that.** Everything else keeps working: only what you just tried needs a newer
  server.

Neither signs you out. An updated app opens where you were; after a server's update, choose **Try again** on the
iPhone, or open Lumiverb's menu again on a Mac. Your other servers stay on the sign-in screen's list.

## What an update never does on its own

Sometimes a new version makes something better: a newer face model, a better way to write descriptions. What was
already made the old way isn't made again on its own, since that can take days, or cost money on an AI provider
that charges for each picture. Settings › Processing says so for each kind of work:

```text
A new version of Descriptions and tags is ready: 12,480 made before it are made again once an admin resumes it.
```

New photos and videos get the new version at once. An admin resumes the rest when it suits them, or leaves the
old ones as they are. More in [Processing](processing.md).

## If an update goes wrong

- The log says what failed: Admin › Logs, or on a Mac `$(brew --prefix)/var/log/lumiverb.log`, or on Linux
  `/var/log/lumiverb/update-latest.log`. See [Troubleshooting](troubleshooting.md).
- The backup made before the update is kept, among the last three made before an upgrade, and can be restored:
  [Backups and restore](backups.md).
- On Linux, you can install an earlier version on a new machine ([Which version it
  installs](install-linux.md#which-version-it-installs)) and restore a backup there. The backup has to be made by that
  version or an earlier one: an older Lumiverb can't read a newer one's. What was saved after it isn't in it.
- On a Linux server, an earlier version can be put back where it is: [Going back a version](../linux-server.md#going-back-a-version)
  says how, and what it keeps.
