# Ratings, projects and sharing

Rate clips for yourself, gather the ones you want into projects to work on or send to an editing app, and share a project or a whole library with people who don't sign in.

## Ratings

There are three kinds, and you can use all three on a clip:

- **Favorite**: a heart.
- **Stars**: 1 to 5.
- **Color**: a red, orange, yellow, green, blue or purple label.

To rate one clip, hover over its thumbnail and click the heart in its corner (on a phone or tablet it's always there), or open it and use the **Rating** section of the viewer. In the viewer, the keys are faster: **f** for favorite, **1** to **5** for stars, **0** to clear them, **6** to **9** for red, orange, yellow and green, and backtick to clear the color. Clicking the same star or color again clears it. To rate many at once, select them and use the heart, stars and colors in the bar at the bottom (see [Selecting several clips](browse-and-search.md#selecting-several-clips)).

Ratings are yours. Everyone signed in, viewers too, has their own, and nobody sees anyone else's. Your stars show in a thumbnail's corner and your color as a stripe along its bottom, on a project's page too. Ratings don't exist on public pages.

## Finding what you rated

- **Favorites** in the sidebar shows everything you hearted, in every library you can see.
- **Filters** › **Rating** narrows any grid or search: **Favorites**; **Stars**, where clicking one star shows exactly that many and clicking a second makes a range; and **Color**.

A search with a rating filter can be kept with **Save search** (see [Saved searches](browse-and-search.md#saved-searches)).

## Projects

A project is a list of clips you choose, from any of your libraries: the picks for a client, a film's footage, a family album. Editors and admins make projects; viewers can open the ones that are shared. Clips in a project stay where they are in their libraries, and the files are never touched.

To make one:

- In **Projects**, click **New project**, type a name and, if you like, a description, and click **Create**.
- Or select clips, click **Add to project**, then **Create new project**, type a name and click **Create & add**.
- Or save a search as a project (see [Save a search as a project](#save-a-search-as-a-project)).

To add clips, select them, or open one in the viewer, and click **Add to project**, then the project. Type in **Search projects...** to find it in a long list. You add clips to your own projects.

To take clips out, open the project, select them and click **Remove from project**.

A project's page shows its clips in its sort order, with **Export** and **Settings** at the top. In **Settings**, the project's owner changes its **Name**, **Description**, **Sort order** and **Visibility**, or clicks **Move to trash**. The sort order is how the page and its public page show the clips, and the order an export lists them in:

- **Manual** (the default): the order they were added in (or arranged in through the API), as one grid.
- **Date added**: oldest added first, as one grid.
- **Date taken**: under a heading for each day, oldest first, and clips with no date taken last, under **Unknown date** (as the library's grid sorts them).

The **Projects** page has three tabs. **Active** shows your projects and those shared with you, each with its first clip as a cover; one someone else owns says **Shared**, and a public one **Public**. Hover over one of yours for **Archive**, which moves it to **Archived** (still readable and exportable; **Restore** brings it back), or **Delete**, which moves it to **Trash** with **Undo**. In **Trash**, click **Restore**, **Delete forever** or **Empty trash**. A project from before projects had owners belongs to nobody: everyone who can see its clips reads it, and only an account admin changes, archives or deletes it, and finds it in their trash. A project in the trash is deleted for good after the account's trash days (30 unless an admin changes them in **Settings › Files**).

When some of a project's clips are in the trash, archived or missing from disk, its page says so and leaves them out. **Restore them** brings back clips someone moved to the trash.

## Save a search as a project

On a library's page or in **All photos**, with a search, a filter or a folder chosen, click **Save as project** beside the filters (editors and admins), type a name and click **Save**. The project holds the clips the search finds now. It doesn't change as new clips arrive; to keep the search itself, use **Save search**.

A search that finds too many is refused: more than 10,000 clips, or more than 5,000 for a search with words. Narrow it first.

## Send to an editing app

On a project's page, click **Export**. The first time, **Send to editor** asks for a **Format**:

- **DaVinci Resolve / Premiere Pro** (an `.xml` file)
- **Final Cut Pro** (an `.fcpxml` file)

Tick **Make default** to skip the question next time in this browser, and click **Export file**. The arrow beside **Export** asks again.

The file points at your original files by their paths on the server. If the editing app runs on another computer where those paths differ, relink the clips there. Photos come in as stills. Clips in the trash, archived or missing from disk, and videos whose length isn't known, are left out, and Lumiverb says how many.

## Who sees a project

| Visibility | Who sees it |
|---|---|
| **Private (only you)** | You. New projects start private. |
| **Shared (all team members)** | Everyone in your account who can see at least one of its clips. They can open it, not change it; editors and admins can export it too. |
| **Public (anyone with link)** | Anyone with its link, without signing in. |

Only an admin can make a project public. Its owner can take it back to private or shared, which ends the link. An admin can make anyone's shared or public project private, or take photos out of it: see [Taking something down](users-and-roles.md#taking-something-down).

A project's clips show only to people who can see their library, and a public project's visitors see only the clips its owner can still see. See [Users and roles](users-and-roles.md).

## Send someone a link

Any page's address can be sent to someone else in your account: a photo, a project, or a library with the search and filters you have on. **It gives nobody access**: they sign in, and see only the photos they can see already.

What the link opens:

- **A photo or a project**: that photo, or that project. A private project opens only for you: choose **Shared** in its **Settings** first.
- **A library with a search or filters**: what matches when they open it, so new photos show up too. Favorites, stars and colors are each person's own: with those filters on, others see what *they* rated.

### Share what you've selected

Select photos and videos, in the web app or the iPhone or Mac app, then choose **Share**:

- **One**: you get its link.
- **More than one** (editors and admins): they become a shared project, named after the days they were taken unless you type another name, and you get its link. Everyone in your account finds it under **Projects**. It holds what you chose and doesn't change unless you change it.

### Share from the iPhone or Mac app

On a project's page, **Share** gives you its link. For one of your own, it also shows who can open it, which you can change there:

- **Only you**: it's private, and its link opens for nobody else.
- **Everyone in your account**: they see only the photos they can see already.
- **Anyone with the link**: it's [public](#public-links). Only an admin can choose this, and Lumiverb asks for your password first.

On the iPhone, a library's **⋯** menu has **Share link** too: it sends the library as you see it, with the search and filters you have on.

## Named links

A named link is a shortcut to a photo, a video, a project or a library, at an address you choose, such as `https://photos.example.com/media/picture-of-me`. **It gives nobody access**: whoever follows it needs to be able to see what it opens already.

Later you can point the same name at something else, and everyone who has the link sees the new one. It keeps working until you end it.

To make one:

1. Open the photo or video and click **Link to this photo** at the side, or **Link to this** at the top of a project or beside a library on the **Libraries** page.
2. Type a name. It's kept in lowercase letters, numbers and hyphens: "Picture of me" becomes `picture-of-me`.
3. Click **Save**, then **Copy**.

To point it at something else, do the same there with the same name. Lumiverb says what the name opens now; click **Open this one instead**.

**Settings › Links** lists your links, what each one opens and when it was made, with **Copy** and **End**. Ending one stops it for everyone, and its name can be used again. The photo or project itself isn't touched. An admin sees everyone's in the account, with who made each one, and can end them. What a link opens is named only if the admin can see it: not someone else's private project, for example.

Someone who follows a link signs in first. If they can't see what it opens, it says "This link doesn't open anything you can see." Only what's already [public](#public-links) opens without signing in. Links open things in this Lumiverb and nowhere else.

## Public links

**A public project.** Once a project is public, its page for visitors is its own address with `/public` in front of `/projects`. If you open it at `https://photos.example.com/projects/1a2b3c`, share `https://photos.example.com/public/projects/1a2b3c`. Moving the project to the trash stops the link until it's restored.

**A public library.** On the **Libraries** page (**Manage libraries** in the sidebar), an admin clicks **Not public** beside a library and confirms to make it **Public**. **Copy link** then copies the address to share. Click **Public** to stop sharing it.

Visitors must be able to reach your server: see [Network, phones and HTTPS](network.md).

## What a public page shows

Visitors see:

- a project's name, description and how many items it has, and its clips in its sort order; or a library's grid, which they can search (a limited number of times a minute), narrow to photos or videos and to dates, sorted by date taken;
- each photo, and each video's first 10 seconds unless an admin changes that in **Settings › Playback**;
- descriptions, tags, the text in photos, and a video's transcript as far as it plays.

They never see file names or folders, locations, camera details, notes, faces or people, or ratings, and they can't change anything.

A visitor's search is stopped once it has run for 10 seconds, and they're told to try fewer words. So is a search by someone trying a demo. Your own searches, signed in, are never stopped. To change the 10, set `LUMIVERB_VISITOR_SEARCH_SEC` (seconds) in the env file and restart Lumiverb. 0 means no limit. Only so many visitors' searches run at the same moment, 5 in each of the server's processes (a page asks for two: its photos and its filters): one more is told that search is busy and to try again in a moment. To change the 5, set `LUMIVERB_VISITOR_SEARCHES_AT_ONCE` the same way. 0 means no cap.

## Reports from visitors

A visitor to a public page can tell your admins about a photo or a video on it: that they're in it, that it's theirs, that it's harmful or illegal, or something else, with a note if they like. It's off until you turn it on for the whole server: add `LUMIVERB_REPORTS=on` to the env file and restart Lumiverb. Turn it on only if someone will look. A report nobody reads may be worse than no way to send one.

With it on, a photo's details on a public page end with **Report this photo**. The account's admins see how many wait as a number on **Admin**, and the list there under **Reports**: each photo once, with the reasons given, the first five notes, and:

- **Open**: the photo in its project or library, where an admin can [take it down](users-and-roles.md#taking-something-down).
- **Dismiss**: done with it. The photo stays as it is, and the notes are deleted.

A report takes nothing down by itself. It closes on its own once the photo isn't on that public page any more. Nobody but the account's admins sees reports.

A report doesn't say who sent it, and Lumiverb doesn't keep that. A web server in front of it may: on Linux, nginx's log has the address of every request, a sent report's too, but not which photo it was about or what it said. One address can send only a few an hour, and up to 100 photos can wait at once: past that, the visitor is thanked the same but nothing is added. **Reports** says when the list is full.

## Visits

Lumiverb counts what visitors to a public page do: pages seen, clips opened and videos played. It also counts projects exported, and how many people tried a demo. It counts on its own server, with no cookies and no outside script, and keeps nobody's address: a visitor is one each day, told apart that day by a code that can't be turned back into who they were, and from the next day only the totals are kept. Opening the same thing again within half an hour counts once. Search engines' crawlers and link previews are counted apart from people.

Who sees them:

- **A project's**: its owner and the account's admins, with **Visits** at the top of the project, beside **Export**: visitors, page views, clips opened, videos played and exports over the last 7, 30 or 90 days, a bar a day (hover one, or open **Day by day**), the clips most opened and played, and the sites visitors came from.
- **A public library's**: its admins, in **Library settings** under **Visits**.
- **The whole account's**: its admins, on the **Admin** page under **Visits**: every project and library visited in the last 30 days, and how many tried the demo.

On a server whose admin pages can't be reached from elsewhere, such as a demo, the command line says the same on the server itself:

```
lumiverb visits
lumiverb visits --project PROJECT_ID --days 7
```
