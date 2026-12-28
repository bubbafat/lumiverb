"""A password's hash costs what it should (src/server/passwords.py): 12 in any program that starts,
whatever its environment says, and bcrypt's lowest only in the tests' own process, where
tests/conftest.py sets it. Nothing else in src makes a hash, so nothing else has a cost of its own.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import bcrypt
import pytest

from src.server import passwords
from tests.conftest import CHEAP_ROUNDS

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
REAL_ROUNDS = 12
PASSWORD = "correct horse battery staple"


def _cost(password_hash: str) -> int:
    """The cost written into a bcrypt hash: $2b$<cost>$..."""
    return int(password_hash.split("$")[2])


def _a_program(env: dict[str, str]) -> tuple[int, int]:
    """(ROUNDS, the cost of a hash it makes) in a Python started now, as an install's is: no conftest."""
    code = ("from src.server import passwords\n"
            "h = passwords.hashed('a password')\n"
            "print(passwords.ROUNDS, h.split('$')[2])")
    ran = subprocess.run([sys.executable, "-c", code], cwd=REPO, env={**os.environ, **env},
                         capture_output=True, text=True, timeout=120, check=False)
    assert ran.returncode == 0, ran.stderr
    rounds, cost = ran.stdout.split()
    return int(rounds), int(cost)


def test_a_program_that_starts_hashes_at_the_real_cost():
    assert _a_program({}) == (REAL_ROUNDS, REAL_ROUNDS)


def test_nothing_in_its_environment_lowers_it():
    names = ("ROUNDS", "BCRYPT_ROUNDS", "LUMIVERB_ROUNDS", "LUMIVERB_BCRYPT_ROUNDS", "LUMIVERB_PASSWORD_ROUNDS")
    assert _a_program(dict.fromkeys(names, str(CHEAP_ROUNDS))) == (REAL_ROUNDS, REAL_ROUNDS)


def test_the_module_can_read_no_setting():
    # Nothing but bcrypt comes into it: no os, no settings, so no environment and no env file.
    tree = ast.parse((REPO / "src" / "server" / "passwords.py").read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported == {"__future__", "bcrypt"}


def test_at_the_real_cost_a_password_checks_and_another_doesnt(monkeypatch):
    monkeypatch.setattr(passwords, "ROUNDS", REAL_ROUNDS)
    kept = passwords.hashed(PASSWORD)
    assert _cost(kept) == REAL_ROUNDS
    assert bcrypt.checkpw(PASSWORD.encode(), kept.encode())
    assert not bcrypt.checkpw(b"another", kept.encode())
    assert passwords.hashed(PASSWORD) != kept  # salted: the same password twice is two hashes


def test_the_tests_own_process_hashes_at_the_lowest_cost():
    from src.server.api.routers import auth

    assert passwords.ROUNDS == CHEAP_ROUNDS == 4  # bcrypt takes no lower
    assert _cost(passwords.hashed(PASSWORD)) == CHEAP_ROUNDS
    # The stand-in an unknown email is checked against costs what a real hash here does.
    assert _cost(auth._DUMMY_HASH.decode()) == CHEAP_ROUNDS


def _makes_a_hash(node: ast.AST) -> str | None:
    """hashpw or gensalt, however it's reached: bcrypt.hashpw, a bare hashpw, from bcrypt import hashpw."""
    if isinstance(node, ast.Attribute):
        named = [node.attr]
    elif isinstance(node, ast.Name):
        named = [node.id]
    elif isinstance(node, ast.ImportFrom):
        named = [alias.name for alias in node.names]
    else:
        named = []
    return next((name for name in named if name in ("hashpw", "gensalt")), None)


def test_nothing_else_in_src_makes_a_hash():
    # A hash made anywhere else would bring a cost of its own: every one comes from passwords.hashed.
    own, makers = REPO / "src" / "server" / "passwords.py", []
    for path in sorted((REPO / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found = sorted({f"{path.relative_to(REPO)}: {made}" for node in ast.walk(tree) if (made := _makes_a_hash(node))})
        if path == own:
            assert found == ["src/server/passwords.py: gensalt", "src/server/passwords.py: hashpw"]
        else:
            makers += found
    assert makers == [], "\n".join(makers)
