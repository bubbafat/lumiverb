# Troubleshooting

When something isn't right, start with the Admin page and the log: between them they usually say what's wrong. This page also covers the problems people meet most.

## The Admin page

Admins have **Admin** in the sidebar, with a dot when something needs a look. Under **System health**, each row is green, yellow or red, with one line saying why and a link to where it's fixed. It refreshes every 10 seconds.

| Row | When it isn't green |
|---|---|
| Website | The database isn't answering |
| Processing | Paused, clips failed in the last day, or the scheduler (Lumiverb's processing) has stopped reporting |
| AI machines | A machine is offline, or no machine can do a job that has work |
| Search | Many clips aren't searchable yet; they're added within minutes |
| Storage | A library's folder can't be reached |
| Disk | Server admins: the data disk or the previews' drive is nearly full or not there |
| Backups | Server admins: no backup for 2 days, or the last one failed |
| Lumiverb's own plug-ins | Server admins: one couldn't be installed |
| Email | Server admins, once it's set up: the last one wasn't sent, or none can be |

Under **Libraries**, each library says whether its files can be reached: Reachable, Can't be reached, or Not checked lately.

## The log

Server admins see **Admin › Logs**: newest first, filtered by part (API, Processing, Plug-ins and more), with **Search**, **Problems only**, **Follow**, and **Download these lines** to send to someone helping you. On a server with more than one account, it shows only on the machine Lumiverb runs on.

When a page says something like "Load failed" on a phone, the request never reached Lumiverb, so the server saw nothing. The web app remembers each one and sends it once a request gets through. It shows in the log under API as "web: … couldn't reach the server for …", with who, when, the page and their browser. Search for **web:** to find them.

On a Mac the log is one file, kept to the latest 50 MB:

```bash
tail -f "$(brew --prefix)/var/log/lumiverb.log"
```

On Linux it's in the system journal:

```bash
journalctl -u lumiverb-api -u lumiverb-scheduler -f
```

Admin › Logs can show the journal once Lumiverb's service user may read it. Lumiverb doesn't do this for you, because it lets Lumiverb read the whole system journal (every service, and the commands people ran with sudo), not only its own lines:

```bash
sudo usermod -aG systemd-journal lumiverb
```

```bash
sudo systemctl restart lumiverb-api
```

## Restart Lumiverb

On a Mac:

```bash
brew services restart lumiverb
```

On Linux:

```bash
sudo systemctl restart lumiverb-api lumiverb-scheduler lumiverb-plugins
```

## After a power cut

Lumiverb comes back by itself when the computer does. Its database checks itself first, and nothing loads until that's done.

On a Mac, each save waits until the drive has written it, so what Lumiverb had saved before the cut is still there. That costs a few thousandths of a second a save on the Mac's own drive, and more on a slow one. PostgreSQL's own way on a Mac is faster, and a power cut can then lose the last saves or damage the database. To go back to it, add a line to the env file and restart Lumiverb:

```
LUMIVERB_PG_WAL_SYNC_METHOD=open_datasync
```

The same line is the way out if Lumiverb's data is on a drive that can't do it (some network shares): the database then doesn't stay up, and the log says `could not fsync`.

On a Mac, if every page still fails after a few minutes and the log says `lock file "postmaster.pid" already exists`, a PostgreSQL that Lumiverb started earlier is still running on its data, which can happen when Lumiverb itself was killed. Restart the Mac.

## Nothing is being processed

Settings › Processing says "The scheduler isn't running", or the Processing row is red.

- If it says **Paused**, an admin paused everything: turn **All processing** back on ([Processing](processing.md#pausing)).
- Otherwise restart Lumiverb, and look at the log's Processing lines for why it stopped.
- On Linux, processing runs only on a server installed with `--worker`, as `lumiverb-scheduler`.

## Work waits

Each row in Settings › Processing says why its work waits, in a sentence, amber when someone has to act. [Why work waits](processing.md#why-work-waits) lists them.

## A forgotten password

- **At the Mac Lumiverb is installed on**: on the sign-in page, click **Forgot password?**, type your email and click **Continue**. It goes straight to setting a new password.
- **Anywhere else**: Forgot password emails a link if the server has [email](email.md) set up. If not, the page says so.
- **On the server itself, any install**: set a new one. It asks for the email, then the new password twice, and signs that person out everywhere. On a Mac:

```bash
lumiverb-server reset-password --env "$(brew --prefix)/etc/lumiverb/env"
```

On Linux:

```bash
sudo /opt/lumiverb/.venv/bin/lumiverb-server reset-password --env /etc/lumiverb/env
```

## A phone or another computer can't reach Lumiverb

A page that says "Load failed" or "Couldn't reach the server" got no answer at all.

- **Lumiverb on a Mac** is for that Mac only until a server admin, on that Mac, turns on **Let other devices on my network use Lumiverb** in Settings › Network. Then open one of the addresses listed under "On another device, open:".
- If the Mac asks whether nginx may accept incoming network connections, choose **Allow**.
- The phone must be on the same network, and the Mac awake.
- After a change of ports or HTTPS in Settings › Network, use the new address.
- If one browser on the phone fails and another works, use the one that works.
- **Can't reach a Lumiverb server at this address**, in the app, means something else answered there: another program,
  a router's page, a hotel's Wi-Fi sign-in. Check the address and its port.

More in [Network, phones and HTTPS](network.md).

## A library's drive is unplugged

The Storage row says "Can't reach Photos", and rows in Settings › Processing say "… in Photos wait for its drive: it can't be reached since …". Lumiverb looks at each library's folder about every 30 seconds. An empty folder counts as not there, so nothing is marked missing while the drive is away. Browsing and search go on, and so does work made from the previews; only work that needs the original files waits. Plug the drive back in, or mount the share, and Lumiverb carries on by itself.

If the previews are on a drive of their own, the Disk row says "The previews folder isn't there" until it's back ([Storage](storage.md)).

If a scan finds most of a library gone while its drive is there, Lumiverb asks before archiving anything, and archives nothing. The log names the library and gives the command to run if the files really are gone.

## Files that can't be read

Under the library in Settings › Processing › Scans: "12 files in Photos can't be read: the lumiverb user isn't allowed to read them (…). Make them readable and the next scan takes them in." Give the user it names permission to read those files and their folders. On Linux that's the `lumiverb` user; on a Mac, the user Lumiverb runs as.

## Skipped files

Under the library in Settings › Processing › Scans: "2 files skipped due to repeated errors." Lumiverb tried to open each of these files three times and couldn't, so it stopped trying. The rest of the library goes on as usual.

**Your files are safe.** Lumiverb never moves, changes or deletes them. A skipped file is still where you put it; it just isn't in Lumiverb. If an earlier version of it was, that one stays as it was.

**What to do.** Click **View error log**. It counts the files by what went wrong and shows the first 10. **Download all** saves the whole list as a spreadsheet, and **Download** beside a cause saves just those files. Then open one of the files in another app:

- **It doesn't open there either:** the file is damaged. Copy it again from the camera, the card or a backup, to the same place. The next scan takes it in by itself.
- **It opens fine:** click **Retry** (the library's editors have it). Lumiverb tries once more everything that failed in that library. If it's skipped again, Lumiverb can't read that kind of file yet: each update of Lumiverb tries it once more by itself.
- **You don't need it:** leave it, or delete it. Once it's gone, so is the message.

What the error log counts:

| What went wrong | What it means |
|---|---|
| Part of the file is missing | A copy or a recording that stopped halfway. |
| Not a photo or video | Its content isn't one, whatever its name says, or it's too damaged to tell. |
| Crashes the program that reads it | Something in the file breaks the program that opens it. Lumiverb itself isn't harmed. |
| Takes too long to read | It took more than 15 minutes of computing. |
| Not enough memory | The photo is too big for this machine's memory. It may be fine: retry it when the machine is less busy. |
| Drive trouble | The drive or the network share didn't answer properly. Check the drive, not the file. |
| Disk full | There was no room for Lumiverb's work files. Make room, and it goes on by itself. |
| Folder can't be listed | Lumiverb couldn't look inside the folder. Check its permissions and the drive. |

Anything else is said in the words of the program that read the file.

"3 files had errors and will be retried" needs nothing from you: the first retry is 5 minutes later, and each wait after that is twice as long, up to a day. An unplugged drive, a full disk or a restart never counts toward the three tries. An empty file (0 bytes) is never added, and isn't listed as an error.

A library [another computer reads](devices.md) follows the same rule, but that computer's own log names the files, not Settings, and its count starts over when it restarts.

To change how often Lumiverb tries, set these in the env file and restart it: `LUMIVERB_FILE_TRIES` (3; 0 never skips a file), `LUMIVERB_FILE_RETRY_MIN` (5, the first wait in minutes) and `LUMIVERB_FILE_RETRY_MAX_MIN` (1440, the longest).

## Names Lumiverb can't use

Under the library in Settings › Processing › Scans: "2 files or folders skipped because of their names." Something in these names can't be shown or stored, so Lumiverb leaves them out. A skipped folder leaves out everything in it. Your files are safe: Lumiverb never renames them.

**What to do.** Click **View error log** to see which they are. What can't be shown is written out, such as `\n` for a line break. Rename them, and the next scan takes them in by itself.

| What went wrong | What it means |
|---|---|
| Line break or hidden character in the name | Often from a name that was pasted, or made by a program. |
| Name isn't UTF-8 text | An old disk or archive kept its accented letters another way. On Linux, the `convmv` tool can rename a whole folder at once. |
| Backslash in the name | Windows puts `\` between folders, so it can't be part of a name. |
| Name looks like a drive letter | It starts like `C:`, at the top of the library. |
| Path is too long | The folders and the name together are over 4,096 characters. |

A file or folder that one of the library's [path filters](libraries.md#path-filters) leaves out isn't listed.

## Incomplete files

"This file is incomplete: its end is missing. It may still open." Usually a copy stopped before it finished. Lumiverb still shows what's there: a photo may be gray from some point down, and a video may stop early. Some files miss so little that they open and play as usual.

**Where to see them.** Settings › Processing, under Scans, says how many there are, and **View** shows them. In All photos or a library, open Filters and tick **Incomplete files**; it's there only when there are some.

**What to do.** Copy the file again from the camera, the card or a backup, to the same place with the same name. The next scan takes it in and the message goes. If no better copy exists, leave the file as it is. Lumiverb never moves, changes or deletes it.

Lumiverb checks each photo and video as it takes it in. It looks at how long the file says it is, so it finds a missing end but not damage in the middle. Some kinds of file, such as BMP, don't say how long they are: nothing is said about those.

A file that can't be opened at all, as a clip often can't when the camera lost power while recording, is under [Skipped files](#skipped-files) instead.

## An AI machine isn't working

Settings › AI shows each machine as "Online" or "Offline:" with why. When no machine can do a job, a red box says so: "The work waits until it's fixed; no clip is marked as failed for it."

- **Edit**, then **Connect**, asks the machine for its models now, and says why when it can't.
- **Test** sends it a picture Lumiverb draws and a video's scenes, with the account's settings and the Descriptions & text model, and shows each answer, or what's wrong with it. It needs that model chosen first.
- Common causes: Ollama not listening on the network, the model not pulled there, or a model that thinks before it answers and leaves the answer empty. See [AI machines](ai-machines.md).
