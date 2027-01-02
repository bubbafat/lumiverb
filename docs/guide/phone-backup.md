# Phone backup

The Lumiverb app for iPhone can copy every photo and video you take into one of your libraries, at full quality. From there they're like any others: previewed, searched and backed up with the rest.

## Turn it on

A server admin chooses where phones save to:

1. Open **Settings › Phone backup**.
2. Under **Save to**, choose a library. A library of its own keeps phone photos apart from the rest. It can't be a public library, or one whose files another computer reads.

Then, on the iPhone, in the Lumiverb app:

1. Open **Settings › Backup**.
2. Give the iPhone a name, enter your Lumiverb password, and tap **Set Up Backup**.
3. When iOS asks about your photos, choose **Allow Full Access**.

If backup can't work with your server yet, the app says why instead of asking for your password.

For now, only someone who is both an account admin and a server admin can set up a phone.

### HTTPS

Phones back up only over HTTPS, so your photos never cross a network unencrypted. On a Mac, [turn HTTPS on](network.md#https) and [trust Lumiverb's certificate](network.md#trusting-lumiverbs-certificate) on the iPhone. You can go on signing in to the app at the plain address: it finds the HTTPS one itself. On Linux, a server with a domain has HTTPS already. One at home without a domain can get it [from Tailscale](install-linux.md#https-at-home-with-tailscale).

## What is backed up

Lumiverb copies the original files, never smaller versions: HEIC, ProRAW, ProRes and the rest, as the iPhone took them. For a photo you've edited, that's the original, with Apple's small file (`.AAE`) that lists the edits. The edited picture itself isn't copied.

In **Settings › Backup** on the iPhone, there's a switch for each kind:

- **Photos**
- **Live Photos**: see [below](#live-photos).
- **Videos**
- **Screenshots**, screen recordings included.

The number beside each is how many aren't backed up yet. A Live Photo is counted under **Photos** too.

Photos in the Hidden album aren't backed up. An original that's only in iCloud is downloaded first.

Files are saved by the month they were taken, such as `2026/2026-12/IMG_1234.HEIC`. If two different photos have the same name, the second gets a number.

### Live Photos

A Live Photo is a still picture with a short video. With **Live Photos** off, only the still picture is backed up. The moving part and its sound stay on your iPhone. With **Photos** off, Live Photos are off too.

## While it's working

Photos are sent while the Lumiverb app is open, and [after you close it](#with-the-app-closed) where that's possible. **Use Cellular Data** is off at first, so the app waits for Wi-Fi.

**Settings › Backup** lists what isn't backed up yet. The ring beside each one shows how it's doing, and tapping it does the next useful thing:

| Ring | Meaning | Tap to |
|---|---|---|
| Gray | Waiting | Send it next |
| Blue | Being sent | Pause it |
| Yellow | Paused | Go on from where it stopped |
| Red | Failed | Try again |
| Green | Backed up | |

Three photos are sent at once. To change that, open **Advanced** and set **Uploads at Once** from 1 to 10. More can be faster on a good connection. Videos always go one at a time, the one with the least left to send first.

**X** skips a photo or video. Skipped ones are listed below the rest, and a tap brings one back.

A file counts as backed up only when the whole of it is on the server and has been checked against the one on your iPhone. The page also says how many are only on the iPhone: don't delete those yet. Those you've skipped, and any of a kind that's off, aren't in that count.

### With the app closed

On iOS 27 or later, backup goes on after you close the app. There's nothing to turn on. iOS decides when to send: often within minutes of taking a photo, sometimes hours later. The quickest way to finish is still to keep the app open.

What iOS can send then depends on the server:

| Lumiverb on | Biggest file | If sending is cut off |
|---|---|---|
| A Mac | Any size | It goes on from where it stopped |
| Linux | 100 MB | The file starts again |

Bigger files wait until you open the app, which sends any size and always goes on from where it stopped. **Settings › Backup** says so when there's a limit.

- To a Mac, iPhones send to a port of their own, 6466. It's open only while phone backup and [HTTPS](network.md#https) are both on. If there's a firewall between the iPhone and the Mac, let that port through: **Settings › Backup** says when it can't be reached.
- Long videos go a few at a time, so that each arrives before the next ones start. To change how many, open **Advanced** and set **Videos When Closed** from 1 to 10. Short ones go in larger groups.
- An original that's only in iCloud waits until you open the app. So does a video too long for iOS to let Lumiverb read in one go.
- After you restart the iPhone, unlock it once. After you update Lumiverb on it, open the app once.

With an older iOS, photos are sent only while the app is open. **Settings › Backup** says which it is.

## Deleting

Deleting a photo from your iPhone doesn't delete it from Lumiverb, and deleting it in Lumiverb doesn't delete it from your iPhone.

If a photo is deleted from the iPhone before all of it arrived, the unfinished file on the server is deleted 30 days after its last piece came in. Change that with **Delete unfinished files after** in **Settings › Phone backup**.

## Stop backing up

- **For a while**: turn off **Back Up This iPhone**. Everything stays set up.
- **For good**: tap **Disconnect Backup**. Logging out of the app does the same.
- **From the server**, for a lost phone: in **Settings › Phone backup**, click **Remove** beside it. It can't send anything more.

None of these deletes a photo, on the iPhone or on the server.

## If nothing is sent

**Settings › Backup** on the iPhone says what's wrong. The usual reasons:

- **The app isn't open.** Open it, and keep it open until the count is complete. With it closed, iOS sends [when it likes](#with-the-app-closed).
- **It's waiting for Wi-Fi.** Connect, or turn on **Use Cellular Data**.
- **It can't see all your photos.** In the iPhone's Settings › Apps › Lumiverb › Photos, choose **Full Access**.
- **The server can't be reached.** Check that Lumiverb opens at all, and that the iPhone still trusts [its certificate](network.md#trusting-lumiverbs-certificate).
- **The library's drive isn't connected, or is nearly full.** Lumiverb leaves 10 GB free on it. Nothing is lost: sending goes on once there's room.
- **The iPhone has to be set up again.** Changing your password disconnects the phones you set up.
