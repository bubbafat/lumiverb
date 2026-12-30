# People and faces

Lumiverb finds the faces in your photos and videos and groups the ones nobody has named yet, so you can name a whole group at once. Each person you name gets a page with every photo and video they're in.

## How faces are found

Faces are found on your server after a clip is scanned (or on a [second machine](ai-worker.md), if you set one up), with a face model Lumiverb downloads once a server admin accepts [its license](#the-face-models-license). Your photos aren't sent anywhere. A video's faces are found in frames of its analysis copy, after its scenes (see [Videos](videos.md)).

How hard Lumiverb looks is a level, one for photos and one for videos. An admin sets them in **Settings › Processing**, in the **Faces** row (**Photos** and **Videos**), or in the setup wizard's **What to find** step.

| Level | Photos | Videos |
|---|---|---|
| Off | No new faces are found. The faces already found, and their names, stay. | The same |
| Low | Only clear faces near the camera | One frame from each scene (the default) |
| Normal | The default | Three frames from each scene |
| High | Small faces in crowds too, and more things that aren't faces | Each scene's frame and one every 3 seconds; slower |

A new level applies to clips found from then on. After raising one, the Faces row says how many clips were looked at with a lower one, and an admin can click **Redo** to look at them again. Faces someone named, or said aren't a certain person, are kept through a redo.

## Turning faces off for one library

Each library has its own **Find faces** switch, on unless someone turns it off. With it off, no faces are looked for in that library's photos and videos, whatever the levels above say. Use it for a library whose people you'll never name, such as stock footage.

A library's admin sets it under **Faces** on the library's settings page (**Manage libraries**, then the library's **Settings**). An admin adding a library can untick **Find faces** there, so none are ever found in it.

Turning it off removes every face already found in that library, named ones too. Lumiverb says how many first, and asks:

- **Remove faces** removes them and turns it off.
- **Keep it on** changes nothing.

People keep their names, and their faces from other libraries. Someone whose faces were all in that library keeps their name, with no photos.

Turning it back on looks at every photo and video in the library again. Faces that look very like someone who still has faces elsewhere are named by themselves; the rest wait to be named again.

## The face model's license

The model that finds faces is `buffalo_l`, made by InsightFace. It isn't part of Lumiverb and isn't covered by its license: InsightFace license it for non-commercial research only, and you're responsible for using it within [their license](https://github.com/deepinsight/insightface/tree/master/model_zoo).

So no faces are looked for until a server admin accepts that license, in the setup wizard's **What to find** step or in **Settings › AI**. Click **Accept** there once, for the whole server and any [AI worker](ai-worker.md) it uses. The model (about 330 MB) is downloaded then, and faces start within a minute or so. Settings › AI then says when it was accepted and, to admins, by whom.

Until then everything else works. New photos and videos wait for faces and catch up once it's accepted, and a search by picture goes by how the picture looks, not by who is in it. Faces found before stay, with their names. To have none looked for at all, set both levels to **Off**.

## Naming groups of faces

Click **People** in the sidebar. Named people come first. Below them, **Unnamed clusters** holds faces that look alike, grouped. Each card shows a few faces and how many there are; click the count to see them all.

If you edit a library, you name the faces in it from the group's card:

- **Name all** (with the group's count) names every face in it: type the name and click **Save**.
- **All … are...** (with the count) adds them to someone already named: pick from the people they look most like, or type to search by name.
- **Dismiss** hides the group for good, for faces you don't want to name (strangers, posters).

When some of a group's faces are in libraries you only view, the buttons say how many are yours to name, such as **Name 7 of 10**. The others are left as they are.

Each says what it did, with an **Undo** for a few seconds. Later, undo it under [Recent changes](#undoing-a-change).

A group can mix two people. Click a single face to open its photo or video; for editors and admins, **Who is this?** is already open for that face (in a photo, its box is red). Once you name it, the viewer moves on to the next face in the group.

Above the cards, sort the groups (**Largest first**, **Smallest first** or **Newest**) and use **Min faces** to hide small ones. Groups are worked out again within a few minutes of faces changing, and the heading says **Updating** meanwhile. After naming several, click **Refresh clusters** to see the new groups. **Merge close groups**, in the Faces row of Settings › Processing, joins groups close enough to be one person; it's on unless an admin turns it off.

Once someone is named, Lumiverb names new faces that look very like them by itself, and keeps doing so as you name more.

## Naming a face in a photo

In the viewer, click **Show faces**, or press **d**. Each face gets a box: white when no one has named it, green with the name when someone has, gray when it was dismissed. Editors and admins click a box:

- For an unnamed face, **Who is this?** lists the people it looks most like. Pick one, type in **Search by name...**, or click **+ New person**, type the name and click **Create**.
- For a named face: **View person**, **Remove tag**, or a name under **Change to:**. A tag you remove isn't put back by Lumiverb.

For a viewer, clicking a named face opens that person's page.

## People in a video

A video gets no boxes. Its **People** section in the viewer lists one face for each person seen, with the times they're on screen, such as `0:12–0:40`. Click a time to jump there; this works once the whole video is ready to play (see [Playing a video](videos.md#playing-a-video)). Editors and admins click **Who is this?**, or the name, to name or change it as for a photo.

## A person's page

Click a person on the People page. Their page shows each of their photos and videos once. A video's tile shows their face and **▶ Video**, and under it the first few times they're seen; click a time to play from there.

If you edit every library their faces are in, you can:

- click the name to rename them;
- click **Merge into...** and pick who this person really is: all their faces move there, and this person goes;
- click **Delete person**: the name goes, and their faces go back to unnamed groups.

Renaming, merging and deleting take every face the person has, in every library: a name is what they're called wherever they're seen. If some of their faces are in libraries you don't edit, the page says so and offers none of the three; an account admin can do it. The same goes for restoring someone dismissed.

## Undoing a change

**Recent changes**, at the top right of the People page, lists what was done to people, the latest first: two people merged, a person deleted, and a group named, added to someone or dismissed. Click **Undo** beside one.

- Each face goes back as it was before: whose it was, and any **Remove tag** too. A merged or deleted person comes back with their name.
- What someone has said about a face since then stays. If you named three of the faces after the merge, those three keep their new names, and the message says how many.
- Changes that build on each other are undone from the latest back. If Bob was merged into Ada and then Ada into Cy, undo Ada's merge first; Lumiverb says which one.
- A change can be undone for as long as clips stay in the trash (30 days, unless an admin chose otherwise in Settings).

An account admin sees every change, whoever made it. Anyone else sees those whose faces are all in libraries they edit.

Renaming someone, and naming or untagging a single face, aren't listed: do it again to put it right.

## Dismissed faces

**Dismissed**, at the top right of the People page, lists the groups dismissed. Click **Restore & Name**, then type a new name and click **Restore**, or pick a person already named to add them to.

## Finding someone's photos

- In the search box, type two letters of their name and pick them from **People**.
- Or use **Filters** › **Person...**.
- **Filters** › **Has faces** shows every clip with a face found.

Each adds a filter you can combine with a search or other filters (see [Browse and search](browse-and-search.md#filters-and-sorting)).

## Who can do what

- Everyone signed in sees the People page, but only faces in the libraries they can see: someone with no faces there isn't listed (see [Users and roles](users-and-roles.md)).
- It goes by the libraries you edit, not your role in the account. Someone who edits only one library names the faces in it, alone or in a group.
- Renaming, merging, deleting and restoring a dismissed person take every face they have, so you can do it when you edit every library those faces are in. An account admin always can.
- Faces and names never show on public pages.
