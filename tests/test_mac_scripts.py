"""The scripts for the Mac Lumiverb is developed on: scripts/leftovers.py says what work left behind and deletes only
a folder that's named, unused and has nothing saved nowhere else; scripts/update_mac.py keeps one version to go back
to."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import leftovers  # noqa: E402
import update_mac  # noqa: E402

pytestmark = pytest.mark.fast


def git(folder: Path, *command: str) -> None:
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *command], check=True, capture_output=True)


@pytest.fixture
def root(tmp_path) -> Path:
    (tmp_path / "s" / "123" / "scratchpad").mkdir(parents=True)
    return tmp_path / "s"


@pytest.fixture
def copy(root, tmp_path) -> Path:
    """A session's clone, everything in it pushed."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    (origin / "a.txt").write_text("a")
    git(origin, "add", ".")
    git(origin, "commit", "-qm", "one")
    copy = root / "123" / "scratchpad" / "trial" / "repo"
    subprocess.run(["git", "clone", "-q", str(origin), str(copy)], check=True, capture_output=True)
    return copy


# ---------------------------------------------------------------------------
# leftovers.py --remove
# ---------------------------------------------------------------------------


def test_a_folder_with_everything_pushed_and_no_one_using_it_can_go(root, copy):
    trial = copy.parent
    assert leftovers.why_not(trial, root, []) == []
    program = trial / "program"
    program.mkdir()
    (program / "x").write_text("x")
    program.chmod(0o500)  # an installed plug-in's
    leftovers.remove(trial)
    assert not trial.exists() and root.exists()


@pytest.mark.parametrize("what", ["changed", "new", "stashed", "committed", "on another branch", "tagged", "orphaned"])
def test_work_saved_nowhere_else_keeps_the_folder(root, copy, what):
    (copy / ("b.txt" if what == "new" else "a.txt")).write_text("mine")
    if what == "stashed":
        git(copy, "stash")
    if what in ("on another branch", "tagged"):
        git(copy, "checkout", "-qb", "other")
    if what in ("committed", "on another branch", "tagged", "orphaned"):
        git(copy, "commit", "-qam", "two")
    if what == "tagged":
        git(copy, "tag", "kept")
    if what in ("on another branch", "tagged"):
        git(copy, "checkout", "-q", "main")
    if what == "tagged":
        git(copy, "branch", "-qD", "other")
    if what == "orphaned":  # a branch with no commit yet, the others' still there
        git(copy, "checkout", "-q", "--orphan", "blank")
        git(copy, "rm", "-rqf", ".")
    reasons = leftovers.why_not(copy.parent, root, [])
    assert len(reasons) == 1 and str(copy) in reasons[0]


def test_so_do_files_git_ignores_until_told(root, copy):
    (copy / ".git" / "info" / "exclude").write_text(".env\ndata/\n__pycache__/\nnode_modules/\n")
    for made in ("__pycache__/a.pyc", "web/node_modules/b/index.js"):
        (copy / made).parent.mkdir(parents=True)
        (copy / made).write_text("x")
    assert leftovers.why_not(copy.parent, root, []) == [], "made again"
    (copy / ".env").write_text("x")
    (copy / "data").mkdir()
    (copy / "data" / "x.db").write_text("x")
    (reason,) = leftovers.why_not(copy.parent, root, [])
    assert reason.endswith(": .env, data/")
    assert leftovers.why_not(copy.parent, root, [], ignored_too=True) == []


def test_so_do_a_bare_repository_and_one_inside_a_package(root, copy):
    trial = copy.parent
    subprocess.run(["git", "clone", "-q", "--bare", str(copy), str(trial / "bare.git")], check=True, capture_output=True)
    (reason,) = leftovers.why_not(trial, root, [])
    assert "bare.git: 1 commits on no remote" in reason
    (trial / "bare.git").rename(trial / "bare")
    linked = trial / "web" / "node_modules" / "linked"
    subprocess.run(["git", "init", "-q", str(linked)], check=True, capture_output=True)
    (linked / "mine.js").write_text("x")
    assert any("linked: 1 changed" in r for r in leftovers.why_not(trial, root, []))


@pytest.mark.parametrize("relative", [False, True])
def test_so_does_a_repository_whose_worktrees_are_elsewhere(root, copy, relative):
    elsewhere = root / "123" / "scratchpad" / "worktree"
    git(copy, "worktree", "add", "-q", str(elsewhere), "--detach")
    if relative:  # as git writes it with worktree.useRelativePaths
        gitdir = copy / ".git" / "worktrees" / "worktree" / "gitdir"
        gitdir.write_text(os.path.relpath(elsewhere / ".git", gitdir.parent) + "\n")
    assert "1 worktrees elsewhere" in leftovers.why_not(copy.parent, root, [])[0]
    assert leftovers.why_not(elsewhere, root, []) == [], "the worktree itself can go"


def test_a_repository_that_cant_be_read_keeps_it(root, copy):
    (copy / ".git" / "HEAD").write_text("?")
    assert "couldn't be read" in leftovers.why_not(copy.parent, root, [])[0]


@pytest.mark.parametrize("program", [
    leftovers.Program(7, 1, "python serve.py", ("{trial}/data/x.db",)),
    leftovers.Program(7, 1, "{trial}/venv/bin/python serve.py", ()),
    leftovers.Program(7, 1, "zsh", ("{trial}",)),
])
def test_a_program_using_it_keeps_it(root, copy, program):
    trial = str(copy.parent)
    program = program._replace(command=program.command.format(trial=trial),
                               open=tuple(f.format(trial=trial) for f in program.open))
    assert leftovers.why_not(copy.parent, root, [program]) == [f"in use by 7 {program.command[:80]}"]
    assert leftovers.why_not(copy.parent, root, [program._replace(command="zsh", open=(trial + "-2/x",))]) == []


def test_only_a_folder_inside_a_sessions_can_go(root, tmp_path):
    outside = tmp_path / "photos"
    outside.mkdir()
    link = root / "123" / "scratchpad" / "link"
    link.symlink_to(outside)
    for folder in (outside, root, root / "123", root / "123/scratchpad", root / "123" / ".." / ".." / "photos", link, root / "123/scratchpad/none"):
        assert leftovers.why_not(folder, root, []), folder


@pytest.mark.parametrize("silent", ["lsof", "ps"])
def test_nothing_goes_when_macos_doesnt_say_whats_in_use(root, copy, monkeypatch, silent):
    monkeypatch.setattr(leftovers, "scratch_root", lambda: root)
    monkeypatch.setattr(leftovers, "run", lambda *command: "" if command[0] == silent else "p7\nn/x\n")
    with pytest.raises(RuntimeError, match=silent):
        leftovers.main(["--remove", str(copy.parent)])
    assert copy.exists()


def test_it_looks_before_deleting(root, copy, monkeypatch, capsys):
    monkeypatch.setattr(leftovers, "scratch_root", lambda: root)
    monkeypatch.setattr(leftovers, "programs", lambda: [])
    (copy / "b.txt").write_text("mine")
    assert leftovers.main(["--remove", str(copy.parent)]) == 1 and copy.exists()
    assert "1 changed or new files" in capsys.readouterr().out
    (copy / "b.txt").unlink()
    assert leftovers.main(["--remove", str(copy.parent)]) == 0 and not copy.parent.exists()


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def test_sizes_count_a_file_once_and_only_its_own_blocks(tmp_path):
    (tmp_path / "a").write_bytes(os.urandom(2**20))
    os.link(tmp_path / "a", tmp_path / "again")
    assert 2**20 <= leftovers.size(tmp_path) < 1.2 * 2**20
    if sys.platform == "darwin":
        subprocess.run(["cp", "-c", str(tmp_path / "a"), str(tmp_path / "copy")], check=True)
        assert leftovers.size(tmp_path) < 0.2 * 2**20, "shared with its copy: deleting either gives nothing back"


def test_what_is_past_the_usual_is_marked(root, tmp_path, monkeypatch):
    cellar = tmp_path / "cellar"
    for version in ("0.1.1", "0.1.2"):
        (cellar / version).mkdir(parents=True)
    assert [line.past for line in leftovers.version_lines(cellar)] == [False]
    (cellar / "0.1.3").mkdir()
    assert [line.past for line in leftovers.version_lines(cellar)] == [True]

    mine = leftovers.Program(7, 1, "python -m http.server", (f"{root}/123/scratchpad/page",))
    kept = [mine._replace(parent=50), mine._replace(command="/System/Library/x"), mine._replace(open=("/tmp",))]
    assert [line.past for line in leftovers.program_lines(root, kept)] == [False]
    assert [line.past for line in leftovers.program_lines(root, [*kept, mine])] == [True, False]

    assert [line.past for line in leftovers.face_lines(tmp_path)] == [False]
    monkeypatch.setattr(leftovers.faces, "left_behind", lambda folder: [cellar])
    assert [line.past for line in leftovers.face_lines(tmp_path)] == [True]


def test_dockers_unused_volumes(monkeypatch):
    said = json.dumps({
        "Volumes": [{"Name": "a" * 64, "Links": "0", "Size": "1.5GB"}, {"Name": "b" * 64, "Links": "1", "Size": "9GB"},
                    {"Name": "old_data", "Links": "0", "Size": "587.8MB"}],
        "Containers": [{"Names": "done", "State": "exited"}, {"Names": "busy", "State": "running"}]})
    monkeypatch.setattr(leftovers, "run", lambda *command: said)
    text = "\n".join(line.text for line in leftovers.docker_lines())
    assert "1, 1.4 GB" in text and "old_data 587.8MB" in text and "done" in text and "busy" not in text
    monkeypatch.setattr(leftovers, "run", lambda *command: "")
    assert "not running" in leftovers.docker_lines()[0].text


# ---------------------------------------------------------------------------
# update_mac.py
# ---------------------------------------------------------------------------


def test_the_current_version_and_the_one_before_stay_and_any_in_use():
    versions = ["0.1.99", "0.1.211", "0.1.212", "0.1.213"]
    assert update_mac.to_delete(versions, "0.1.213", "0.1.212", lambda v: False) == ["0.1.99", "0.1.211"]
    assert update_mac.to_delete(versions, "0.1.213", "0.1.212", lambda v: v == "0.1.99") == ["0.1.211"]
    assert update_mac.to_delete(versions, "0.1.212", "0.1.212", lambda v: False) == ["0.1.99"], "gone back: the newer one stays"
    assert update_mac.to_delete(versions, "0.1.213", "0.1.211", lambda v: False) == ["0.1.99"], "0.1.212 never ran"
    assert update_mac.to_delete(["0.1.213"], "0.1.213", "0.1.213", lambda v: False) == []


@pytest.fixture
def brew(tmp_path, monkeypatch) -> Path:
    """Homebrew's folders on a Mac with four versions, 0.1.213 the one that's linked and running."""
    brew = tmp_path / "homebrew"
    for version in ("0.1.99", "0.1.211", "0.1.212", "0.1.213"):
        (brew / "Cellar/lumiverb" / version / "libexec").mkdir(parents=True)
        file = brew / "cache/downloads" / f"{'a' * 64}--lumiverb-{version}.tar.gz"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("x")
        (brew / "cache" / f"lumiverb--{version}.tar.gz").symlink_to(f"downloads/{file.name}")
    (brew / "opt").mkdir()
    (brew / "opt/lumiverb").symlink_to("../Cellar/lumiverb/0.1.213")
    (brew / "bin").mkdir()
    (brew / "bin/brew").write_text(f'#!/bin/sh\n[ "$1" = --cache ] && echo "{brew}/cache" && exit\n'
                                   f'echo "$@ $HOMEBREW_NO_CLEANUP_FORMULAE$HOMEBREW_NO_INSTALL_CLEANUP" >> "{brew}/said"\n')
    (brew / "bin/brew").chmod(0o700)
    tap = brew / update_mac.TAP
    tap.mkdir(parents=True)
    monkeypatch.setattr(update_mac, "healthy", lambda: True)
    monkeypatch.setattr(update_mac, "server", lambda: {7})
    monkeypatch.setattr(leftovers, "programs", lambda: [_from(brew, "0.1.213", 7)])
    monkeypatch.setattr(leftovers, "report", lambda brew: [])
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: real(["true"] if command[0] == "git" else command, **kw))
    return brew


def _from(brew: Path, version: str, pid: int) -> leftovers.Program:
    return leftovers.Program(pid, 1, "python", (f"{brew}/Cellar/lumiverb/{version}/libexec/x.so",))


def test_an_update_leaves_two_versions_and_their_downloads(brew):
    assert update_mac.main([], brew) == 0
    assert (brew / "said").read_text() == "upgrade lumiverb lumiverb\n", "only Lumiverb's versions are kept from Homebrew"
    assert update_mac.installed(brew) == ["0.1.212", "0.1.213"]
    assert sorted(update_mac.cached_versions(brew / "cache")) == ["0.1.212", "0.1.213"]
    assert len(list((brew / "cache/downloads").iterdir())) == 2


def test_a_dry_run_changes_nothing(brew, capsys):
    assert update_mac.main(["--dry-run"], brew) == 0
    assert "Would delete: 0.1.99, 0.1.211, and 2 old downloads" in capsys.readouterr().out
    assert len(update_mac.installed(brew)) == 4 and not (brew / "said").exists()


def test_nothing_is_deleted_until_the_server_runs_the_new_version(brew, monkeypatch, capsys):
    monkeypatch.setattr(leftovers, "programs", lambda: [_from(brew, "0.1.212", 7), _from(brew, "0.1.213", 8)])
    assert update_mac.main(["--wait", "0"], brew) == 1
    assert "isn't running 0.1.213 yet" in capsys.readouterr().out and len(update_mac.installed(brew)) == 4


def test_a_version_another_program_runs_from_stays(brew, monkeypatch):
    monkeypatch.setattr(leftovers, "programs", lambda: [_from(brew, "0.1.213", 7), _from(brew, "0.1.99", 8)])
    assert update_mac.main([], brew) == 0
    assert update_mac.installed(brew) == ["0.1.99", "0.1.212", "0.1.213"]


def test_or_was_started_from(brew, monkeypatch):
    started = leftovers.Program(8, 1, f"sh {brew}/Cellar/lumiverb/0.1.211/bin/lumiverb scan", ())
    monkeypatch.setattr(leftovers, "programs", lambda: [_from(brew, "0.1.213", 7), started])
    assert update_mac.main([], brew) == 0
    assert update_mac.installed(brew) == ["0.1.211", "0.1.212", "0.1.213"]
