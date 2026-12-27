"""GitHub's workflows (.github/workflows/): every action is pinned to a
commit, never a tag or branch that could be moved to other code, the
dependency audit runs the release's own audit (scripts/audit_release.py)
on what changes what's installed and every week, the web app's checks run
on what changes it, with the Node a Linux install builds it with, that
Node's pin is checked every week and on what changes it, uv's every month
and on what changes it, and the API on every change, against main's copies
of what an app relies on."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)", re.MULTILINE)
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def _workflows() -> list[Path]:
    return sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))


def test_every_action_is_pinned_to_a_commit():
    found = [(p.name, use) for p in _workflows() for use in USES.findall(p.read_text())]
    assert found, "no workflow uses an action: is the folder there?"
    assert [f for f in found if not PINNED.match(f[1])] == []


def test_the_check_would_find_one():
    for use in ("actions/checkout@v7", "actions/checkout@main", "astral-sh/setup-uv@v10.2.0",
                "actions/checkout@3d3c42e"):
        assert not PINNED.match(use), use
    assert PINNED.match("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1")


def test_the_dependency_audit_is_the_releases_own():
    text = (WORKFLOWS / "dependency-audit.yml").read_text()
    assert "python3 scripts/audit_release.py HEAD" in text
    for locked in ("uv.lock", "pyproject.toml", "src/ui/web/package-lock.json", "src/ui/web/package.json",
                   "src/ui/web/.node-version"):
        assert text.count(f"- {locked}") == 2, locked  # pull requests and main
    assert "node-version-file: src/ui/web/.node-version" in text  # npm's audit, from the npm installs build with
    assert "schedule:" in text and "cron:" in text
    assert "permissions:\n  contents: read" in text


def test_the_web_apps_checks_run_on_what_changes_it():
    text = (WORKFLOWS / "web-tests.yml").read_text()
    for changed in ("src/ui/web/**", ".github/workflows/web-tests.yml"):
        assert text.count(f"- {changed}") == 2, changed  # pull requests and main
    for check in ("npm run lint", "npm run build", "npm test"):
        assert f"run: {check}\n" in text, check
    assert "npm ci --ignore-scripts" in text
    assert "permissions:\n  contents: read" in text
    # The version scripts/install-node.sh installs: changing it changes src/ui/web, so the checks run on it.
    assert "node-version-file: src/ui/web/.node-version" in text and "node-version:" not in text


def test_the_node_pin_is_checked_every_week_and_on_what_changes_it():
    text = (WORKFLOWS / "node-pin.yml").read_text()
    assert "run: python3 -I scripts/node_pin.py check\n" in text
    for changed in ("src/ui/web/.node-version", "scripts/node-sha256.txt", "scripts/node_pin.py",
                    "scripts/install-node.sh", ".github/workflows/node-pin.yml"):
        assert text.count(f"- {changed}") == 2, changed  # pull requests and main
    assert "schedule:" in text and "cron:" in text and "workflow_dispatch:" in text
    assert "permissions:\n  contents: read" in text and "persist-credentials: false" in text


def test_the_uv_pin_is_checked_every_month_and_on_what_changes_it():
    # The pin decides which patch release of Python a Linux install runs (scripts/install-uv.sh, python_patch).
    text = (WORKFLOWS / "uv-pin.yml").read_text()
    assert "run: python3 -I scripts/uv_pin.py check\n" in text
    for changed in ("scripts/uv-version", "scripts/uv-sha256.txt", "scripts/uv_pin.py", "scripts/install-uv.sh",
                    ".github/workflows/uv-pin.yml"):
        assert text.count(f"- {changed}") == 2, changed  # pull requests and main
    # On the 1st of each month, and by hand.
    assert re.search(r'\n  schedule:\n    - cron: "\d+ \d+ 1 \* \*"', text) and "\n  workflow_dispatch:\n" in text
    assert "permissions:\n  contents: read" in text and "persist-credentials: false" in text
    # GitHub's API counts a machine without a token against a low limit: the workflow's own, read-only one.
    assert "GITHUB_TOKEN: ${{ github.token }}" in text and "secrets." not in text


def test_the_api_is_checked_on_every_change_against_mains_copies():
    text = (WORKFLOWS / "api-check.yml").read_text()
    # Whatever it touches (no paths): a check main requires has to run on every pull request.
    assert "\non:\n  pull_request:\n  push:\n    branches: [main]\n\n" in text and "paths" not in text
    # A pull request is checked out merged into main, whose commit is the first parent.
    assert "run: uv run --frozen python scripts/api_check.py --against HEAD^1\n" in text and "fetch-depth: 2\n" in text
    assert "tests/test_api_check.py\n" in text  # with oasdiff there, so none of them is skipped
    assert "permissions:\n  contents: read" in text and "persist-credentials: false" in text


def test_the_same_check_runs_before_a_push():
    hook = WORKFLOWS.parents[1] / ".githooks" / "pre-push"
    assert os.access(hook, os.X_OK) and "python scripts/api_check.py\n" in hook.read_text()
