"""Releasing (scripts/release.sh): the formula's release set by
scripts/bump_formula.py, added the first time and replaced after, only the
formula's own url and sha256; the advisories in what it ships listed by
scripts/audit_release.py; and the script refuses what it can't release."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("bump_formula", SCRIPTS / "bump_formula.py")
bump = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump)
audit_spec = importlib.util.spec_from_file_location("audit_release", SCRIPTS / "audit_release.py")
audit = importlib.util.module_from_spec(audit_spec)
sys.modules[audit_spec.name] = audit  # its dataclass looks itself up there
audit_spec.loader.exec_module(audit)

SHA_1, SHA_2 = "a" * 64, "b" * 64
URL_1 = "https://github.com/bubbafat/lumiverb/archive/refs/tags/v0.1.0.tar.gz"
URL_2 = "https://github.com/bubbafat/lumiverb/archive/refs/tags/v0.1.1.tar.gz"

HEAD_ONLY = '''class Lumiverb < Formula
  desc "Photo and video library server"
  homepage "https://github.com/bubbafat/lumiverb"
  license "MIT"
  head "https://github.com/bubbafat/lumiverb.git", branch: "main"

  depends_on "node" => :build

  resource "something" do
    url "https://example.com/something.tar.gz"
    sha256 "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  end
end
'''


def test_the_first_release_comes_after_the_homepage_and_head_stays():
    formula = bump.bumped(HEAD_ONLY, URL_1, SHA_1)
    assert f'  homepage "https://github.com/bubbafat/lumiverb"\n  url "{URL_1}"\n  sha256 "{SHA_1}"\n  license' in formula
    assert 'head "https://github.com/bubbafat/lumiverb.git", branch: "main"' in formula


def test_a_later_one_replaces_it_and_nothing_else():
    first = bump.bumped(HEAD_ONLY, URL_1, SHA_1)
    second = bump.bumped(first, URL_2, SHA_2)
    assert second == first.replace(URL_1, URL_2).replace(SHA_1, SHA_2)
    assert 'url "https://example.com/something.tar.gz"' in second, "a resource's own is left alone"


@pytest.mark.parametrize(("url", "sha", "says"), [
    (URL_1, "not-a-sha", "Not a sha256"),
    ('https://x" + system("rm") + "', SHA_1, "Not a url"),
])
def test_what_isn_t_a_release_is_refused(url, sha, says):
    with pytest.raises(bump.FormulaError, match=says):
        bump.bumped(HEAD_ONLY, url, sha)


def test_a_formula_it_doesn_t_recognise_is_left_to_a_human():
    with pytest.raises(bump.FormulaError, match="not both"):
        bump.bumped(HEAD_ONLY.replace("  license", f'  url "{URL_1}"\n  license'), URL_2, SHA_2)


def test_the_command_edits_the_file(tmp_path):
    formula = tmp_path / "lumiverb.rb"
    formula.write_text(HEAD_ONLY)
    assert bump.main([str(formula), URL_1, SHA_1, "26.15.1"]) == 0
    assert f'url "{URL_1}"' in formula.read_text() and 'depends_on "node@26" => :build' in formula.read_text()
    assert bump.main([str(formula), URL_1, SHA_1]) == 2


@pytest.mark.parametrize("before", ['depends_on "node" => :build', 'depends_on "node@24" => :build'])
def test_the_mac_builds_with_the_node_line_linux_installs_pin(before):
    formula = bump.with_node(HEAD_ONLY.replace('depends_on "node" => :build', before), "26.15.1")
    assert formula == HEAD_ONLY.replace('depends_on "node" => :build', 'depends_on "node@26" => :build')


@pytest.mark.parametrize(("formula", "pin", "says"), [
    (HEAD_ONLY, "26.15", "Not a Node version"),
    (HEAD_ONLY, "26.15.1\n", "Not a Node version"),
    (HEAD_ONLY.replace('  depends_on "node" => :build\n', ""), "26.15.1", "hasn't one node build dependency"),
    (HEAD_ONLY.replace('  depends_on "node" => :build\n', '  depends_on "node" => :build\n' * 2), "26.15.1",
     "hasn't one node build dependency"),
])
def test_a_node_line_it_cant_set_is_left_to_a_human(formula, pin, says):
    with pytest.raises(bump.FormulaError, match=says):
        bump.with_node(formula, pin)


def test_the_release_reads_its_node_from_what_it_releases():
    # The archive Homebrew builds, not this checkout or main: a rerun for a tag made earlier gets that tag's.
    text = (SCRIPTS / "release.sh").read_text()
    assert 'tar -xzOf "${WORK}/release.tar.gz" "lumiverb-${VERSION#v}/src/ui/web/.node-version"' in text
    assert '"$ARCHIVE" "$SHA256" "$NODE_PIN"' in text


def test_the_release_checks_its_node_pin_before_it_tags():
    # Read from the archive only after the tag and the release are made: a pin the tap can't use stopped it there.
    text = (SCRIPTS / "release.sh").read_text()
    early = 'git show "${COMMIT}:src/ui/web/.node-version"'
    assert text.index(early) < text.index("if $DRY_RUN; then") < text.index('git tag -a "$VERSION" "$COMMIT"')
    pin_check = re.compile(r'\[\[ "\$\w+" =~ (\^\(0\|.+\$) \]\]')
    assert pin_check.findall(text) == pin_check.findall((SCRIPTS / "install-node.sh").read_text())


@pytest.mark.parametrize("args", [[], ["0.1.1"], ["v0.1"], ["latest"]])
def test_release_wants_a_version_like_v1_2_3(args):
    done = subprocess.run(["bash", str(SCRIPTS / "release.sh"), *args], capture_output=True, text=True)
    assert done.returncode == 1 and "Say the version: scripts/release.sh vX.Y.Z" in done.stderr


@pytest.mark.parametrize("args", [["v0.1.1", "--yes"], ["v0.1.1", "--dry-run", "--force"]])
def test_release_refuses_an_option_it_doesnt_know(args):
    done = subprocess.run(["bash", str(SCRIPTS / "release.sh"), *args], capture_output=True, text=True)
    assert done.returncode == 1 and "Not an option: --" in done.stderr


@pytest.fixture
def releasing(tmp_path):
    """A checkout with the real release.sh, its origin and the Homebrew tap; gh, curl, uv and npm stand in."""
    def git(folder: Path, *args: str) -> str:
        return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True,
                              env=env).stdout.strip()

    bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
    origin, tap = tmp_path / "bubbafat" / "lumiverb.git", tmp_path / "bubbafat" / "homebrew-lumiverb.git"
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "GIT_CONFIG_GLOBAL": "/dev/null",
           "ORIGIN_REPO": str(origin), "TAP_REPO": str(tap), "CALLS": str(calls),
           **{f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER")
              for what, value in (("NAME", "t"), ("EMAIL", "t@example.com"))}}
    bin_dir.mkdir()
    calls.write_text("")
    for name, body in {
        "gh": """case "$1 $2" in
  "api repos/bubbafat/homebrew-lumiverb/contents/Formula/lumiverb.rb") git -C "$TAP_REPO" show main:Formula/lumiverb.rb | base64 ;;
  "release view") grep -q "released $3" "$CALLS" ;;
  "release create") echo "released $3" >> "$CALLS" ;;
  "repo clone") git clone -q "$TAP_REPO" "$4" ;;
  "pr create") [[ -z "${FAIL_AT_TAP:-}" ]] || exit 1; echo "https://example.com/pr/1" ;;
  *) exit 9 ;;
esac""",
        "curl": r"""[[ "$2" =~ tags/(v[0-9.]+)\.tar\.gz$ ]] || exit 9
git -C "$ORIGIN_REPO" archive --prefix="lumiverb-${BASH_REMATCH[1]#v}/" --format=tar.gz -o "$4" "${BASH_REMATCH[1]}" """,
        "uv": "exit 9", "npm": "exit 9",
    }.items():
        (bin_dir / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
        (bin_dir / name).chmod(0o755)

    work, tap_work = tmp_path / "work", tmp_path / "tap-work"
    (work / "scripts").mkdir(parents=True)
    (work / "src" / "ui" / "web").mkdir(parents=True)
    (work / "src" / "ui" / "web" / ".node-version").write_text("26.15.1\n")
    for name in ("release.sh", "bump_formula.py"):
        (work / "scripts" / name).write_text((SCRIPTS / name).read_text())
    (work / "scripts" / "audit_release.py").write_text("")  # no advisories
    (tap_work / "Formula").mkdir(parents=True)
    (tap_work / "Formula" / "lumiverb.rb").write_text(HEAD_ONLY)
    for folder, bare in ((work, origin), (tap_work, tap)):
        bare.parent.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True, env=env)
        git(folder, "init", "-q", "-b", "main")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "first")
        git(folder, "remote", "add", "origin", str(bare))
        git(folder, "push", "-q", "origin", "main")

    def merge(text: str) -> str:
        (work / "README").write_text(text)
        git(work, "add", "-A")
        git(work, "commit", "-qm", text)
        git(work, "push", "-q", "origin", "main")
        return git(work, "rev-parse", "HEAD")

    def release(*args: str, **more: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(work / "scripts" / "release.sh"), *args], cwd=work, capture_output=True,
                              text=True, timeout=60, env={**env, **more})

    def at() -> str:
        return git(origin, "for-each-ref", "--format=%(objectname)", "refs/heads/release")

    return merge, release, at


def test_each_release_moves_the_branch_linux_installs_take(releasing):
    merge, release, at = releasing
    first = merge("one")
    out = release("v0.1.1", "--dry-run")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "Would move the release branch to it" in out.stdout and at() == "", "a dry run changes nothing"
    assert release("v0.1.1").returncode == 0 and at() == first
    second = merge("two")
    assert at() == first, "what's merged waits for the next release"
    out = release("v0.1.2")
    assert out.returncode == 0, out.stdout + out.stderr
    assert at() == second and "release = v0.1.2" in out.stdout


def test_a_release_finished_later_moves_it_to_what_was_released(releasing):
    # Stopped between the GitHub release and the end, and main moved on before the second run.
    merge, release, at = releasing
    released = merge("one")
    assert release("v0.1.1", FAIL_AT_TAP="1").returncode != 0
    assert at() == released, "moved before the tap's PR"
    merge("not in v0.1.1")
    release("v0.1.1")
    assert at() == released, "the tag's commit, not main's"


def test_the_audit_reads_the_extras_the_formula_installs():
    formula = """  def install
    system "uv", "sync", "--frozen",
           "--python", Formula["python@3.12"].opt_bin/"python3.12",
           "--extra", "cli", "--extra", "embeddings", "--extra", "face_recognition", "--extra", "workers",
           "--no-dev"
"""
    assert audit.formula_extras(formula) == ["cli", "embeddings", "face_recognition", "workers"]


def test_each_python_package_is_listed_once_with_what_fixes_it():
    report = {"dependencies": [
        {"name": "pyjwt", "version": "2.12.1", "vulns": [
            {"id": "PYSEC-1", "fix_versions": ["2.14.0"]}, {"id": "PYSEC-2", "fix_versions": ["2.15.0"]},
            {"id": "PYSEC-1", "fix_versions": ["2.14.0"]}]},  # a package locked on two lines is reported twice
        {"name": "torch", "version": "2.10.0", "vulns": [
            {"id": "PYSEC-3", "fix_versions": []}, {"id": "PYSEC-4", "fix_versions": ["2.13.0"]}]},
        {"name": "onnx", "version": "1.21.0", "vulns": [{"id": "PYSEC-5", "fix_versions": []}]},
        {"name": "fine", "version": "1.0", "vulns": []},
    ]}
    assert [f.line() for f in audit.python_findings(report)] == [
        "python onnx 1.21.0: PYSEC-5; no fix yet",
        "python pyjwt 2.12.1: PYSEC-1, PYSEC-2; fixed by 2.15.0",
        "python torch 2.10.0: PYSEC-3, PYSEC-4; fixed by 2.13.0 (1 with no fix yet)",
    ]


def test_npm_packages_are_listed_for_their_own_advisories():
    report = {"vulnerabilities": {
        "react-router": {"range": "6.0.0 - 7.17.0", "fixAvailable": {
            "name": "react-router-dom", "version": "7.18.4", "isSemVerMajor": True},
            "via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc"}]},
        "react-router-dom": {"range": "6.0.0 - 7.17.0", "fixAvailable": True, "via": ["react-router"]},
        "vite": {"range": "8.0.0 - 8.0.15", "fixAvailable": True,
                 "via": [{"url": "https://github.com/advisories/GHSA-dddd-eeee-ffff"}]},
    }}
    assert [f.line() for f in audit.npm_findings(report)] == [
        "npm react-router 6.0.0 - 7.17.0: GHSA-aaaa-bbbb-cccc; fixed by react-router-dom 7.18.4 (a major upgrade)",
        "npm vite 8.0.0 - 8.0.15: GHSA-dddd-eeee-ffff; fixed by npm audit fix",
    ]


def test_an_accepted_advisory_counts_only_once_something_fixes_it(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(audit, "ACCEPTED", {("onnx", "GHSA-5"): "never called", ("left-pad", "GHSA-6"): "build only"})
    formula = tmp_path / "formula.rb"
    formula.write_text("")

    def said(*, package="onnx", fixes=(), others=(), npm_fix=False) -> tuple[int, list[str]]:
        report = {"dependencies": [{"name": package, "version": "1.21.0", "vulns": [
            {"id": "PYSEC-5", "aliases": ["GHSA-5"], "fix_versions": list(fixes)},
            *({"id": i, "aliases": [], "fix_versions": []} for i in others)]}]}
        npm = {"vulnerabilities": {"left-pad": {"range": "1.x", "fixAvailable": npm_fix, "via": [
            {"url": "https://github.com/advisories/GHSA-6"}]}}}
        monkeypatch.setattr(audit, "audit", lambda *_: audit.python_findings(report) + audit.npm_findings(npm))
        return audit.main(["HEAD", str(formula)]), capsys.readouterr().out.splitlines()

    python = "python onnx 1.21.0: PYSEC-5; no fix yet; accepted: never called"  # by another of its ids
    npm = "npm left-pad 1.x: GHSA-6; no fix yet; accepted: build only"
    assert said() == (0, [python, npm])  # still said
    assert said(others=["PYSEC-7"]) == (audit.FOUND, ["python onnx 1.21.0: PYSEC-7; no fix yet", python, npm])
    assert said(fixes=["1.22.0"]) == (audit.FOUND, ["python onnx 1.21.0: PYSEC-5; fixed by 1.22.0", npm])
    assert said(package="other") == (audit.FOUND, ["python other 1.21.0: PYSEC-5; no fix yet", npm])
    assert said(npm_fix=True) == (audit.FOUND, [python, "npm left-pad 1.x: GHSA-6; fixed by npm audit fix"])


def test_nothing_uses_what_pillows_accepted_advisory_is_about():
    # ImageMath, here or in an installed package that needs Pillow: once something does, take it out of ACCEPTED
    # (scripts/audit_release.py).
    assert ("pillow", "CVE-2026-137940") in audit.ACCEPTED  # gone from there: this test goes too
    ours = list((SCRIPTS.parent / "src").rglob("*.py"))
    theirs = [Path(file.locate()) for dist in importlib.metadata.distributions()
              if dist.name != "lumiverb" and any(re.match(r"pillow\b", need, re.I) for need in dist.requires or [])
              for file in dist.files or [] if file.suffix == ".py"]
    assert ours and theirs
    assert [str(p) for p in ours + theirs if p.is_file() and "ImageMath" in p.read_text(errors="ignore")] == []


def test_an_audit_that_cant_run_is_never_taken_for_advisories(tmp_path):
    formula = tmp_path / "lumiverb.rb"
    formula.write_text('"--extra", "cli"')
    done = subprocess.run([sys.executable, str(SCRIPTS / "audit_release.py"), "no-such-commit", str(formula)],
                          capture_output=True, text=True, cwd=SCRIPTS.parent)
    assert done.returncode not in (0, audit.FOUND)
    assert "The audit couldn't run" in done.stderr
