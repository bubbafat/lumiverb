"""Typer CLI entry point: scan, enrich (asks the scheduler), search, similar, library, user, admin."""

from pathlib import Path
from typing import Annotated

import json as _json
import logging
import os
import sys
import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from src.client.cli.client import LumiverbAPIError, LumiverbClient
from src.client.cli.config import ConfigError, get_admin_key, load_config, save_config
from src.client.cli.commands.ai import ai_app
from src.client.cli.commands.archive import archive_app
from src.client.cli.commands.device import device_app
from src.client.cli.commands.producers import producers_app
from src.client.cli.commands.projects import projects_app
from src.client.cli.commands.keys import keys_app
from src.client.cli.commands.maintenance import maintenance_app
from src.client.cli.commands.plugins import plugins_app
from src.client.cli.commands.settings import settings_app
from src.client.cli.commands.trash import trash_app
from src.client.cli.commands.users import user_app
from src.client.cli.commands.visits import visits as visits_command
from src.client.cli.decisions import in_projects, send_until_decided
from src.client.cli.hidden import key_typed
from src.shared.io_utils import normalize_path_prefix
from src.shared.logging_config import configure_logging

_log = logging.getLogger(__name__)

app = typer.Typer()
config_app = typer.Typer(help="Manage API URL and API key.")
app.add_typer(config_app, name="config")
library_app = typer.Typer(help="Create and list libraries.")
app.add_typer(library_app, name="library")
app.add_typer(projects_app, name="project")
app.add_typer(keys_app, name="keys")
app.add_typer(user_app, name="user")
app.add_typer(settings_app, name="settings")
filter_app = typer.Typer(help="Manage path filters (include/exclude patterns).")
app.add_typer(filter_app, name="filter")
app.add_typer(maintenance_app, name="maintenance")
app.add_typer(archive_app, name="archive")
app.add_typer(trash_app, name="trash")
app.add_typer(producers_app, name="producers")
app.add_typer(device_app, name="device")
app.add_typer(plugins_app, name="plugins")
app.add_typer(ai_app, name="ai")
app.command("visits")(visits_command)

from src.client.cli.commands.enrich import register as _register_enrich  # noqa: E402
from src.client.cli.commands.pausing import register as _register_pausing  # noqa: E402

_register_pausing(app)
_register_enrich(app)

console = Console()


@app.callback()
def _main() -> None:
    """Lumiverb media asset management CLI."""
    from src.client.cli.config import machine_settings
    from src.processing import machine

    configure_logging()
    machine.use(machine_settings)  # read when a command first needs it


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------


@config_app.command("set")
def config_set(
    api_url: Annotated[str | None, typer.Option("--api-url")] = None,
    api_key: Annotated[str | None, typer.Option("--api-key", help="The key, or - to paste it (not shown; Enter ends it) or pipe it in.")] = None,
    admin_key: Annotated[str | None, typer.Option("--admin-key", help="The key, or - to paste it (not shown; Enter ends it) or pipe it in.")] = None,
) -> None:
    """Set API URL, API key, and/or admin key in ~/.lumiverb/config.json.

    The vision AI endpoint and model, and everything else that changes what
    gets made, are the account's: Settings → AI in the web app."""
    if api_key == "-" and admin_key == "-":
        console.print("[red]Only one key can come from stdin.[/red]")
        raise typer.Exit(1)
    if "-" in (api_key, admin_key):
        key = key_typed("API key" if api_key == "-" else "Admin key")
        if not key:
            console.print("[red]No key on stdin.[/red]")
            raise typer.Exit(1)
        if api_key == "-":
            api_key = key
        else:
            admin_key = key
    cfg = load_config()
    if api_url is not None:
        cfg.api_url = api_url.rstrip("/")
    if api_key is not None:
        cfg.api_key = api_key
    if admin_key is not None:
        cfg.admin_key = admin_key
    save_config(cfg)
    console.print("[green]Config saved.[/green]")


@config_app.command("show")
def config_show() -> None:
    """Show current API URL and whether an API key is set."""
    cfg = load_config()
    table = Table(show_header=False)
    table.add_column("Key", style="dim")
    table.add_column("Value")
    table.add_row("api_url", escape(cfg.api_url))
    table.add_row("api_key", escape("[set]") if cfg.api_key else escape("[not set]"))
    table.add_row("admin_key", escape("[set]") if cfg.admin_key else escape("[not set]"))
    console.print(table)
    if cfg.root_map:
        console.print("Library roots on this machine (server → here):")
        for src, dst in sorted(cfg.root_map.items()):
            console.print(f"  {escape(src)} → {escape(dst)}", soft_wrap=True)


@config_app.command("map-root")
def config_map_root(
    server_prefix: Annotated[str, typer.Argument(help="Library root prefix as stored on the server, e.g. /Volumes/media-01.")],
    local_prefix: Annotated[str, typer.Argument(help="Where that folder is on this machine, e.g. /mnt/media-01.")],
) -> None:
    """Map a library root prefix to where it is on this machine.

    Libraries keep the root the editing machine sees, since exports point
    editors there. Scan and enrich on this machine use the mapped path.
    """
    from src.processing.roots import _clean

    if not server_prefix.startswith("/") or not local_prefix.startswith("/"):
        console.print("[red]Both paths must be absolute.[/red]")
        raise typer.Exit(1)
    src, dst = _clean(server_prefix), _clean(local_prefix)
    cfg = load_config()
    cfg.root_map = {k: v for k, v in cfg.root_map.items() if _clean(k) != src}
    cfg.root_map[src] = dst
    save_config(cfg)
    console.print(f"[green]Mapped[/green] {escape(src)} → {escape(dst)}")
    if not Path(dst).is_dir():
        console.print(f"[yellow]{escape(dst)} is not a folder right now. Is the volume mounted?[/yellow]")


@config_app.command("unmap-root")
def config_unmap_root(
    server_prefix: Annotated[str, typer.Argument(help="A prefix added with map-root.")],
) -> None:
    """Remove a root mapping."""
    from src.processing.roots import _clean

    src = _clean(server_prefix)
    cfg = load_config()
    kept = {k: v for k, v in cfg.root_map.items() if _clean(k) != src}
    if len(kept) == len(cfg.root_map):
        console.print(f"[red]No mapping for {escape(src)}.[/red]")
        raise typer.Exit(1)
    cfg.root_map = kept
    save_config(cfg)
    console.print(f"[green]Unmapped[/green] {escape(src)}")


# ---------------------------------------------------------------------------
# library
# ---------------------------------------------------------------------------


@library_app.command("create")
def library_create(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name.")],
    path: Annotated[str, typer.Option("--path", "-p", help="Root path on disk.")],
) -> None:
    """Create a library with the given name and root path. Needs an account
    admin's key: choosing a library's folder is an account admin's."""
    client = LumiverbClient()
    resp = client.post("/v1/libraries", json={"name": name, "root_path": path})
    data = resp.json()
    library_id = data.get("library_id", "")
    console.print(f"[green]Library created: {escape(library_id)}[/green]")
    console.print(f"  name: {escape(data.get('name', name))}")
    console.print(f"  root_path: {escape(data.get('root_path', path))}")


@library_app.command("list")
def library_list() -> None:
    """List all libraries for the current tenant (trashed libraries are hidden by default)."""
    client = LumiverbClient()
    resp = client.get("/v1/libraries")
    libraries = resp.json()
    table = Table(title="Libraries")
    table.add_column("ID", style="dim")
    table.add_column("Name")
    table.add_column("Root path", overflow="fold")
    from src.processing.originals import where

    root_map = load_config().root_map
    # Shown only when a mapping moves a root on this machine.
    here = {lib.get("library_id"): where(lib, root_map) for lib in libraries}
    mapped = any(str(p) != lib.get("root_path") for lib in libraries if (p := here[lib.get("library_id")]))
    if mapped:
        table.add_column("Here", overflow="fold")
    table.add_column("Last ingest")
    for lib in libraries:
        local = here[lib.get("library_id")]
        row = [escape(lib.get("library_id", "")), escape(lib.get("name", "")), escape(lib.get("root_path", ""))]
        if mapped:
            row.append(escape(str(local)) if local is not None and str(local) != lib.get("root_path") else "")
        row.append(escape(lib.get("last_scan_at") or "—"))
        table.add_row(*row)
    console.print(table)


@library_app.command("report-changes")
def library_report_changes(
    paths: Annotated[list[str] | None, typer.Argument(help="Files or folders that changed.")] = None,
    stdin: Annotated[bool, typer.Option("--stdin", help="Also read paths from standard input, one per line.")] = False,
) -> None:
    """Tell the server these paths changed on storage, so its scheduler scans them.

    The machine holding the storage reports what it sees change; the server
    mounts it over the network and can't watch it. Paths under a root
    mapped with `config map-root` are sent as the library stores them.
    """
    import os

    from src.processing.roots import unmap_path

    given = list(paths or [])
    if stdin:
        given += [line.strip() for line in sys.stdin if line.strip()]
    if not given:
        console.print("[red]No paths given.[/red]")
        raise typer.Exit(1)
    root_map = load_config().root_map
    server_paths = [unmap_path(os.path.abspath(p), root_map) for p in given]

    client = LumiverbClient()
    accepted, libraries, unmatched, sample = 0, set(), 0, []
    for i in range(0, len(server_paths), 10_000):
        body = client.post("/v1/changes", json={"paths": server_paths[i:i + 10_000]}).json()
        accepted += body["accepted"]
        libraries |= set(body["libraries"])
        unmatched += body["unmatched"]
        sample += body["unmatched_sample"]
    n_libs = len(libraries)
    console.print(
        f"Reported {accepted:,} change{'s' if accepted != 1 else ''} "
        f"in {n_libs:,} librar{'ies' if n_libs != 1 else 'y'}."
    )
    if unmatched:
        console.print(f"[yellow]{unmatched:,} path{'s are' if unmatched != 1 else ' is'} in no library:[/yellow]")
        for p in sample[:10]:
            console.print(f"  {escape(p)}", soft_wrap=True)


@library_app.command("update")
def library_update(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name to update.")],
    root_path: Annotated[str | None, typer.Option("--root-path", "-p", help="New root path on disk.")] = None,
    new_name: Annotated[str | None, typer.Option("--new-name", help="New library name.")] = None,
) -> None:
    """Update a library's root path or name. A new root path needs an account
    admin's key: choosing a library's folder is an account admin's."""
    if root_path is None and new_name is None:
        console.print("[red]Provide at least --root-path or --new-name[/red]")
        raise typer.Exit(1)
    client = LumiverbClient()
    resp = client.get("/v1/libraries")
    libraries = resp.json()
    match = next((lib for lib in libraries if lib.get("name") == name), None)
    if match is None:
        console.print(f"[red]Library not found: {escape(name)}[/red]")
        raise typer.Exit(1)
    library_id = match["library_id"]
    payload: dict[str, str] = {}
    if root_path is not None:
        payload["root_path"] = root_path
    if new_name is not None:
        payload["name"] = new_name
    resp = client.patch(f"/v1/libraries/{library_id}", json=payload)
    data = resp.json()
    console.print(f"[green]Library updated: {escape(library_id)}[/green]")
    console.print(f"  name: {escape(str(data.get('name')))}")
    console.print(f"  root_path: {escape(str(data.get('root_path')))}")


LIBRARY_ROLES = ("admin", "editor", "viewer", "none", "default")


@library_app.command("people")
def library_people(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name.")],
) -> None:
    """Who can see and edit a library: everyone in the account with their role on it.
    Needs the library's admin, or an account admin."""
    client = LumiverbClient()
    library = _library_named(client, name, trashed=False)
    data = client.get(f"/v1/libraries/{library['library_id']}/people").json()
    table = Table(title=f"{escape(name)}{' (private)' if data['private'] else ''}")
    table.add_column("EMAIL")
    table.add_column("ROLE HERE")
    table.add_column("HOW")
    for p in data["people"]:
        if p["account_role"] == "admin":
            how = "account admin"
        elif p["set_role"] is not None:
            how = "set for this library"
        elif data["private"]:
            how = "private library"
        elif not p["every_library"]:
            how = "sees only what they're given"
        else:
            how = f"account role ({p['account_role']})"
        table.add_row(escape(p["email"]), escape(p["role"]), escape(how))
    console.print(table)


@library_app.command("role")
def library_role(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name.")],
    email: Annotated[str, typer.Option("--email", help="Whose role.")],
    role: Annotated[str, typer.Option(
        "--role", help="admin (the library's admin), editor, viewer, none (they don't see it), "
                       "or default (their account role again).")],
) -> None:
    """Set someone's role on one library. Needs the library's admin, or an account admin.
    A higher role than they have is given in the web app: the library's settings, signed in and with your password."""
    if role not in LIBRARY_ROLES:
        console.print(f"[red]Error: role must be one of: {', '.join(LIBRARY_ROLES)}[/red]")
        raise typer.Exit(1)
    client = LumiverbClient()
    library = _library_named(client, name, trashed=False)
    people = client.get(f"/v1/libraries/{library['library_id']}/people").json()["people"]
    person = next((p for p in people if p["email"] == email), None)
    if person is None:
        console.print(f"[red]Error: no one in the account has the email {escape(email)}.[/red]")
        raise typer.Exit(1)
    resp = client.raw("PUT", f"/v1/libraries/{library['library_id']}/people/{person['user_id']}",
                      json={"role": None if role == "default" else role})
    if resp.status_code >= 400:
        err = resp.json().get("error", {}) if resp.content else {}
        console.print(f"[red]Error: {escape(err.get('message') or f'HTTP {resp.status_code}')}[/red]")
        raise typer.Exit(1)
    console.print(f"[green]{escape(email)} on {escape(name)}: {escape(str(resp.json()['role']))}[/green]")


@library_app.command("private")
def library_private(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name.")],
    private: Annotated[bool, typer.Option(
        "--on/--off", help="On: only account admins and the people given a role on it see it.")],
) -> None:
    """Make a library private, or open to everyone in the account at their role.
    Needs the library's admin, or an account admin. It's opened (--off) in the web app: the library's settings,
    signed in and with your password."""
    client = LumiverbClient()
    library = _library_named(client, name, trashed=False)
    client.patch(f"/v1/libraries/{library['library_id']}", json={"private": private})
    console.print(f"[green]{escape(name)} is {'private' if private else 'open to the account'}.[/green]")


@library_app.command("infer-location")
def library_infer_location(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name.")],
    on: Annotated[bool, typer.Option(
        "--on/--off", help="On: its clips without a location are placed from those taken around the same time.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Remove its guesses without asking (turning it off).")] = False,
) -> None:
    """Guess where a library's clips were (Infer location), or stop and remove its guesses.
    Needs the library's admin, or an account admin."""
    from src.client.cli.decisions import send_until_decided

    def remove(details: dict) -> dict:
        n = int(details.get("clips", 0))
        console.print(f"[yellow]{n:,} clip{'' if n == 1 else 's'} in {escape(name)} {'has' if n == 1 else 'have'} a "
                      "location guess; turning it off removes them. A location a person set stays.[/yellow]")
        if not yes and not typer.confirm("Go ahead?", default=False):
            raise typer.Exit(0)
        return {"remove_guesses": True}

    client = LumiverbClient()
    library = _library_named(client, name, trashed=False)
    send_until_decided(client, "PATCH", f"/v1/libraries/{library['library_id']}", {"infer_location": on},
                       answers={"guesses_exist": remove}, failed="Couldn't change it")
    console.print(f"[green]{escape(name)}: {'guessing locations' if on else 'no location guesses'}.[/green]")


@library_app.command("find-faces")
def library_find_faces(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name.")],
    on: Annotated[bool, typer.Option(
        "--on/--off", help="On: faces are looked for in its photos and videos. Off: they aren't, and the ones found go.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Remove its faces without asking (turning it off).")] = False,
) -> None:
    """Look for faces in a library's photos and videos (Find faces), or stop and remove the ones found in it.
    Needs the library's admin, or an account admin."""
    from src.client.cli.decisions import send_until_decided

    def remove(details: dict) -> dict:
        n, named = int(details.get("found", 0)), int(details.get("named", 0))
        console.print(f"[yellow]{n:,} face{'' if n == 1 else 's'} found in {escape(name)}"
                      f"{f', {named:,} of them named' if named else ''}; turning it off removes them. "
                      "People keep their names, and their faces from other libraries.[/yellow]")
        if not yes and not typer.confirm("Go ahead?", default=False):
            raise typer.Exit(0)
        return {"remove_faces": True}

    client = LumiverbClient()
    library = _library_named(client, name, trashed=False)
    send_until_decided(client, "PATCH", f"/v1/libraries/{library['library_id']}", {"find_faces": on},
                       answers={"faces_exist": remove}, failed="Couldn't change it")
    console.print(f"[green]{escape(name)}: {'looking for faces' if on else 'not looking for faces'}.[/green]")


def _library_named(client: LumiverbClient, name: str, *, trashed: bool) -> dict:
    """The library with this name, in the trash or out of it; exits 1 if there's none."""
    libraries = client.get("/v1/libraries", params={"include_trashed": True}).json()
    match = next((lib for lib in libraries if lib.get("name") == name
                  and (lib.get("status") == "trashed") == trashed), None)
    if match is None:
        console.print(f"[red]Library not found{' in the trash' if trashed else ''}: {escape(name)}[/red]")
        raise typer.Exit(1)
    return match


@library_app.command("delete")
def library_delete(
    name: Annotated[
        str,
        typer.Option("--name", "-n", help="Library name to move to trash."),
    ],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
    remove_from_projects: Annotated[
        bool, typer.Option("--remove-from-projects",
                           help="Its clips in projects: hidden there now, gone from them once deleted for good."),
    ] = False,
) -> None:
    """Move a library to the trash with everything in it. It's deleted for good
    after the trash days (lumiverb settings show); 'lumiverb library restore'
    brings it back until then."""
    client = LumiverbClient()
    library_id = _library_named(client, name, trashed=False)["library_id"]
    # Archived clips aren't deleted on their own, but they go with their library.
    archived = int(client.get("/v1/archive", params={"library_id": library_id, "limit": 1}).json().get("total", 0))
    if archived:
        console.print(f"Its {archived:,} archived {'clip goes' if archived == 1 else 'clips go'} with it.")
    if not yes and not typer.confirm(f"Delete library '{name}'? This moves it to trash.", default=False):
        console.print("Aborted.")
        raise typer.Exit(0)

    # The API asks about clips that projects use: answer from the flag, else ask here.
    send_until_decided(
        client, "DELETE", f"/v1/libraries/{library_id}", {"remove_from_projects": remove_from_projects},
        answers={"in_projects": in_projects(
            yes=yes, what="in the trash they're hidden there, and deleted for good they leave")},
        failed=f"Couldn't delete '{name}'",  # printed as text (send_until_decided)
    )
    console.print(f"Library '{escape(name)}' moved to trash.")
    console.print("Restore it with 'lumiverb library restore', or delete it for good now with "
                  "'lumiverb library empty-trash --name'.")


@library_app.command("restore")
def library_restore(
    name: Annotated[str, typer.Option("--name", "-n", help="Library name in the trash.")],
) -> None:
    """Take a library out of the trash with the clips that went with it. It comes back private."""
    client = LumiverbClient()
    library_id = _library_named(client, name, trashed=True)["library_id"]
    client.post(f"/v1/libraries/{library_id}/restore")
    console.print(f"Library '{escape(name)}' restored, with the clips that went with it. It's private now, "
                  "even if it was public before.")


@library_app.command("empty-trash")
def library_empty_trash(
    name: Annotated[str | None, typer.Option("--name", "-n", help="This library in the trash.")] = None,
    all_: Annotated[bool, typer.Option("--all", help="Every library in the trash.")] = False,
    remove_from_projects: Annotated[bool, typer.Option(
        "--remove-from-projects", help="Their clips in projects leave them.")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask; with clips in projects, fail "
                                                          "unless --remove-from-projects.")] = False,
) -> None:
    """Permanently delete libraries in the trash and their assets: one (--name), or
    all of them (--all) (admins only)."""
    if (name is None) == (not all_):
        console.print("[red]Give --name, or --all for every library in the trash.[/red]")
        raise typer.Exit(2)
    client = LumiverbClient()
    resp = client.get("/v1/libraries", params={"include_trashed": True})
    libraries = resp.json()
    trashed = [lib for lib in libraries if lib.get("status") == "trashed"
               and (name is None or lib.get("name") == name)]
    if not trashed:
        console.print("Trash is empty." if name is None else f"No library named '{escape(name)}' in the trash.")
        raise typer.Exit(0)
    for lib in trashed:
        console.print(f"  {escape(lib.get('name', ''))} ({escape(lib.get('library_id', ''))})")
    # Deleting the clips for good takes them out of every project.
    usage = client.post(
        "/v1/assets/project-usage", json={"library_ids": [lib["library_id"] for lib in trashed]}
    ).json()
    n_in_projects = usage.get("assets_in_projects", 0)
    if n_in_projects:
        named = usage.get("projects", [])
        total = len(named) + usage.get("other_projects", 0)
        one = n_in_projects == 1
        console.print(
            f"[yellow]{n_in_projects:,} {'clip' if one else 'clips'} from "
            f"{'this library' if len(trashed) == 1 else 'these libraries'} "
            f"{'is' if one else 'are'} in {total:,} {'project' if total == 1 else 'projects'}; "
            f"deleting {'it' if one else 'them'} for good removes {'it' if one else 'them'} from "
            f"{'that project' if total == 1 else 'those projects'}:[/yellow]"
        )
        for p in named:
            notes = ", ".join(n for n in (
                "archived" if p.get("status") == "archived" else "",
                "in the trash" if p.get("in_trash") else "",
            ) if n)
            console.print(f"  {escape(p.get('name', ''))}: {int(p.get('clips') or 0):,}"
                          + (f" ({escape(notes)})" if notes else ""))
        if usage.get("other_projects"):
            console.print(f"  and {int(usage['other_projects']):,} more you can't see")
        if yes and not remove_from_projects:
            console.print("[red]Add --remove-from-projects to go ahead.[/red]")
            raise typer.Exit(2)
    if not yes and not typer.confirm(
        f"Permanently delete {len(trashed)} "
        f"{'library and all its' if len(trashed) == 1 else 'libraries and all their'} assets?",
        default=False,
    ):
        console.print("Aborted.")
        raise typer.Exit(0)
    # The user has seen which projects lose clips and said yes (or gave --remove-from-projects).
    empty_resp = client.post("/v1/libraries/empty-trash", json={
        "library_ids": [lib["library_id"] for lib in trashed], "remove_from_projects": bool(n_in_projects),
    })
    data = empty_resp.json()
    n = data.get("deleted", 0)
    console.print(f"Deleted {n:,} {'library' if n == 1 else 'libraries'}.")


# ---------------------------------------------------------------------------
# tenant
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# filter
# ---------------------------------------------------------------------------


def _resolve_library_id_for_filter(client: LumiverbClient, library: str) -> str:
    """Resolve library name to ID."""
    libraries = client.get("/v1/libraries").json()
    match = next((lib for lib in libraries if lib["name"] == library), None)
    if match is None:
        console.print(f"[red]Library not found: {escape(library)}[/red]")
        raise typer.Exit(1)
    return match["library_id"]


@filter_app.command("list")
def filter_list(
    library: Annotated[str | None, typer.Option("--library", "-l", help="Library name. Omit to show tenant defaults.")] = None,
) -> None:
    """List filters for a library or tenant defaults."""
    client = LumiverbClient()
    if library:
        library_id = _resolve_library_id_for_filter(client, library)
        resp = client.get(f"/v1/libraries/{library_id}/filters")
        data = resp.json()
        title = f"Filters for library: {escape(library)}"
    else:
        resp = client.get("/v1/tenant/filter-defaults")
        data = resp.json()
        title = "Tenant default filters"

    table = Table(title=title)
    table.add_column("ID", style="dim")
    table.add_column("Type")
    table.add_column("Pattern")
    includes = data.get("includes", [])
    excludes = data.get("excludes", [])
    for f in includes:
        table.add_row(escape(f.get("filter_id") or f.get("default_id", "")), "include", escape(f["pattern"]))
    for f in excludes:
        table.add_row(escape(f.get("filter_id") or f.get("default_id", "")), "exclude", escape(f["pattern"]))
    if not includes and not excludes:
        console.print(f"No filters configured ({title.lower()}).")
    else:
        console.print(table)


def _filter_scope(library: str | None, tenant_default: bool) -> None:
    """A filter change says where: --library, or --tenant-default for every library's default."""
    if (library is None) == (not tenant_default):
        console.print("[red]Give --library, or --tenant-default for the account's defaults.[/red]")
        raise typer.Exit(2)


@filter_app.command("add")
def filter_add(
    pattern: Annotated[str, typer.Argument(help="Glob pattern (e.g. '**/Output/**').")],
    library: Annotated[str | None, typer.Option("--library", "-l", help="Library name.")] = None,
    tenant_default: Annotated[bool, typer.Option(
        "--tenant-default", help="Add to the account's defaults (every new library's).")] = False,
    include: Annotated[bool, typer.Option("--include", help="Add as include filter.")] = False,
    exclude: Annotated[bool, typer.Option("--exclude", help="Add as exclude filter.")] = False,
) -> None:
    """Add a path filter to a library (--library) or the account's defaults
    (--tenant-default). Specify --include or --exclude."""
    _filter_scope(library, tenant_default)
    if include == exclude:
        console.print("[red]Specify exactly one of --include or --exclude.[/red]")
        raise typer.Exit(1)
    filter_type = "include" if include else "exclude"

    client = LumiverbClient()
    if library:
        library_id = _resolve_library_id_for_filter(client, library)
        resp = client.post(
            f"/v1/libraries/{library_id}/filters",
            json={"type": filter_type, "pattern": pattern},
        )
        data = resp.json()
        console.print(f"[green]Added {filter_type} filter to library {escape(library)}:[/green] {escape(pattern)}")
        console.print(f"  ID: {escape(data.get('filter_id') or data.get('default_id', ''))}")
    else:
        resp = client.post(
            "/v1/tenant/filter-defaults",
            json={"type": filter_type, "pattern": pattern},
        )
        data = resp.json()
        console.print(f"[green]Added tenant default {filter_type} filter:[/green] {escape(pattern)}")
        console.print(f"  ID: {escape(data.get('default_id', ''))}")


@filter_app.command("remove")
def filter_remove(
    filter_id: Annotated[str, typer.Argument(help="Filter ID to remove (lpf_... or tpfd_...).")],
    library: Annotated[str | None, typer.Option("--library", "-l", help="Library name.")] = None,
    tenant_default: Annotated[bool, typer.Option(
        "--tenant-default", help="Remove one of the account's defaults.")] = False,
) -> None:
    """Remove a filter by ID, from a library (--library) or the account's defaults (--tenant-default)."""
    _filter_scope(library, tenant_default)
    client = LumiverbClient()
    if library:
        library_id = _resolve_library_id_for_filter(client, library)
        client.delete(f"/v1/libraries/{library_id}/filters/{filter_id}")
        console.print(f"[green]Removed filter {escape(filter_id)} from library {escape(library)}.[/green]")
    else:
        client.delete(f"/v1/tenant/filter-defaults/{filter_id}")
        console.print(f"[green]Removed tenant default filter {escape(filter_id)}.[/green]")



admin_app = typer.Typer(help="Admin operations (tenant provisioning, API keys). Requires admin key.")
app.add_typer(admin_app, name="admin")
admin_keys_app = typer.Typer(help="Manage API keys for a tenant.")
admin_app.add_typer(admin_keys_app, name="keys")
admin_tenants_app = typer.Typer(help="Manage tenants.")
admin_app.add_typer(admin_tenants_app, name="tenants")


# ---------------------------------------------------------------------------
# admin maintenance
# ---------------------------------------------------------------------------


@admin_app.command("maintenance")
def admin_maintenance(
    start: Annotated[
        bool,
        typer.Option("--start", help="Enable maintenance mode."),
    ] = False,
    end: Annotated[
        bool,
        typer.Option("--end", help="Disable maintenance mode."),
    ] = False,
    message: Annotated[
        str,
        typer.Option("--message", "-m", help="Reason shown in status (used with --start)."),
    ] = "",
) -> None:
    """Show, enable, or disable tenant maintenance mode.

    With no flags: show current status.
    With --start [--message '...']: enable maintenance mode (workers stop claiming jobs).
    With --end: disable maintenance mode.
    """
    if start and end:
        console.print("[red]--start and --end are mutually exclusive.[/red]")
        raise typer.Exit(1)

    client = LumiverbClient()

    if start:
        resp = client.post("/v1/tenant/maintenance/start", json={"message": message})
        data = resp.json()
        console.print(f"[yellow]Maintenance mode enabled.[/yellow]")
        if data.get("message"):
            console.print(f"  Message:    {escape(data['message'])}")
        console.print(f"  Started at: {escape(data.get('started_at') or '')}")
        return

    if end:
        client.post("/v1/tenant/maintenance/end", json={})
        console.print("[green]Maintenance mode disabled.[/green]")
        return

    # No flags — show status.
    resp = client.get("/v1/tenant/maintenance/status")
    data = resp.json()
    active = data.get("active", False)
    if active:
        console.print(f"[yellow]Maintenance mode: ACTIVE[/yellow]")
        if data.get("message"):
            console.print(f"  Message:    {escape(data['message'])}")
        if data.get("started_at"):
            console.print(f"  Started at: {escape(data['started_at'])}")
    else:
        console.print("[green]Maintenance mode: inactive[/green]")


def _require_admin_key(
    admin_key: str | None,
) -> str:
    """The admin key: --admin-key, else LUMIVERB_ADMIN_KEY, else the config's
    (lumiverb config set --admin-key); exits if none."""
    key = admin_key or _get_env_admin_key() or get_admin_key()
    if not key:
        typer.echo(
            "Admin key required. Use --admin-key, set LUMIVERB_ADMIN_KEY, "
            "or save it with 'lumiverb config set --admin-key'.",
            err=True,
        )
        raise typer.Exit(1)
    return key


def _get_env_admin_key() -> str | None:
    """Read LUMIVERB_ADMIN_KEY from environment."""
    import os
    return os.environ.get("LUMIVERB_ADMIN_KEY") or None


# ---------------------------------------------------------------------------
# admin keys
# ---------------------------------------------------------------------------


@admin_keys_app.command("create")
def admin_keys_create(
    tenant_id: Annotated[str, typer.Option("--tenant-id", help="Tenant ID (e.g. ten_xxx).")],
    name: Annotated[str, typer.Option("--name", "-n", help="Human-readable label for the key (e.g. robert-macbook).")],
    admin_key: Annotated[
        str | None,
        typer.Option("--admin-key", envvar="LUMIVERB_ADMIN_KEY", help="Admin key for API auth."),
    ] = None,
) -> None:
    """Create a new API key for a tenant. The raw key is printed once and never stored."""
    key = _require_admin_key(admin_key)
    client = LumiverbClient(api_key_override=key)
    resp = client.post(
        f"/v1/admin/tenants/{tenant_id}/keys",
        json={"name": name},
    )
    data = resp.json()
    raw_key = data.get("api_key", "")
    console.print(f"[green]API key created.[/green]")
    console.print(raw_key, markup=False)


@admin_keys_app.command("list")
def admin_keys_list(
    tenant_id: Annotated[str, typer.Option("--tenant-id", help="Tenant ID (e.g. ten_xxx).")],
    admin_key: Annotated[
        str | None,
        typer.Option("--admin-key", envvar="LUMIVERB_ADMIN_KEY", help="Admin key for API auth."),
    ] = None,
) -> None:
    """List API key metadata for a tenant (name, created_at). Raw keys are never shown."""
    key = _require_admin_key(admin_key)
    client = LumiverbClient(api_key_override=key)
    resp = client.get(f"/v1/admin/tenants/{tenant_id}/keys")
    keys = resp.json()
    table = Table(title=f"Keys for tenant {escape(tenant_id)}")
    table.add_column("Name")
    table.add_column("Created")
    for k in keys:
        table.add_row(escape(k.get("name") or ""), escape(k.get("created_at") or ""))
    console.print(table)


# ---------------------------------------------------------------------------
# admin tenants
# ---------------------------------------------------------------------------


@admin_tenants_app.command("list")
def admin_tenants_list(
    admin_key: Annotated[
        str | None,
        typer.Option("--admin-key", envvar="LUMIVERB_ADMIN_KEY", help="Admin key for API auth."),
    ] = None,
) -> None:
    """List all tenants with id, name, plan, status."""
    key = _require_admin_key(admin_key)
    client = LumiverbClient(api_key_override=key)
    resp = client.get("/v1/admin/tenants")
    tenants = resp.json()
    table = Table(title="Tenants")
    table.add_column("Tenant ID", style="dim")
    table.add_column("Name")
    table.add_column("Plan")
    table.add_column("Status")
    for t in tenants:
        table.add_row(
            escape(t.get("tenant_id") or ""),
            escape(t.get("name") or ""),
            escape(t.get("plan") or ""),
            escape(t.get("status") or ""),
        )
    console.print(table)


@admin_tenants_app.command("set-vision")
def admin_tenant_set_vision(
    tenant_id: Annotated[str, typer.Option("--tenant-id", "-t", help="Tenant ID.")],
    vision_api_url: Annotated[str | None, typer.Option("--vision-api-url", help="OpenAI-compatible vision API base URL.")] = None,
    vision_api_key: Annotated[str | None, typer.Option("--vision-api-key", help="API key for the vision endpoint.")] = None,
    vision_model_id: Annotated[str | None, typer.Option("--vision-model-id", help="Vision model ID; one the endpoint offers (Settings → AI lists them).")] = None,
    admin_key: Annotated[str | None, typer.Option("--admin-key", envvar="LUMIVERB_ADMIN_KEY", help="Admin key for API auth.")] = None,
) -> None:
    """Set the vision API URL, key, and/or model ID for a tenant."""
    if vision_api_url is None and vision_api_key is None and vision_model_id is None:
        console.print("[red]Provide at least one of --vision-api-url, --vision-api-key, or --vision-model-id.[/red]")
        raise typer.Exit(1)
    key = _require_admin_key(admin_key)
    client = LumiverbClient(api_key_override=key)
    body: dict = {}
    if vision_api_url is not None:
        body["vision_api_url"] = vision_api_url
    if vision_api_key is not None:
        body["vision_api_key"] = vision_api_key
    if vision_model_id is not None:
        body["vision_model_id"] = vision_model_id
    resp = client.patch(f"/v1/admin/tenants/{tenant_id}", json=body)
    data = resp.json()
    console.print(f"[green]Tenant {escape(data['tenant_id'])} updated.[/green]")
    console.print(f"  vision_api_url: {escape(str(data['vision_api_url']))}")
    if data.get("vision_model_id"):
        console.print(f"  vision_model_id: {escape(data['vision_model_id'])}")


# ---------------------------------------------------------------------------
# admin vision-test
# ---------------------------------------------------------------------------


@admin_app.command("vision-test")
def admin_vision_test(
    path: Annotated[
        Path,
        typer.Option("--path", help="Directory containing test images."),
    ],
    url: Annotated[
        str | None,
        typer.Option("--url", help="Vision API base URL (default: configured URL)."),
    ] = None,
    api_key: Annotated[
        str | None,
        typer.Option("--api-key", help="Vision API key (default: the account's, with an admin's key)."),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option("--model", help="Model ID (default: configured/auto-discovered model)."),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Output JSON path (default: <path>/vision-test-<timestamp>.json)."),
    ] = None,
) -> None:
    """Run describe + OCR against every image in a directory and save results as JSON.

    Useful for benchmarking vision models: save one run as baseline.json,
    then compare future runs to see how model changes affect output.
    """
    from datetime import datetime, timezone

    from src.shared.file_extensions import IMAGE_EXTENSIONS
    from src.processing.workers.captions.factory import get_caption_provider

    path = path.expanduser().resolve()
    if not path.is_dir():
        console.print(f"[red]Not a directory: {escape(str(path))}[/red]")
        raise typer.Exit(1)

    # Collect image files (sorted alphabetically)
    images = sorted(
        [f for f in path.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTENSIONS],
        key=lambda f: f.name.lower(),
    )
    if not images:
        console.print(f"[yellow]No images found in {escape(str(path))}[/yellow]")
        raise typer.Exit(0)

    # Resolve vision config (CLI config > tenant config > auto-discover)
    client = LumiverbClient()
    vision_url, vision_key, model_id, source = _resolve_vision_config(client)

    # --api-key override
    if api_key:
        vision_key = api_key

    # --url override
    if url:
        vision_url = url.rstrip("/")

    # --model override; fall back to auto-discover if url changed
    if model:
        model_id = model
    elif url:
        from src.processing.workers.captions.model_discovery import discover_model_id
        model_id = discover_model_id(vision_url, vision_key)

    if not vision_url:
        console.print("[red]No --url provided and no vision API configured (client or tenant).[/red]")
        raise typer.Exit(1)

    provider = get_caption_provider(model_id, vision_url, vision_key)

    # Default output path
    if output is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        output = path / f"vision-test-{ts}.json"

    console.print(f"Model: [cyan]{escape(str(model_id))}[/cyan]  URL: [cyan]{escape(vision_url)}[/cyan]")
    console.print(f"Images: [cyan]{len(images)}[/cyan]  Output: [cyan]{escape(str(output))}[/cyan]")
    console.print()

    results: list[dict] = []
    for i, img_path in enumerate(images, 1):
        console.print(f"[dim][{i:d}/{len(images)}][/dim] {escape(img_path.name)} ... ", end="")

        from src.processing.workers.captions.base import CaptionError

        try:
            desc_result = provider.describe(img_path)  # description + tags
            ocr_text = provider.extract_text(img_path)
        except CaptionError as e:
            results.append({"filename": img_path.name, "error": str(e)})
            console.print(f"[red]failed[/red] {escape(str(e))}")
            continue

        results.append({
            "filename": img_path.name,
            "description": desc_result.get("description", ""),
            "tags": desc_result.get("tags", []),
            "ocr": ocr_text,
        })
        console.print("[green]done[/green]")

    output_data = {
        "model_id": model_id,
        "vision_api_url": vision_url,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "image_count": len(results),
        "results": results,
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_json.dumps(output_data, indent=2, ensure_ascii=False) + "\n")
    console.print(f"\n[green]Wrote {escape(str(output))}[/green]")


# ---------------------------------------------------------------------------
# worker (continued)
# ---------------------------------------------------------------------------


# A file downloaded into a folder is named as before ADR-024 (`<stem>_proxy.jpg`): scripts look for it.
_SAVED_AS = {"lumiverb.preview": "proxy", "lumiverb.preview.thumbnail": "thumbnail"}


def _resolve_library_id(client: object, library_name: str) -> str:
    """Resolve library name to library_id. Exits with 1 if not found."""
    libraries = client.get("/v1/libraries").json()
    match = next((l for l in libraries if l.get("name") == library_name), None)
    if match is None:
        typer.echo(f"Library not found: {library_name}", err=True)
        raise typer.Exit(1)
    return match["library_id"]


def _resolve_library(client: object, library_name: str) -> dict:
    """Resolve library name to full library dict (library_id, name, root_path, ...). Exits with 1 if not found."""
    libraries = client.get("/v1/libraries").json()
    match = next((l for l in libraries if l.get("name") == library_name), None)
    if match is None:
        typer.echo(f"Library not found: {library_name}", err=True)
        raise typer.Exit(1)
    return match


def _resolve_asset_id(
    client: object,
    library_id: str,
    asset_id: str | None,
    path: str | None,
) -> str:
    """
    Resolve --asset-id or --path to a concrete asset_id.
    Exactly one of asset_id or path must be provided.
    Raises typer.Exit(1) with an error message if path is a directory,
    if neither is provided, or if both are provided.
    """
    if asset_id and path:
        console.print("[red]--asset-id and --path are mutually exclusive[/red]")
        raise typer.Exit(1)
    if not asset_id and not path:
        console.print("[red]One of --asset-id or --path is required[/red]")
        raise typer.Exit(1)
    if asset_id:
        return asset_id

    norm = normalize_path_prefix(path)
    if norm is None:
        console.print("[red]Invalid path[/red]")
        raise typer.Exit(1)

    if "." not in Path(norm).name:
        console.print(
            f"[red]Path '{escape(norm)}' looks like a directory. This command operates on a single asset. Use --path with a file path.[/red]"
        )
        raise typer.Exit(1)

    resp = client.get(
        "/v1/assets/by-path",
        params={"library_id": library_id, "rel_path": norm},
    )
    if resp.status_code == 404:
        console.print(f"[red]Asset not found: {escape(norm)}[/red]")
        raise typer.Exit(1)
    resp.raise_for_status()
    return resp.json()["asset_id"]


def _resolve_vision_config(
    client: LumiverbClient,
) -> tuple[str, str | None, str, str]:
    """The account's vision endpoint URL, key and model, chosen in Settings → AI
    (the one place they live), and where they came from. The key never comes
    back (keys are write-only: --api-key gives one).

    Returns (vision_api_url, vision_api_key, vision_model_id, source_label).
    """
    ctx = client.get("/v1/tenant/context").json()
    return (ctx.get("vision_api_url") or "", ctx.get("vision_api_key") or None,
            ctx.get("vision_model_id") or "", "account settings")



@app.command("download")
def download(
    library: Annotated[str, typer.Option("--library", "-l", help="Library name.")],
    asset_id: Annotated[
        str | None,
        typer.Option("--asset-id", help="Asset ID to download."),
    ] = None,
    path: Annotated[
        str | None,
        typer.Option("--path", "-p", help="Relative path to asset file within the library."),
    ] = None,
    size: Annotated[
        str,
        typer.Option("--size", "-s", help="Which file to download: preview or preview.thumbnail."),
    ] = "preview",
    output: Annotated[
        str | None,
        typer.Option(
            "--output",
            "-o",
            help="Output file path. Omit to stream to stdout (pipe only).",
        ),
    ] = None,
) -> None:
    """Download a proxy or thumbnail image for an asset.

    Output to a file with --output, or pipe to another command (e.g. | viu -).
    Writing binary to a terminal is not allowed.
    """
    import os
    import sys

    from src.producers.names import PREFIX, PREVIEW, THUMBNAIL, now_called, short

    # A file by its name, with or without lumiverb. (ADR-024); an old word is refused, saying the name.
    files = (PREVIEW, THUMBNAIL)
    name = next((n for n in (size, PREFIX + size) if n in files), None)
    if name is None:
        renamed = now_called(size, "file")
        console.print(f"[red]{escape(size)} is called {escape(short(renamed))} now: type that[/red]" if renamed in files
                      else "[red]--size must be one of: preview, preview.thumbnail[/red]")
        raise typer.Exit(1)

    # Guard: refuse to write binary to a TTY
    stdout_is_tty = sys.stdout.isatty()
    if output is None and stdout_is_tty:
        console.print(
            "[red]Refusing to write binary to terminal.[/red]\n"
            "Use [bold]--output <path>[/bold] to save to a file, "
            "or pipe to another command (e.g. [bold]| viu -[/bold])."
        )
        raise typer.Exit(1)

    client = LumiverbClient()
    library_id = _resolve_library_id(client, library)
    resolved_asset_id = _resolve_asset_id(client, library_id, asset_id, path)

    # Stream the response so we don't buffer the whole file in memory
    with client.stream(f"/v1/assets/{resolved_asset_id}/artifacts/{name}") as resp:
        if resp.status_code == 404:
            console.print(f"[red]No {escape(short(name))} available for asset {escape(resolved_asset_id)}[/red]")
            raise typer.Exit(1)

        resp.raise_for_status()

        if output:
            out_path = Path(output)

            # If output is a directory (existing or implied by trailing slash), derive filename.
            output_str = str(output)
            is_dir_hint = output_str.endswith(("/", "\\")) or out_path.is_dir()
            if is_dir_hint:
                # Ensure directory exists before deriving filename.
                out_dir = out_path
                out_dir.mkdir(parents=True, exist_ok=True)

                # derive filename from asset rel_path
                asset_resp = client.get(f"/v1/assets/{resolved_asset_id}").json()
                stem = Path(asset_resp["rel_path"]).stem
                out_path = out_dir / f"{stem}_{_SAVED_AS[name]}.jpg"  # named as before: scripts look for it
            else:
                out_path.parent.mkdir(parents=True, exist_ok=True)

            with open(out_path, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)
            console.print(f"Saved to {escape(str(out_path))}")
        else:
            # Pipe mode: stream bytes to stdout
            for chunk in resp.iter_bytes(chunk_size=65536):
                sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()


@app.command("scan")
def scan(
    library: Annotated[str, typer.Option("--library", "-l", help="Library name.")],
    path_prefix: Annotated[str | None, typer.Option("--path-prefix", "-p", help="Only scan files under this subdirectory.")] = None,
    force: Annotated[bool, typer.Option("--force", "-f", help="Re-scan unchanged files (re-generate proxy even if the content hash matches).")] = False,
    concurrency: Annotated[int, typer.Option("--concurrency", help="Number of parallel workers.")] = 4,
    media_type: Annotated[str, typer.Option("--media-type", help="Filter: image, video, or all.")] = "all",
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Show what would happen without making changes.")] = False,
    allow_moves: Annotated[bool, typer.Option("--allow-moves", help="Automatically apply detected file moves (update paths on server).")] = False,
    skip_moves: Annotated[bool, typer.Option("--skip-moves", help="Look for no moves: a file at a new path is a new clip, and nothing is archived (anything gone may be half a move), so a moved file's old clip stays until a scan without this.")] = False,
    allow_mass_delete: Annotated[bool, typer.Option("--allow-mass-delete", help="Archive missing files even when more than 50 clips and more than half of a library's clips are missing (the server asks first: normally skipped as a likely mount problem).")] = False,
    thorough: Annotated[bool, typer.Option("--thorough", help="Hash all existing files instead of the fast mtime+size check.")] = False,
    force_add: Annotated[bool, typer.Option("--force-add", help="Last resort: add the files you removed (trash, archive, deleted for good) as if you never had. A clip in the trash or archived comes back with everything it had when its file is unchanged; a file deleted for good comes back as a new clip. Use --path-prefix to bring back only what's under a folder.")] = False,
    explain: Annotated[bool, typer.Option("--explain", help="List every difference between the disk and Lumiverb: each media file on disk it doesn't show, and why, and each clip whose file isn't on disk. Changes nothing (a --dry-run).")] = False,
    include_trash: Annotated[bool, typer.Option("--include-trash", help="With --explain: list the files whose clips are in the trash too (otherwise only counted).")] = False,
) -> None:
    """Discover files, hash their content, extract EXIF, generate proxies, upload.

    Scan touches source files, generates 2048px proxies, and uploads them to
    the server. The rest (CLIP, vision, OCR, faces, ...) is the scheduler's;
    `lumiverb enrich` asks it to do a producer's work now. It says what it
    found and the server decides what's new, changed, moved and missing.

    By default, files whose mtime and size match the server are skipped
    without hashing (fast mode). Use --thorough to hash all files.
    Use --force to re-scan everything regardless of content hash.

    Files you removed (trashed, archived or deleted for good) stay out of
    scans while they're unchanged at the same path. --force-add brings them
    back: a last resort, best with --path-prefix and a --dry-run first.

    --explain lists every difference between the disk and Lumiverb, changing nothing.
    """
    try:
        from src.processing.scan import run_scan
    except ImportError as exc:  # a libvips too old to use (src/processing/libvips.py), or none
        console.print(f"[red]Can't scan on this machine: {escape(str(exc))}[/red]")
        raise typer.Exit(1) from None

    if allow_moves and skip_moves:
        console.print("[red]Cannot use both --allow-moves and --skip-moves[/red]")
        raise typer.Exit(1)

    if include_trash and not explain:
        console.print("[red]--include-trash goes with --explain: it lists the files whose clips are in the trash[/red]")
        raise typer.Exit(1)
    dry_run = dry_run or explain  # --explain changes nothing

    if media_type not in ("image", "video", "all"):
        console.print(f"[red]Invalid --media-type: {escape(media_type)}. Must be image, video, or all.[/red]")
        raise typer.Exit(1)

    if path_prefix:
        from src.shared.io_utils import UnsafeRelPathError, check_rel_path

        try:  # a folder inside the library: relative, no ".."
            check_rel_path(path_prefix.rstrip("/"))
        except UnsafeRelPathError:
            console.print(f"[red]Invalid --path-prefix: {escape(path_prefix)}. Give a folder inside the library "
                          "(relative, no '..').[/red]")
            raise typer.Exit(1) from None

    client = LumiverbClient()
    libraries = client.get("/v1/libraries").json()
    match = next((lib for lib in libraries if lib["name"] == library), None)
    if match is None:
        console.print(f"[red]Library not found: {escape(library)}[/red]")
        raise typer.Exit(1)

    stats = run_scan(
        client,
        match,
        concurrency=concurrency,
        path_prefix=path_prefix,
        force=force,
        media_type_filter=media_type,
        dry_run=dry_run,
        allow_moves=allow_moves,
        skip_moves=skip_moves,
        allow_mass_delete=allow_mass_delete,
        thorough=thorough,
        force_add=force_add,
        explain=explain,
        include_trash=include_trash,
        console=console,
    )

    if stats.root_unreachable:
        raise typer.Exit(1)

    if not dry_run:
        console.print(
            f"\nDone: {stats.new:,} new, "
            f"{stats.changed:,} changed, "
            f"{stats.unchanged:,} unchanged, "
            f"{stats.deleted:,} deleted, "
            f"{stats.moved:,} moved"
            + (f", {stats.restored:,} brought back" if stats.restored else "")
            + (f", {stats.cache_populated:,} cache populated" if stats.cache_populated else "")
            + (f", {stats.failed:,} failed" if stats.failed else "")
            + (f", {len(stats.went_away):,} deleted or moved meanwhile" if stats.went_away else "")
            + (f", {stats.settling:,} still being written" if stats.settling else "")
            + (f", {len(stats.unlisted):,} folder(s) couldn't be listed" if stats.unlisted else "")
        )

        # The scheduler makes the rest; this says how much is left.
        console.print(f"[dim]What's left: lumiverb producers --library {escape(library)}[/dim]")

        if stats.failed > 0:
            raise typer.Exit(1)


@app.command()
def search(
    library: Annotated[str, typer.Option("--library", "-l", help="Library name")],
    query: Annotated[str, typer.Option("--query", "-q", help="Search query")],
    output: Annotated[str, typer.Option("--output", "-o", help="Output format: table, json, text")] = "table",
    media_type: Annotated[str, typer.Option("--media-type", "-m", help="Filter by type: image, video, all")] = "all",
    limit: Annotated[int, typer.Option("--limit", help="Max results (0 = all)")] = 20,
) -> None:
    """Search assets and video scenes in a library by natural language query.

    Results come from GET /v1/query, ranked by relevance.
    """
    if output not in ("table", "json", "text"):
        console.print("[red]--output must be one of: table, json, text[/red]")
        raise typer.Exit(1)

    if media_type not in ("image", "video", "all"):
        console.print("[red]--media-type must be one of: image, video, all[/red]")
        raise typer.Exit(1)

    client = LumiverbClient()
    library_id = _resolve_library_id(client, library)

    filters = [f"library:{library_id}", f"query:{query}"]
    if media_type != "all":
        filters.append(f"media:{media_type}")

    max_page = 500  # /v1/query's limit cap
    hits: list[dict] = []
    source = "unknown"
    cursor: str | None = None
    while True:
        page_size = max_page if limit == 0 else min(max_page, limit - len(hits))
        params: dict = {"f": filters, "limit": page_size}
        if cursor:
            params["after"] = cursor
        resp = client.get("/v1/query", params=params)
        resp.raise_for_status()
        data = resp.json()
        source = data.get("search_source") or source
        hits.extend(data.get("items", []))
        cursor = data.get("next_cursor")
        if not cursor or (limit and len(hits) >= limit):
            break
    if limit:
        hits = hits[:limit]

    if not hits:
        console.print("No results.")
        return

    if output == "json":
        import sys as _sys
        _sys.stdout.write(_json.dumps(hits, indent=2))
        _sys.stdout.write("\n")

    elif output == "text":
        for hit in hits:
            console.print(escape(hit["rel_path"]))

    else:  # table (default)
        table = Table(show_header=True, show_lines=False)
        table.add_column("Type", style="dim", width=6)
        table.add_column("Path", style="cyan", no_wrap=False)
        table.add_column("Detail", no_wrap=False, max_width=40)
        table.add_column("Match", no_wrap=False, max_width=100)

        for hit in hits:
            ctx = hit.get("search_context") or {}
            snippet = ctx.get("snippet") or ""
            snippet_display = snippet[:100] + "…" if len(snippet) > 100 else snippet

            if ctx.get("hit_type") == "scene":
                start_s = (ctx.get("start_ms") or 0) // 1000
                end_s = (ctx.get("end_ms") or 0) // 1000
                detail = f"{start_s}s – {end_s}s"
                type_label = "[magenta]scene[/magenta]"
            else:
                detail = hit.get("camera_model") or hit.get("camera_make") or ""
                kind = "video" if hit.get("media_type") == "video" else "image"
                type_label = f"[blue]{kind}[/blue]"

            table.add_row(type_label, escape(hit["rel_path"]), escape(detail), escape(snippet_display))

        console.print(table)
        n = len(hits)
        console.print(f"[dim]{n} result(s) via {escape(source)}[/dim]")


# ---------------------------------------------------------------------------
# similar
# ---------------------------------------------------------------------------


@app.command()
def similar(
    library: Annotated[str | None, typer.Option(
        "--library", "-l", help="Library name. Without it, every library you can see.")] = None,
    asset_id: Annotated[str | None, typer.Option("--asset-id", help="Asset ID to find similar assets for.")] = None,
    path: Annotated[str | None, typer.Option("--path", "-p", help="Relative path to asset within the library.")] = None,
    image: Annotated[Path | None, typer.Option("--image", "-i", help="Path to a local image file to search by.")] = None,
    limit: Annotated[int, typer.Option("--limit", help="Max similar assets to return.")] = 20,
    offset: Annotated[int, typer.Option("--offset", help="Start offset for pagination.")] = 0,
    output: Annotated[str, typer.Option("--output", "-o", help="Output format: table, json, text")] = "table",
    from_ts: Annotated[float | None, typer.Option("--from-ts", help="Filter: minimum taken_at timestamp.")] = None,
    to_ts: Annotated[float | None, typer.Option("--to-ts", help="Filter: maximum taken_at timestamp.")] = None,
    asset_types: Annotated[str | None, typer.Option("--asset-types", help="Filter: image,video")] = None,
    camera_make: Annotated[list[str] | None, typer.Option("--camera-make", help="Filter by camera make.")] = None,
    camera_model: Annotated[list[str] | None, typer.Option("--camera-model", help="Filter by camera model.")] = None,
) -> None:
    """Find visually similar assets by vector similarity.

    Supply one of: --asset-id, --path (existing asset, in --library), or --image (local file).
    """
    if output not in ("table", "json", "text"):
        console.print("[red]--output must be one of: table, json, text[/red]")
        raise typer.Exit(1)

    sources = sum(1 for s in (asset_id, path, image) if s is not None)
    if sources == 0:
        console.print("[red]Provide one of: --asset-id, --path, or --image[/red]")
        raise typer.Exit(1)
    if sources > 1:
        console.print("[red]Provide only one of: --asset-id, --path, or --image[/red]")
        raise typer.Exit(1)
    if path is not None and library is None:
        console.print("[red]--path is a path in a library: name it with --library[/red]")
        raise typer.Exit(1)

    client = LumiverbClient()
    library_id = _resolve_library_id(client, library) if library is not None else None

    if image is not None:
        # Search by local image file
        _similar_by_image(
            client, library_id, image, limit, offset, output,
            from_ts, to_ts, asset_types, camera_make, camera_model,
        )
    else:
        # Search by existing asset
        _similar_by_asset(client, library_id, asset_id, path, limit, offset, output)


def _similar_by_asset(
    client: LumiverbClient,
    library_id: str | None,
    asset_id: str | None,
    path: str | None,
    limit: int,
    offset: int,
    output: str,
) -> None:
    if library_id is not None:
        asset_id = _resolve_asset_id(client, library_id=library_id, asset_id=asset_id, path=path)
    resp = client.get(
        "/v1/similar",
        params={"asset_id": asset_id, **_in_library(library_id), "limit": limit, "offset": offset},
    )
    data = resp.json()
    hits = data.get("hits", [])

    if not data.get("embedding_available", False) and not hits:
        console.print("No similar assets (source asset has no embeddings).")
        return
    if not hits:
        console.print("No similar assets.")
        return

    _print_similar_results(hits, data, output, len(hits), says_library=library_id is None)


def _in_library(library_id: str | None) -> dict[str, str]:
    """The library a search names; nothing for every library."""
    return {} if library_id is None else {"library_id": library_id}


def _similar_by_image(
    client: LumiverbClient,
    library_id: str | None,
    image_path: Path,
    limit: int,
    offset: int,
    output: str,
    from_ts: float | None,
    to_ts: float | None,
    asset_types: str | None,
    camera_make: list[str] | None,
    camera_model: list[str] | None,
) -> None:
    import base64
    import io

    from PIL import Image as PILImage

    pil_img = PILImage.open(image_path).convert("RGB")
    w, h = pil_img.size
    scale = 2048 / max(w, h)
    if scale < 1.0:
        pil_img = pil_img.resize((int(w * scale), int(h * scale)), PILImage.LANCZOS)

    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=85)
    image_b64 = base64.b64encode(buf.getvalue()).decode()

    cameras = None
    if camera_make or camera_model:
        makes = camera_make or []
        models = camera_model or []
        n = max(len(makes), len(models))
        cameras = [
            {"make": makes[i] if i < len(makes) else None, "model": models[i] if i < len(models) else None}
            for i in range(n)
            if (makes[i] if i < len(makes) else None) or (models[i] if i < len(models) else None)
        ]

    asset_types_list = None
    if asset_types:
        allowed = {"image", "video"}
        asset_types_list = [t.strip() for t in asset_types.split(",") if t.strip() in allowed] or None

    payload: dict = {**_in_library(library_id), "image_b64": image_b64, "limit": limit, "offset": offset}
    if from_ts is not None:
        payload["from_ts"] = from_ts
    if to_ts is not None:
        payload["to_ts"] = to_ts
    if asset_types_list:
        payload["asset_types"] = asset_types_list
    if cameras:
        payload["cameras"] = cameras

    resp = client.post("/v1/similar/search-by-image", json=payload)
    resp.raise_for_status()
    data = resp.json()
    hits = data.get("hits", [])
    total = data.get("total", 0)

    _print_similar_results(hits, data, output, total, says_library=library_id is None)


def _print_similar_results(hits: list, data: dict, output: str, total: int, *, says_library: bool) -> None:
    """What was found; with says_library (every library was looked in), each clip's library first."""
    if not hits:
        console.print("No similar assets.")
        return

    def where(hit: dict) -> str:
        path = hit.get("rel_path", "")
        return f"{hit.get('library_name', '')}: {path}" if says_library else path

    if output == "json":
        sys.stdout.write(_json.dumps(data, indent=2))
        sys.stdout.write("\n")
    elif output == "text":
        for hit in hits:
            console.print(escape(where(hit)))
    else:
        table = Table(show_header=True, show_lines=False)
        table.add_column("Path", style="cyan", no_wrap=False)
        table.add_column("Distance", justify="right", style="dim", width=10)
        table.add_column("Asset ID", style="dim", width=28)
        for hit in hits:
            table.add_row(escape(where(hit)), f"{hit.get('distance', 0.0):.4f}", escape(hit.get("asset_id", "")))
        console.print(table)
        console.print(f"[dim]{total:,} result(s)[/dim]")


def unreachable(exc: Exception) -> str:
    """What to say when the server can't be reached: where this CLI looked,
    and how to tell it where the server is."""
    import httpx

    from src.client.cli.config import _config_path

    url = load_config().api_url
    why = "connection refused" if isinstance(exc, httpx.ConnectError) and "refused" in str(exc).lower() \
        else (str(exc) or type(exc).__name__)
    said = f"Can't reach Lumiverb at {url} ({why})."
    if not _config_path().exists():
        said += " No server is set for this CLI yet, so it tried the default."
    return (said + " Set where it is with: lumiverb config set --api-url URL"
            " (a Mac's install: http://localhost:6464; lumiverb config show says what's set).")


def main() -> None:
    """Entry point for the lumiverb script."""
    import httpx

    try:
        app()
    except LumiverbAPIError:
        # Error message already printed to stderr by the client; just exit non-zero.
        sys.exit(1)
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    except httpx.TransportError as exc:  # no answer at all: not a server's error
        print(f"Error: {unreachable(exc)}", file=sys.stderr)
        sys.exit(1)


