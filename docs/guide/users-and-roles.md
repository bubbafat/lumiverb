# Users and roles

Everyone signs in with their own email and password, and has a role that says what they can do. This page covers inviting people, roles on the whole account and on one library, server admins, passwords and API keys.

## Roles

| Role | Can |
|---|---|
| Viewer | Browse, search and play what they can see, open projects shared with the account, and keep their own ratings, favorites and saved searches |
| Editor | All of that, and change clips: descriptions, tags, locations, people's names, archive and trash. Make projects. Change a library's path filters, ask for a scan, move a library to the trash and restore it. Make API keys |
| Admin | All of that, and invite people and set their roles, add libraries, run every library, set the path filters every library starts with, delete for good, make a library public, and change Settings › AI, Processing, Files, Playback, Devices and Plug-ins |

An admin here is the account's admin. A **server admin** looks after the install itself: see [Server admins](#server-admins).

## Inviting someone

Only an admin invites people.

1. Open **Admin**, then **Manage users**.
2. Under **Invite someone**, type their **Email** and choose a **Role**.
3. To have them see only the libraries you give them, tick **Only the libraries they're given a role on**.
4. Click **Make invite link**.
5. Click **Copy** and send them the link yourself, by message or email.

The link works once, for 7 days. Opening it, they choose their own password (at least 12 characters) and are signed in. If the first link doesn't open on their device, send the second one shown: the same link at the computer's network address instead of its name.

On a Mac, the link opens only on that Mac until Settings › Network lets other devices use Lumiverb. See [Network, phones and HTTPS](network.md).

Lost the link, or it ran out? In the users list, click **New link** beside them. The old one stops working. Once they've signed in, there's no link to make: they use Forgot password. A server admin's link is made only by another server admin (see [Server admins](#server-admins)).

People are added in the web app only: a key for the command line can't add one, or make a link.

## Changing or removing someone

In **Admin › Manage users**:

- **Role**: choose another. You can't change your own, and the last admin can't be made anything else. API keys they made with a higher role than their new one stop working.
- **Libraries**: **Every library**, or **Only those given** (see [Seeing only what they're given](#seeing-only-what-theyre-given)).
- **Remove**: they can no longer sign in. Their ratings, saved searches, private projects and API keys go with them; no photo does. Their shared and public projects become yours, and show what they did. Lumiverb asks first, and says how many of each. [Links they named](ratings-projects-sharing.md#named-links) keep working until an admin ends them. You can't remove yourself or the last admin.

Someone marked **Server admin** in the list is changed or removed only by another server admin: anyone else sees "Only a server admin changes a server admin." in place of the controls.

## Taking something down

An admin sees every photo, and can take down what anyone has shared:

- **One photo, everywhere**: archive it or move it to the trash. It leaves every project and public page at once.
- **One photo, on one project**: open the project, select it and click **Remove from project**.
- **A whole project**: open it and click **Make private**. If it was public, its page closes at once.

On someone else's project, only its owner can undo the last two: put the photo back, or share the project again. Making it public again takes an admin. To keep a photo out for good, archive it or move it to the trash.

The rest of a project is its owner's: its name, its order and what's added. A private project is theirs alone, and an admin can't open it. It hides no photo from an admin, who sees them all in their libraries.

## When Lumiverb asks for your password

Signed in as you, someone at your screen could do lasting harm in a few seconds: add themselves, make a key, open a library to the world. So whatever gives a person, a key or a machine more than it had asks for your password again first:

- adding a person, a new invite link, a higher role, or every library
- making a library or a project public, or opening a private library to the account
- an API key, a device's key, or letting unused keys live longer
- adding an AI machine, or sending one to a new address or certificate: it's sent your pictures
- for a server admin: an account, more folders for one, and another server admin

What takes access away never asks: a lower role, removing someone, making something private, ending a key.

Tick **Don't ask again until I sign out** and this browser, or the app, goes on without asking. It lasts until you sign out, for 7 days at most, or until your password or role changes. It's for your own computer or phone: until then, whoever uses it can do all of the above as you. Changing your password always asks.

After several wrong passwords, Lumiverb takes no more for up to 15 minutes. An API key has no password, so the command line does none of these (see [The command line](command-line.md)).

## Roles on one library

A person's account role holds on every library unless that library says otherwise. Its admin sets that in **Library settings › People**. An account admin is every library's admin.

Each person has a **Role here**:

- **Default**: what they'd have without a choice (shown in brackets).
- **Admin**: runs this library: its settings, pausing its scans, location guesses, who sees it. Its folder and who reads it are an account admin's to choose, as adding a library is; the library's admin sees them.
- **Editor** or **Viewer**: as in the account, on this library only.
- **No access**: they don't see it.

So an editor on one library can be a viewer everywhere else, or a viewer can be given one library to edit. They then name the people in that library too: see [Who can do what](people.md#who-can-do-what). The **Why** column says where each person's role comes from. A server admin's role on a library is set only by a server admin.

**Private** makes the library visible only to account admins and the people given a role on it. A public link is separate: anyone with it sees the library either way.

### Private, with photos on public projects

Making a library private takes nothing off public projects. Someone may have put a few of its photos there on purpose. Under **Private**, Lumiverb names the public projects where visitors see photos from the library. To take them off, open the project (see [Taking something down](#taking-something-down)).

A public project shows what its owner can see. If its owner can't see the library any more, its photos leave the public page by themselves.

From the command line, with the library's name, someone's role can be lowered and a library made private. A higher role, or opening it again, is given in the web app:

```bash
lumiverb library role --name "Family" --email them@example.com --role viewer
```

```bash
lumiverb library private --name "Family" --on
```

## Seeing only what they're given

Someone set to **Only those given** sees no library until a library's admin gives them a role on it. It suits a client or a relative who should see one library and nothing else. Admins always see every library.

```bash
lumiverb user libraries --email them@example.com --only-given
```

## Server admins

What belongs to the whole install rather than one account is a server admin's: the accounts on it, where previews are kept (Settings › Storage), the network (Settings › Network), backups (Settings › Backups), the log (Admin › Logs) and accepting [the face model's license](people.md#the-face-models-license) (Settings › AI). The admin made when Lumiverb was set up is one.

A server admin adds others in **Admin › Accounts**, under **Server admins**: type the email of someone who signs in here and click **Make server admin**. **Remove** takes it away; the last one can't be removed there, nor deleted, nor their account. One in a deleted account doesn't count: they can't sign in.

Whoever has a server admin's password has the whole install, so a server admin is out of an account admin's reach: only another server admin makes them a new invite link, changes their role or libraries, or removes them. So naming someone a server admin stops any invite or reset link they hadn't used yet, and the page says so: if they haven't joined, a server admin makes them a new link.

On the computer Lumiverb is installed on, the command line lists them, and adds or removes one even when there's none left. On a Mac:

```bash
lumiverb-server server-admins add you@example.com --env "$(brew --prefix)/etc/lumiverb/env"
```

On Linux:

```bash
sudo /opt/lumiverb/.venv/bin/lumiverb-server server-admins add you@example.com --env /etc/lumiverb/env
```

**Admin › Accounts** also makes a new account, with its own libraries, people and settings. Its first admin gets an invite link.

### Each account's folders

With one account, nothing here needs doing: its admins choose any folder the server reads for a library, as always.

With more than one, each account's admins could otherwise point a library at another account's folder. So a server admin gives each account its folders: in **Admin › Accounts**, click **Change folders** beside it, choose **Only these folders**, type one full path per line (such as `/srv/media/ana`), and click **Save folders**. **Every folder the server reads** takes them away again. While more than one account has none of its own, the page says so.

Then a library this server reads for that account must be in one of its folders: added, moved, or handed to the server in Library settings › Who reads it. Anywhere else, its admin sees "This account's folders are …: choose one inside them, or ask a server admin." A library one of the account's own computers reads (Settings › Devices) can be anywhere on that computer. Left with no folders at all, only its own computers read its libraries.

A library's folder can be a link to another folder. The server follows it, and reads the library only if it leads inside the account's folders; otherwise it never reads it, and its log says why.

Saving folders is refused when:

- one is inside, the same as, or holds another account's folder (a deleted account's don't count);
- one of the account's libraries the server reads, in the trash too, would be left outside them: move it first, or include its folder;
- on Linux, one isn't under the root map (`LUMIVERB_ROOT_MAP`), so the server doesn't read it.

## Passwords

A password has at least 12 characters.

**Forgot password?** on the sign-in page works three ways:

- On a Mac, on that Mac itself: type your email and click **Continue**, and you go straight to choosing a new password. No email is needed.
- Where the install's env file has its `SMTP_*` lines filled in, it emails a reset link.
- Otherwise it says password reset isn't set up here.

Whoever looks after the install can always set a new password on the machine. It asks for the new password twice. On a Mac:

```bash
lumiverb-server reset-password --env "$(brew --prefix)/etc/lumiverb/env" --email them@example.com
```

On Linux:

```bash
sudo /opt/lumiverb/.venv/bin/lumiverb-server reset-password --env /etc/lumiverb/env --email them@example.com
```

A new password signs that person out everywhere, stops the API keys they made, and voids any reset or invite link they hadn't used.

Wrong passwords are held back, not right ones: after a few failed sign-ins from one place, that place waits 15 minutes before trying that email again, while you still sign in from your own. Many failures for one email from many places hold it back for everyone for a while. Asking for reset links, changing your password and typing it to make a key are held back the same way.

To change your own password, signed in: **Settings › Account › Change password**, with the one you have now
and the new one twice. Every other browser and device signs in again; this one stays signed in. If you made API
keys, it names them first: a new password ends them, so whatever uses them (a script, the command line, a device
you registered) needs a new one. **Change it and end them** goes ahead.

## API keys

The command line and scripts sign in with an API key instead of a password. Editors and admins make them in **Settings › API Keys**:

1. Under **Create key**, give it a **Label** (where it's used) and a **Role**, at most your own.
2. Type **Your password**. A key keeps working after you sign out, so Lumiverb checks it's you.
3. Click **Create key** and copy the key it shows. It isn't shown again.

Then give it to the command line (it asks you to paste the key):

```bash
lumiverb config set --api-url http://your-server:6464 --api-key -
```

A key is only for the command line and scripts: it can't sign in to the web app or make another key.

The list shows when each key was last used. **Revoke** stops one. A key also stops when the person who made it gets a new password, is given a lower role, or is removed.

The label `scheduler` belongs to the key Lumiverb makes for itself to process with, so no other key can have it.

An admin can end keys nobody uses: under **Unused keys**, tick **End keys not used for** a number of days, then **Save**. If some keys would end at once, it names them and asks first. Keys Lumiverb makes for itself, devices' keys and the last admin key are never ended this way.

More in [The command line](command-line.md).
