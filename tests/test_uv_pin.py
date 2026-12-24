"""Lumiverb's own uv for Linux installs (scripts/uv_pin.py): the pin and its two sha256 agree, the monthly check fails
on a newer release out more than two weeks or a sum that isn't the release's, and a bump writes nothing unless both
downloads are the ones the release lists and attested as built by uv's release workflow. Nothing here goes online:
GitHub and gh are stand-ins."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import re
import sys
import urllib.error
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("uv_pin", REPO / "scripts" / "uv_pin.py")
uv_pin = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = uv_pin
spec.loader.exec_module(uv_pin)

PIN = "0.13.17"
X86, ARM = (uv_pin.file_name(target) for target in uv_pin.TARGETS)
FILES = {X86: b"x86_64 uv", ARM: b"aarch64 uv"}  # what each download holds here
SHA = {name: hashlib.sha256(body).hexdigest() for name, body in FILES.items()}
SUMS = f"{SHA[X86]}  {PIN}/{X86}\n{SHA[ARM]}  {PIN}/{ARM}\n"
# 0.14.0 out six days, 0.13.17 seven.
NOW = dt.datetime(2026, 12, 23, 12, tzinfo=dt.UTC)
RELEASES = (("0.14.0", "2026-12-17"), (PIN, "2026-12-16"), ("0.13.16", "2026-12-16"), ("0.13.15", "2026-12-12"))
COMMIT = "d5cdcc6f2ac75ce6eeb897bfa179389fd42a7dbe"  # what uv's tag 0.13.17 is, and what its files' attestation says
TAG = "1" * 40  # an annotated tag's own object


def _github(releases=RELEASES, extra=(), sums: dict[str, str] | None = None, listed_name: str | None = None,
            tag: object = None):
    """uv's releases on GitHub, as fetch() would get them: the API's list, each tag (`tag`: what a tag's ref says,
    by default the commit COMMIT), each download and its .sha256 (every version's files the same here). asked records
    each url."""
    asked: list[str] = []
    listing = [{"tag_name": v, "published_at": f"{day}T12:00:00Z", "draft": False, "prerelease": False}
               for v, day in releases] + list(extra)

    def fetch(url: str) -> bytes:
        asked.append(url)
        if url == uv_pin.RELEASES:
            return json.dumps(listing).encode()
        if re.fullmatch(re.escape(uv_pin.GIT) + r"/ref/tags/[0-9.]+", url):
            return json.dumps({"object": {"type": "commit", "sha": COMMIT}} if tag is None else tag).encode()
        if url == f"{uv_pin.GIT}/tags/{TAG}":
            return json.dumps({"object": {"type": "commit", "sha": COMMIT}}).encode()
        match = re.fullmatch(re.escape(uv_pin.DOWNLOAD) + r"/([0-9.]+)/(uv-[a-z0-9_-]+\.tar\.gz)(\.sha256)?", url)
        if not match or match[2] not in FILES:
            raise OSError(f"no such page: {url}")
        if match[3]:
            return f"{(sums or SHA)[match[2]]}  {listed_name or match[2]}\n".encode()
        return FILES[match[2]]
    return fetch, asked


def _repo(tmp_path: Path, pin: str = PIN + "\n", sums: str = SUMS) -> tuple[Path, Path]:
    pin_file, sums_file = tmp_path / "uv-version", tmp_path / "uv-sha256.txt"
    pin_file.write_text(pin)
    sums_file.write_text(sums)
    return pin_file, sums_file


def _check(tmp_path: Path, now: dt.datetime = NOW, **github) -> tuple[list[str], list[str]]:
    fetch, _ = _github(**github)
    pin_file, sums_file = _repo(tmp_path)
    return uv_pin.check(fetch, now, pin_file, sums_file)


def test_the_committed_pin_and_its_sums_go_together():
    pin = uv_pin.read_pin()
    lines = uv_pin.SUMS_FILE.read_text().splitlines()
    assert [line.split("  ")[1] for line in lines] == [f"{pin}/{X86}", f"{pin}/{ARM}"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", line.split("  ")[0]) for line in lines)
    sums = dict(zip(uv_pin.TARGETS, (line[:64] for line in lines), strict=True))
    assert uv_pin.SUMS_FILE.read_bytes() == uv_pin.sums_text(pin, sums).encode()


def test_the_installer_reads_the_pin_the_same_way():
    # install-uv.sh reads it as root: it may take nothing the check would refuse, nor refuse what it takes.
    text = (REPO / "scripts" / "install-uv.sh").read_text()
    assert f'[[ "$PIN" =~ ^{uv_pin.VERSION.pattern}$ ]]' in text
    assert 'TARGET=x86_64-unknown-linux-gnu' in text and 'TARGET=aarch64-unknown-linux-gnu' in text
    assert f'RELEASES="{uv_pin.DOWNLOAD}"' in text
    assert '"${name:-}" == "${PIN}/${FILE}"' in text  # sums_text's lines


def test_the_pin_is_read_as_install_uv_reads_it(tmp_path):
    # $(...) drops every newline at the end: so does the check, so neither takes what the other refuses (Gemini).
    for text in ("0.13.17", "0.13.17\n", "0.13.17\n\n"):
        (tmp_path / "uv-version").write_text(text)
        assert uv_pin.read_pin(tmp_path / "uv-version") == "0.13.17"
    for text in ("0.13.17\n ", " 0.13.17", "0.13.17\r\n"):
        (tmp_path / "uv-version").write_text(text)
        with pytest.raises(uv_pin.PinError):
            uv_pin.read_pin(tmp_path / "uv-version")


@pytest.mark.parametrize("text", ["0.13", "00.13.17", "0.13.017", "v0.13.17", "0.13.17 ", "0.13.17\nx",
                                  "1.1." + "1" * 70, "", "latest"])
def test_a_pin_that_isnt_a_version_alone_is_refused(text):
    with pytest.raises(uv_pin.PinError):
        uv_pin.parse_version(text)


def test_a_current_pin_passes(tmp_path):
    good, bad = _check(tmp_path)
    assert bad == []
    assert good == [f"scripts/uv-sha256.txt is what uv's release lists for {PIN}",
                    f"No release newer than {PIN} has been out two weeks (the newest is 0.14.0)"]


def test_the_newest_pin_passes_without_naming_a_newer(tmp_path):
    good, bad = _check(tmp_path, releases=((PIN, "2026-10-01"), ("0.13.16", "2026-09-01")))
    assert bad == [] and good[-1] == f"No release newer than {PIN} has been out two weeks"


@pytest.mark.parametrize(("now", "due"), [
    (dt.datetime(2026, 12, 31, 12, tzinfo=dt.UTC), False),  # 0.14.0 out two weeks to the second
    (dt.datetime(2026, 12, 31, 12, 0, 1, tzinfo=dt.UTC), True),
    (dt.datetime(2027, 2, 1, tzinfo=dt.UTC), True)])
def test_a_newer_release_out_more_than_two_weeks_fails_and_says_what_to_bump_to(tmp_path, now, due):
    _, bad = _check(tmp_path, now)
    assert bad == (["uv 0.14.0 has been out since 2026-12-17, more than two weeks: scripts/uv_pin.py bump 0.14.0"]
                   if due else [])


def test_the_bump_it_names_is_the_newest_release_out_a_week(tmp_path):
    # 0.14.2 is a day old, 0.14.1 a week to the second: past a new release's first fixes.
    releases = (("0.14.2", "2026-12-22"), ("0.14.1", "2026-12-16"), ("0.14.0", "2026-12-01"), (PIN, "2026-11-20"))
    _, bad = _check(tmp_path, releases=releases)
    assert bad == ["uv 0.14.0 has been out since 2026-12-01, more than two weeks: scripts/uv_pin.py bump 0.14.1"]


def test_what_isnt_a_release_doesnt_count(tmp_path):
    # A draft or a prerelease, however old, isn't one to move to; nor is what isn't a version.
    old = "2026-01-01T00:00:00Z"
    extra = [{"tag_name": "0.15.0", "published_at": old, "draft": True},
             {"tag_name": "0.16.0", "published_at": old, "prerelease": True},
             {"tag_name": "v1.0", "published_at": old}, {"tag_name": "1.0.0", "published_at": "yesterday"},
             {"tag_name": "1.1.0", "published_at": "2026-01-01T00:00:00"}]  # no time zone: not compared, no crash
    good, bad = _check(tmp_path, extra=extra)
    assert bad == [] and "(the newest is 0.14.0)" in good[-1]


@pytest.mark.parametrize("releases", [(), (("0.14.0", "2026-12-17"),), (("0.13.16", "2026-12-16"),)])
def test_a_list_of_releases_without_the_pin_fails_the_check(tmp_path, releases):
    # Not "nothing newer": an empty list, or one whose form changed, says nothing. A pin past the newest 100 is far
    # behind.
    _, bad = _check(tmp_path, releases=releases)
    assert len(bad) == 1 and bad[0].startswith(f"uv {PIN} isn't among the newest releases GitHub lists for uv: ")


def test_a_sum_that_isnt_the_releases_fails(tmp_path):
    # A typo in one would pass every other check, until an install's download stopped at it.
    fetch, _ = _github()
    pin_file, sums_file = _repo(tmp_path, sums=SUMS.replace(SHA[ARM], SHA[ARM][:-1] + "0"))
    _, bad = uv_pin.check(fetch, NOW, pin_file, sums_file)
    assert bad == [f"scripts/uv-sha256.txt isn't what uv's release lists for {PIN}: "
                   f"scripts/uv_pin.py bump {PIN} writes it"]


def test_a_sums_file_with_windows_line_ends_fails(tmp_path):
    # install-uv.sh's read leaves the \r on the file's name, so it finds no sha256 for it: the check mustn't pass it
    # (Claude, Gemini).
    fetch, _ = _github()
    pin_file, sums_file = _repo(tmp_path)
    sums_file.write_bytes(SUMS.replace("\n", "\r\n").encode())
    _, bad = uv_pin.check(fetch, NOW, pin_file, sums_file)
    assert bad == [f"scripts/uv-sha256.txt isn't what uv's release lists for {PIN}: "
                   f"scripts/uv_pin.py bump {PIN} writes it"]


def test_a_sha256_file_that_names_another_file_is_refused(tmp_path):
    fetch, _ = _github(listed_name="uv-x86_64-apple-darwin.tar.gz")
    pin_file, sums_file = _repo(tmp_path)
    with pytest.raises(uv_pin.PinError, match=f"uv {PIN}'s {X86}.sha256 isn't a sha256 and that file's name"):
        uv_pin.check(fetch, NOW, pin_file, sums_file)


def _verify(tmp_path: Path, refuse: str = ""):
    """A stand-in for attested(): who built each file it's given, or a refusal for the one named. seen records each
    file and the commit it was asked to have been built from."""
    seen: list[tuple[str, bytes, str]] = []

    def verify(path: Path, commit: str) -> str:
        seen.append((path.name, path.read_bytes(), commit))
        if path.name == refuse:
            raise uv_pin.PinError(f"{path.name} isn't attested as built by {uv_pin.SIGNER}:\nno attestation")
        return f"https://github.com/{uv_pin.SIGNER}@refs/heads/main"
    return verify, seen


def test_a_bump_attested_and_listed_writes_the_pin_and_its_sums(tmp_path):
    fetch, asked = _github()
    pin_file, sums_file = _repo(tmp_path, pin="0.7.12\n", sums="old\n")
    verify, seen = _verify(tmp_path)
    old, built_by = uv_pin.bump(PIN, fetch, verify, pin_file, sums_file)
    assert old == "0.7.12" and pin_file.read_text() == PIN + "\n" and sums_file.read_text() == SUMS
    assert seen == [(X86, FILES[X86], COMMIT), (ARM, FILES[ARM], COMMIT)], \
        "each file as downloaded, checked against its tag's commit before anything is written"
    assert built_by == [f"{name}: https://github.com/{uv_pin.SIGNER}@refs/heads/main" for name in (X86, ARM)]
    assert asked == [f"{uv_pin.GIT}/ref/tags/{PIN}"] + [
        f"{uv_pin.DOWNLOAD}/{PIN}/{name}{end}" for name in (X86, ARM) for end in ("", ".sha256")]


def test_a_bump_follows_an_annotated_tag_to_its_commit(tmp_path):
    fetch, asked = _github(tag={"object": {"type": "tag", "sha": TAG}})
    pin_file, sums_file = _repo(tmp_path, pin="0.7.12\n", sums="old\n")
    verify, seen = _verify(tmp_path)
    uv_pin.bump(PIN, fetch, verify, pin_file, sums_file)
    assert asked[:2] == [f"{uv_pin.GIT}/ref/tags/{PIN}", f"{uv_pin.GIT}/tags/{TAG}"]
    assert {commit for _, _, commit in seen} == {COMMIT}


@pytest.mark.parametrize("tag", [
    {"object": {"type": "tree", "sha": COMMIT}}, {"object": {"type": "commit", "sha": "abc"}},
    {"object": {"type": "commit"}}, {"object": None}, [], "nothing",
    {"object": {"type": "tag", "sha": "2" * 40}},  # a tag that names a tag GitHub doesn't have
], ids=["tree", "short-sha", "no-sha", "no-object", "list", "string", "dangling"])
def test_a_bump_whose_tag_names_no_commit_fetches_and_writes_nothing(tmp_path, tag):
    fetch, asked = _github(tag=tag)
    pin_file, sums_file = _repo(tmp_path)
    verify, seen = _verify(tmp_path)
    with pytest.raises((uv_pin.PinError, OSError)):
        uv_pin.bump("0.14.0", fetch, verify, pin_file, sums_file)
    assert (pin_file.read_text(), sums_file.read_text()) == (PIN + "\n", SUMS)
    assert seen == [] and not [url for url in asked if url.startswith(uv_pin.DOWNLOAD)]


def test_tag_commit_gives_up_on_tags_that_name_tags_without_end():
    def fetch(url: str) -> bytes:
        return json.dumps({"object": {"type": "tag", "sha": TAG}}).encode()
    with pytest.raises(uv_pin.PinError, match="GitHub didn't say which commit uv's tag 0.14.0 is"):
        uv_pin.tag_commit("0.14.0", fetch)


def test_a_bump_whose_download_isnt_the_one_its_release_lists_writes_nothing(tmp_path):
    fetch, _ = _github(sums={X86: SHA[X86], ARM: "0" * 64})
    pin_file, sums_file = _repo(tmp_path)
    verify, _ = _verify(tmp_path)
    with pytest.raises(uv_pin.PinError, match=f"uv 0.14.0's {ARM} isn't the one its release lists"):
        uv_pin.bump("0.14.0", fetch, verify, pin_file, sums_file)
    assert (pin_file.read_text(), sums_file.read_text()) == (PIN + "\n", SUMS)


@pytest.mark.parametrize("refuse", [X86, ARM])
def test_a_bump_without_an_attestation_writes_nothing(tmp_path, refuse):
    fetch, _ = _github()
    pin_file, sums_file = _repo(tmp_path)
    verify, _ = _verify(tmp_path, refuse=refuse)
    with pytest.raises(uv_pin.PinError, match="isn't attested as built by"):
        uv_pin.bump("0.14.0", fetch, verify, pin_file, sums_file)
    assert (pin_file.read_text(), sums_file.read_text()) == (PIN + "\n", SUMS)


def test_a_bump_needs_a_version(tmp_path):
    fetch, asked = _github()
    pin_file, sums_file = _repo(tmp_path)
    verify, seen = _verify(tmp_path)
    with pytest.raises(uv_pin.PinError, match="Not a uv version"):
        uv_pin.bump("latest", fetch, verify, pin_file, sums_file)
    assert asked == [] and seen == [], "nothing is fetched for what isn't a version"


def _gh(tmp_path: Path, answer: int, says: str) -> str:
    gh = tmp_path / "gh"
    gh.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{tmp_path}/gh-args"\ncat <<\'EOF\'\n{says}\nEOF\n'
                  f'[ {answer} -eq 0 ] || echo "no matching attestation" >&2\nexit {answer}\n')
    gh.chmod(0o755)
    return str(gh)


def _attestation(*signers: str, sources: tuple[str, ...] = (), names: dict[str, str] | None = None) -> str:
    """gh's answer: one attestation per signer, each built from COMMIT unless `sources` says otherwise, each naming
    the release's files by their sha256 (`names`: which name each file's sha256 is given, by default its own)."""
    names = names if names is not None else {X86: X86, ARM: ARM}
    subjects = [{"name": "dist-manifest.json", "digest": {"sha256": "d" * 64}}] + [
        {"name": named, "digest": {"sha256": SHA[file]}} for file, named in names.items()]
    sources = sources or (COMMIT,) * len(signers)
    return json.dumps([{"verificationResult": {
        "signature": {"certificate": {"buildSignerURI": s, "sourceRepositoryDigest": source}},
        "statement": {"subject": subjects}}} for s, source in zip(signers, sources, strict=True)])


def _download(tmp_path: Path, name: str = X86) -> Path:
    """The file attested() is asked about, as bump downloaded it."""
    (tmp_path / name).write_bytes(FILES[name])
    return tmp_path / name


def test_attested_asks_gh_for_uvs_release_workflow_on_githubs_machines(tmp_path):
    # Its releases are built from main, given the tag (each of 0.13.17's files: release.yml@refs/heads/main).
    signer = "https://github.com/astral-sh/uv/.github/workflows/release.yml@refs/heads/main"
    gh = _gh(tmp_path, 0, _attestation(signer, signer))
    assert uv_pin.attested(_download(tmp_path), COMMIT, gh) == signer
    assert (tmp_path / "gh-args").read_text().splitlines() == [
        "attestation", "verify", str(tmp_path / X86), "--repo", "astral-sh/uv", "--signer-workflow",
        "astral-sh/uv/.github/workflows/release.yml", "--source-ref", "refs/heads/main", "--deny-self-hosted-runners",
        "--format", "json"]


NOT_SAID = f"gh didn't say {uv_pin.BUILT_BY} built"
BUILT_FROM = f"gh didn't say {X86} was built from {COMMIT}, the commit its version's tag is"
NOT_NAMED = f"gh's attestation doesn't name this file {X86}"


@pytest.mark.parametrize(("answer", "says", "error"), [
    (1, "", "isn't attested as built by astral-sh/uv/.github/workflows/release.yml:\nno matching attestation"),
    (0, "not json", NOT_SAID),
    (0, "[]", NOT_SAID),
    (0, _attestation("https://github.com/a/b/.github/workflows/x.yml@x", "https://github.com/c/d/y.yml@y"), NOT_SAID),
    # uv's workflow, but not from main (a branch's run): gh would refuse it too, given --source-ref.
    (0, _attestation("https://github.com/astral-sh/uv/.github/workflows/release.yml@refs/heads/try"), NOT_SAID),
    (0, _attestation(uv_pin.BUILT_BY, "https://github.com/astral-sh/uv/.github/workflows/release.yml@refs/tags/x"),
     NOT_SAID),
    (0, json.dumps([{"verificationResult": {}}]), NOT_SAID),
    # uv's workflow on main, but built from another commit: another version's file under this one's name (Gemini).
    (0, _attestation(uv_pin.BUILT_BY, sources=("2" * 40,)), BUILT_FROM),
    (0, _attestation(uv_pin.BUILT_BY, uv_pin.BUILT_BY, sources=(COMMIT, "2" * 40)), BUILT_FROM),
    (0, json.dumps([{"verificationResult": {"signature": {"certificate": {"buildSignerURI": uv_pin.BUILT_BY}}}}]),
     NOT_SAID),
    # The other machine's file, from the same commit, served under this one's name: its sha256 is named ARM (Gemini).
    (0, _attestation(uv_pin.BUILT_BY, names={X86: ARM, ARM: X86}), NOT_NAMED),
    (0, _attestation(uv_pin.BUILT_BY, names={ARM: ARM}), NOT_NAMED),  # this file's sha256 not among them
    (0, json.dumps([{"verificationResult": {  # this file's sha256 under both names
        "signature": {"certificate": {"buildSignerURI": uv_pin.BUILT_BY, "sourceRepositoryDigest": COMMIT}},
        "statement": {"subject": [{"name": n, "digest": {"sha256": SHA[X86]}} for n in (X86, ARM)]}}}]), NOT_NAMED)])
def test_attested_refuses_what_gh_doesnt_vouch_for(tmp_path, answer, says, error):
    with pytest.raises(uv_pin.PinError, match=re.escape(error)):
        uv_pin.attested(_download(tmp_path), COMMIT, _gh(tmp_path, answer, says))


def test_attested_needs_gh(tmp_path):
    with pytest.raises(uv_pin.PinError, match="isn't installed"):
        uv_pin.attested(_download(tmp_path), COMMIT, str(tmp_path / "no-gh"))


def test_a_gh_that_hangs_is_said_plainly(tmp_path, monkeypatch):
    # Not a traceback: the command's usual "✗ ..." (Gemini).
    def hangs(*args, **kwargs):
        raise uv_pin.subprocess.TimeoutExpired(args[0], kwargs["timeout"])
    monkeypatch.setattr(uv_pin.subprocess, "run", hangs)
    with pytest.raises(uv_pin.PinError, match=f"gh didn't answer about {X86} in 2 minutes: nothing was changed"):
        uv_pin.attested(_download(tmp_path), COMMIT)


def test_the_command_says_what_failed_and_how_its_used(capsys):
    # main() reads the repo's own pin, which moves every month: this holds for any.
    fetch, _ = _github(releases=(("9999.0.0", "2026-12-17"), (uv_pin.read_pin(), "2026-12-16")))
    assert uv_pin.main(["check"], fetch, dt.datetime(2027, 2, 1, tzinfo=dt.UTC)) == 1
    assert "✗ uv 9999.0.0 has been out since 2026-12-17" in capsys.readouterr().err
    assert uv_pin.main([], fetch, NOW) == 2
    assert uv_pin.main(["bump"], fetch, NOW) == 2
    assert "uv_pin.py check | uv_pin.py bump VERSION" in capsys.readouterr().err


def test_a_check_that_cant_reach_github_fails(capsys):
    def offline(url: str) -> bytes:
        raise OSError("no network")
    assert uv_pin.main(["check"], offline, NOW) == 1
    assert "✗ no network" in capsys.readouterr().err


class _Page:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self.body


def _answers(monkeypatch, *answers, url: str = uv_pin.RELEASES):
    left = list(answers)
    sent: list[dict[str, str]] = []

    def open_(request, timeout):
        assert request.full_url == url and timeout == 60
        sent.append(dict(request.header_items()))
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(uv_pin.OPENER, "open", open_)
    return left, sent


def test_a_fetch_tries_once_more_after_a_network_failure_or_a_servers_error(monkeypatch):
    url = uv_pin.RELEASES
    left, _ = _answers(monkeypatch, urllib.error.URLError("reset"), _Page(b"list"))
    assert uv_pin.fetch_url(url, wait=0) == b"list" and left == []
    left, _ = _answers(monkeypatch, urllib.error.HTTPError(url, 503, "busy", {}, None), _Page(b"list"))
    assert uv_pin.fetch_url(url, wait=0) == b"list" and left == []
    left, _ = _answers(monkeypatch, urllib.error.HTTPError(url, 429, "slow down", {}, None), _Page(b"list"))
    assert uv_pin.fetch_url(url, wait=0) == b"list" and left == []
    left, _ = _answers(monkeypatch, TimeoutError("timed out"), TimeoutError("timed out"), _Page(b"never"))
    with pytest.raises(TimeoutError):
        uv_pin.fetch_url(url, wait=0)
    assert len(left) == 1, "two tries, then the failure is the answer"


def test_a_fetch_of_a_page_that_isnt_there_isnt_tried_again(monkeypatch):
    url = uv_pin.RELEASES
    left, _ = _answers(monkeypatch, urllib.error.HTTPError(url, 404, "Not Found", {}, None), _Page(b"never"))
    with pytest.raises(urllib.error.HTTPError):
        uv_pin.fetch_url(url, wait=0)
    assert len(left) == 1


def test_the_workflows_token_goes_only_to_githubs_api(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    _, sent = _answers(monkeypatch, _Page(b"list"))
    uv_pin.fetch_url(uv_pin.RELEASES, wait=0)
    assert sent[0]["Authorization"] == "Bearer t0ken"
    download = f"{uv_pin.DOWNLOAD}/{PIN}/{X86}.sha256"
    _, sent = _answers(monkeypatch, _Page(b"sum"), url=download)
    uv_pin.fetch_url(download, wait=0)
    assert "Authorization" not in sent[0]
    monkeypatch.delenv("GITHUB_TOKEN")
    _, sent = _answers(monkeypatch, _Page(b"list"))
    uv_pin.fetch_url(uv_pin.RELEASES, wait=0)
    assert "Authorization" not in sent[0]


def test_a_fetch_follows_a_redirect_only_to_https_and_without_the_token():
    handler = uv_pin.HttpsOnly()
    request = uv_pin.urllib.request.Request(uv_pin.RELEASES, headers={"Authorization": "Bearer t0ken"})
    api = handler.redirect_request(request, None, 302, "Found", {}, "https://api.github.com/x")
    assert api.full_url == "https://api.github.com/x" and api.get_header("Authorization") == "Bearer t0ken"
    elsewhere = handler.redirect_request(request, None, 302, "Found", {}, "https://objects.githubusercontent.com/x")
    assert elsewhere.full_url == "https://objects.githubusercontent.com/x" and not elsewhere.has_header("Authorization")
    with pytest.raises(urllib.error.HTTPError, match="refused a redirect away from https: http://api.github.com/x"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://api.github.com/x")
    # GitHub's API's host on another port isn't GitHub's API (Gemini).
    other_port = handler.redirect_request(request, None, 302, "Found", {}, "https://api.github.com:8443/x")
    assert not other_port.has_header("Authorization")
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://api.github.com:443/x").has_header(
        "Authorization")
    assert any(isinstance(h, uv_pin.HttpsOnly) for h in uv_pin.OPENER.handlers)
    assert not any(type(h) is uv_pin.urllib.request.HTTPRedirectHandler for h in uv_pin.OPENER.handlers)
