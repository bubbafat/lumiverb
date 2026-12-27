"""A Mac install's own PostgreSQL: a cluster of its own in DATA_DIR/postgres,
on this machine only, its superuser and password DATABASE_SUPERUSER_URL's
(before run moved the env file over, the control database URL's; the
databases are an ordinary role's: roles.py).
`lumiverb-server run` makes it on first start (initdb), then runs it as a
child, so nothing is shared with another PostgreSQL on the Mac (Homebrew's
on 5432, a dev checkout's)."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)

# How PostgreSQL makes sure a save has reached the drive (its wal_sync_method), when the env file names one.
WAL_SYNC_METHOD = "LUMIVERB_PG_WAL_SYNC_METHOD"


class PostgresError(RuntimeError):
    pass


def cluster_dir(data_dir: Path) -> Path:
    return data_dir / "postgres"


def make_cluster_if_missing(pg_bin: Path, data_dir: Path, url: str) -> bool:
    """initdb the install's cluster unless it's there; True if it made it.
    Raises PostgresError saying why initdb failed."""
    cluster = cluster_dir(data_dir)
    if (cluster / "PG_VERSION").exists():
        return False
    target = make_url(url)
    if not target.username or not target.password:
        raise PostgresError("CONTROL_PLANE_DATABASE_URL names no user and password for Lumiverb's PostgreSQL")
    cluster.parent.mkdir(parents=True, exist_ok=True)
    fd, pwfile = tempfile.mkstemp(prefix="lumiverb-pg-")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(target.password)
        result = subprocess.run(
            [str(pg_bin / "initdb"), "-D", str(cluster), "-U", target.username, f"--pwfile={pwfile}",
             "--auth=scram-sha-256", "--encoding=UTF8", "--locale=C"],
            capture_output=True, text=True,
        )
    finally:
        os.unlink(pwfile)
    if result.returncode != 0:
        said = (result.stderr or result.stdout).strip().splitlines() or [f"initdb exited {result.returncode}"]
        raise PostgresError(f"Couldn't make Lumiverb's database in {cluster}: {said[-1]}")
    return True


def postgres_env(env: dict[str, str]) -> dict[str, str]:
    """Its environment: a locale set, as Homebrew's own PostgreSQL service
    sets it. Without one (launchd's), macOS's locale lookup starts threads in
    the postmaster, which then refuses to start ("postmaster became
    multithreaded during startup")."""
    return {**env, "LC_ALL": "C"}


def wal_sync_method(env: Mapping[str, str]) -> str | None:
    """PostgreSQL's wal_sync_method for the install's cluster, or None for
    PostgreSQL's own. On a Mac its own (open_datasync) hands a save to the
    drive without waiting for the drive to write it, so a power cut can lose
    what was just saved, or damage the database; fsync_writethrough waits
    (F_FULLFSYNC), a few milliseconds a save. The env file's
    LUMIVERB_PG_WAL_SYNC_METHOD names another, on any system."""
    named = env.get(WAL_SYNC_METHOD, "").strip()
    if named:
        return named
    return "fsync_writethrough" if sys.platform == "darwin" else None


def postgres_argv(pg_bin: Path, data_dir: Path, url: str, env: Mapping[str, str] | None = None) -> list[str]:
    """The postmaster, on the control database URL's port, this machine only,
    and no Unix socket: Lumiverb connects over TCP, and a build's default
    socket folder may not be ours to write (Debian's /var/run/postgresql).
    `env`: the install's settings, for the one that names how saves reach the drive."""
    port = make_url(url).port or 5432
    argv = [str(pg_bin / "postgres"), "-D", str(cluster_dir(data_dir)), "-p", str(port),
            "-c", "listen_addresses=127.0.0.1", "-c", "unix_socket_directories="]
    method = wal_sync_method(env or {})
    return argv if method is None else [*argv, "-c", f"wal_sync_method={method}"]


# A look at one process is quick. The supervisor waits for it before a start and hears no stop
# meanwhile, so it's given up well inside the time launchd allows a stop; no answer adds nothing.
PS_WAIT_SEC = 10.0


def _command_of(pid: int) -> str | None:
    """The command line of the process with that number, None when there's no
    such process, or when it can't be told."""
    try:
        result = subprocess.run([shutil.which("ps") or "/bin/ps", "-ww", "-o", "command=", "-p", str(pid)],
                                capture_output=True, text=True, errors="replace", timeout=PS_WAIT_SEC)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def _serves(command: str, cluster: Path) -> bool:
    """Whether that command line is a PostgreSQL on this cluster: started as
    postgres_argv starts it (the program, then -D and the folder), whichever
    way each names the folder (/var for /private/var, a link). The folder ends
    where an option begins; one with " -" in its own name is tried at each such place."""
    program, found, named = f"{command} ".partition(" -D ")
    if not found or Path(program).name != "postgres":
        return False
    named = named.rstrip(" ")
    ends = [at for at in range(len(named)) if named.startswith(" -", at)] + [len(named)]
    here = os.path.realpath(cluster)
    return any(os.path.realpath(named[:end]) == here for end in ends)


def lock_left_behind(data_dir: Path) -> dict[str, str]:
    """What to add to PostgreSQL's environment so a lock file left by a power
    cut or a forced restart can't keep it from starting.

    A PostgreSQL that didn't stop itself leaves postmaster.pid, with its
    process number. The next one starts anyway unless a process of the same
    person has that number now, which it takes for a PostgreSQL still running
    here: after a restart of the computer it can be any other program, and
    Lumiverb's database then stays down until that program quits. So when the
    number is some other program's, PostgreSQL is told to disregard it, the way
    pg_ctl tells it of its own shell (PG_GRANDPARENT_PID). The file stays, so
    PostgreSQL's second check still runs: a database really serving this folder
    holds its shared memory, and is refused as before. Nothing is added when
    the number is nobody's (PostgreSQL clears the file itself) or is a
    PostgreSQL's on this folder. Never raises."""
    cluster = cluster_dir(data_dir)
    try:
        first = (cluster / "postmaster.pid").read_text(errors="replace").split("\n", 1)[0].strip()
    except OSError:
        return {}
    number = first.removeprefix("-")  # a single-user backend writes its own as a negative
    if not number.isascii() or not number.isdigit() or len(number) > 10 or int(number) <= 0:
        return {}
    command = _command_of(int(number))
    try:
        if command is None or _serves(command, cluster):
            return {}
    except (OSError, ValueError):  # a command line that is no path at all
        return {}
    logger.warning("PostgreSQL's lock file names process %s, which is %s now and not Lumiverb's PostgreSQL "
                   "(a power cut or a forced restart leaves it so): starting it anyway",
                   number, Path(command.split(" ", 1)[0]).name)
    return {"PG_GRANDPARENT_PID": number}


def answers(url: str) -> bool:
    """Whether the URL's server takes connections (its own `postgres` database)."""
    engine = create_engine(make_url(url).set(database="postgres"))
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False
    finally:
        engine.dispose()


START_WAIT_SEC = 30.0


@contextlib.contextmanager
def up_while(pg_bin: Path | None, data_dir: Path, url: str, env: dict[str, str]) -> Iterator[None]:
    """The install's PostgreSQL taking connections meanwhile: already up, or
    (a Mac's own, with the service stopped) started for the while and
    stopped after. Raises PostgresError when it can't be reached."""
    if answers(url):
        yield
        return
    if pg_bin is None or not (cluster_dir(data_dir) / "PG_VERSION").exists():
        raise PostgresError("Can't reach the database. Is PostgreSQL running?")
    process = subprocess.Popen(postgres_argv(pg_bin, data_dir, url, env),
                               env={**postgres_env(env), **lock_left_behind(data_dir)},
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + START_WAIT_SEC
        while not answers(url):
            if process.poll() is not None:
                said = (process.stderr.read() if process.stderr else "").strip().splitlines()
                raise PostgresError(f"Lumiverb's PostgreSQL didn't start: {said[-1] if said else process.returncode}")
            if time.monotonic() > deadline:
                raise PostgresError("Lumiverb's PostgreSQL didn't start within 30 seconds")
            time.sleep(0.5)
        yield
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGINT)  # a fast shutdown, as run stops it
            try:
                process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
