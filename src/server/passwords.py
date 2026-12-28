"""A password's hash, made in one place.

bcrypt at a cost of ROUNDS: every hash, and every check of one, takes a moment on purpose, so a
stolen hash is slow to guess from. The cost is this file's and nothing an install can set: no
setting, no environment variable, and this module imports nothing that could read one. Only the
tests' own set-up lowers it, in its own process (tests/conftest.py: a run hashes over a thousand
times). tests/test_passwords.py holds the cost a program starts with, and that nothing else in
src hashes a password.
"""

from __future__ import annotations

import bcrypt

ROUNDS = 12  # bcrypt's cost (2**12 rounds), written into each hash, so a check costs what its hash did


def hashed(password: str) -> str:
    """The hash to keep for `password`. At most 72 bytes of it: callers refuse a longer one first
    (bcrypt reads no further, and bcrypt 5 raises past them)."""
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=ROUNDS)).decode()
