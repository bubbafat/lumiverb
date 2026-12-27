"""A Mac install's own PostgreSQL (src/server/lifecycle/postgres.py): its
cluster made once with initdb, as the control database URL's role and
password, on this machine only. With a real PostgreSQL where one is
installed (Homebrew's postgresql@18, Debian's postgresql-18)."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from src.server.lifecycle import postgres
from src.server.lifecycle.postgres import (
    PostgresError,
    lock_left_behind,
    make_cluster_if_missing,
    postgres_argv,
    postgres_env,
)


def postgres_bin() -> Path | None:
    """A PostgreSQL bin folder on this machine with initdb, or None."""
    candidates = [os.environ.get("LUMIVERB_TEST_PG_BIN"), "/opt/homebrew/opt/postgresql@18/bin",
                  "/usr/local/opt/postgresql@18/bin", "/usr/lib/postgresql/18/bin"]
    if shutil.which("pg_config"):
        candidates.append(subprocess.run(["pg_config", "--bindir"], capture_output=True, text=True).stdout.strip())
    return next((Path(c) for c in candidates if c and (Path(c) / "initdb").exists()), None)


NO_POSTGRES = pytest.mark.skipif(postgres_bin() is None, reason="no PostgreSQL (initdb) on this machine")


def _has_vector(pg_bin: Path | None) -> bool:
    """Whether that PostgreSQL has pgvector, which an account's database needs."""
    if pg_bin is None or not (pg_bin / "pg_config").exists():
        return False
    share = subprocess.run([str(pg_bin / "pg_config"), "--sharedir"], capture_output=True, text=True).stdout.strip()
    return bool(share) and (Path(share) / "extension" / "vector.control").exists()


NO_VECTOR = pytest.mark.skipif(not _has_vector(postgres_bin()), reason="no pgvector for this machine's PostgreSQL")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# A Mac's saves wait for the drive (wal_sync_method below); elsewhere PostgreSQL's own way already does.
WAITS_FOR_THE_DRIVE = ["-c", "wal_sync_method=fsync_writethrough"] if sys.platform == "darwin" else []


@pytest.mark.fast
def test_it_listens_on_the_url_s_port_on_this_machine_only(tmp_path):
    assert postgres_argv(Path("/pg"), tmp_path, "postgresql+psycopg2://lumiverb:pw@127.0.0.1:6468/control_plane") == [
        "/pg/postgres", "-D", str(tmp_path / "postgres"), "-p", "6468", "-c", "listen_addresses=127.0.0.1",
        "-c", "unix_socket_directories=", *WAITS_FOR_THE_DRIVE]


@pytest.mark.fast
@pytest.mark.parametrize(("platform", "named", "method"), [
    ("darwin", None, "fsync_writethrough"),  # its own there (open_datasync) doesn't wait for the drive to write
    ("linux", None, None),  # PostgreSQL's own
    ("darwin", "open_datasync", "open_datasync"),
    ("linux", "fsync", "fsync"),
    ("darwin", "  ", "fsync_writethrough"),
])
def test_on_a_mac_a_save_waits_for_the_drive_unless_the_env_file_names_another_way(monkeypatch, tmp_path, platform,
                                                                                   named, method):
    monkeypatch.setattr(postgres, "sys", SimpleNamespace(platform=platform))
    env = {} if named is None else {"LUMIVERB_PG_WAL_SYNC_METHOD": named}
    argv = postgres_argv(Path("/pg"), tmp_path, "postgresql+psycopg2://lumiverb:pw@127.0.0.1:6468/cp", env)
    assert [value for flag, value in zip(argv, argv[1:], strict=False) if flag == "-c" and "wal_sync" in value] == (
        [] if method is None else [f"wal_sync_method={method}"])


def _lock_file(data: Path, first_line: str) -> Path:
    """A postmaster.pid as PostgreSQL writes it, its first line the process number."""
    cluster = data / "postgres"
    cluster.mkdir(exist_ok=True)
    (cluster / "postmaster.pid").write_text(f"{first_line}\n{cluster}\n1766841600\n6468\n\n127.0.0.1\n  6468001    65536\nready   \n")
    return cluster


def _sleeper() -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])


@pytest.mark.fast
def test_no_lock_file_or_nobody_with_its_number_adds_nothing(tmp_path):
    assert lock_left_behind(tmp_path) == {}, "no cluster yet"
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait(60)
    _lock_file(tmp_path, str(gone.pid))
    assert lock_left_behind(tmp_path) == {}, "PostgreSQL clears a file nobody holds by itself"


@pytest.mark.fast
def test_another_program_with_the_lock_file_s_number_is_disregarded(tmp_path, caplog):
    other = _sleeper()
    try:
        _lock_file(tmp_path, str(other.pid))
        with caplog.at_level("WARNING", logger="src.server.lifecycle.postgres"):
            assert lock_left_behind(tmp_path) == {"PG_GRANDPARENT_PID": str(other.pid)}
        assert f"names process {other.pid}" in caplog.text and "starting it anyway" in caplog.text
        _lock_file(tmp_path, f"-{other.pid}")  # as a single-user backend writes its own
        assert lock_left_behind(tmp_path) == {"PG_GRANDPARENT_PID": str(other.pid)}
    finally:
        other.kill()
        other.wait(60)


@pytest.mark.fast
def test_a_postgresql_on_this_folder_is_never_disregarded(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    for named, running in ((real, real), (tmp_path / "link", real), (real, tmp_path / "link")):
        cluster = _lock_file(named, "4242")
        monkeypatch.setattr(postgres, "_command_of", lambda pid, at=running: (
            f"/pg/bin/postgres -D {at / 'postgres'} -p 6468 -c listen_addresses=127.0.0.1"))
        assert lock_left_behind(named) == {}, f"{cluster} served as {running}"
    # A PostgreSQL kept in a folder with a space in its name, on a data folder with one.
    spaced = tmp_path / "my data - old"
    spaced.mkdir()
    _lock_file(spaced, "4242")
    monkeypatch.setattr(postgres, "_command_of", lambda pid: (
        f"/My Apps/pg/bin/postgres -D {spaced / 'postgres'} -p 6468 -c listen_addresses=127.0.0.1"))
    assert lock_left_behind(spaced) == {}
    # A PostgreSQL elsewhere (Homebrew's own, a dev checkout's) is another program like any other.
    for elsewhere in (f"/pg/bin/postgres -D {real / 'postgres'}-old -p 5432", "/pg/bin/postgres -D /usr/local/var/postgres",
                      f"/usr/bin/tail -D {real / 'postgres'} "):
        monkeypatch.setattr(postgres, "_command_of", lambda pid, command=elsewhere: command)
        assert lock_left_behind(real) == {"PG_GRANDPARENT_PID": "4242"}, elsewhere


@pytest.mark.fast
@pytest.mark.parametrize("first_line", ["", "not a number", "0", "-", "１２３", "12 34", "7" * 5000])
def test_a_lock_file_that_names_no_process_adds_nothing(tmp_path, monkeypatch, first_line):
    monkeypatch.setattr(postgres, "_command_of", lambda pid: pytest.fail(f"looked up {pid}"))
    _lock_file(tmp_path, first_line)
    assert lock_left_behind(tmp_path) == {}


@pytest.mark.fast
def test_it_has_a_locale_of_its_own():
    # Without one, macOS's postmaster refuses to start under launchd.
    assert postgres_env({"PATH": "/usr/bin"}) == {"PATH": "/usr/bin", "LC_ALL": "C"}


@pytest.mark.fast
def test_a_url_without_a_password_is_refused_before_anything_is_made(tmp_path):
    with pytest.raises(PostgresError, match="names no user and password"):
        make_cluster_if_missing(Path("/pg"), tmp_path, "postgresql+psycopg2://lumiverb@127.0.0.1:6468/cp")
    assert not (tmp_path / "postgres").exists()


@pytest.mark.slow
@NO_POSTGRES
def test_made_once_then_its_password_and_nothing_else_lets_you_in(tmp_path):
    pg_bin, port = postgres_bin(), free_port()
    url = f"postgresql+psycopg2://lumiverb:right-password@127.0.0.1:{port}/postgres"
    assert make_cluster_if_missing(pg_bin, tmp_path, url) is True
    assert make_cluster_if_missing(pg_bin, tmp_path, url) is False, "made once"

    # As run starts it: launchd's environment, no locale of its own.
    bare = postgres_env({"PATH": "/usr/bin:/bin"})
    server = subprocess.Popen(postgres_argv(pg_bin, tmp_path, url), env=bare, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                engine = create_engine(url)
                with engine.connect() as conn:
                    assert conn.execute(text("SELECT current_user")).scalar() == "lumiverb"
                engine.dispose()
                break
            except OperationalError:
                assert server.poll() is None, server.stderr.read().decode()
                assert time.monotonic() < deadline
                time.sleep(0.2)
        wrong = create_engine(url.replace("right-password", "wrong-password"))
        with pytest.raises(OperationalError, match="password authentication failed"):
            wrong.connect()
        wrong.dispose()
    finally:
        server.terminate()
        server.wait(30)


@pytest.mark.slow
@NO_POSTGRES
def test_initdb_failing_is_one_line(tmp_path):
    (tmp_path / "postgres").mkdir()
    (tmp_path / "postgres" / "not-empty").write_text("someone's")  # initdb wants an empty folder
    with pytest.raises(PostgresError, match=r"^Couldn't make Lumiverb's database in "):
        make_cluster_if_missing(postgres_bin(), tmp_path, "postgresql+psycopg2://lumiverb:pw@127.0.0.1:1/x")


@pytest.mark.slow
@NO_POSTGRES
@NO_VECTOR
def test_migrate_to_starts_a_stopped_install_s_own_postgresql_for_the_while(tmp_path, monkeypatch, capsys):
    # A Mac's rollback (ADR-024 phase 1): with the service stopped, its PostgreSQL is too. migrate --to starts it,
    # takes the accounts down (or up), and stops it again, as backup and restore do.
    from src.server.lifecycle import cli
    from src.server.lifecycle.migrate import create_database_if_missing, migrate
    from src.server.lifecycle.postgres import answers, up_while
    from tests.test_server_migrate import _add_tenant, _before, _head, _version, _with_vector

    pg_bin, port = postgres_bin(), free_port()
    data = tmp_path / "data"
    server = f"postgresql+psycopg2://lumiverb:pw@127.0.0.1:{port}"
    control_url, tenant_url = f"{server}/control_plane", f"{server}/ten_one"
    make_cluster_if_missing(pg_bin, data, control_url)
    with up_while(pg_bin, data, control_url, dict(os.environ)):
        for url in (control_url, tenant_url):
            create_database_if_missing(url)
            _with_vector(url)
        migrate(control_url, say=lambda _: None)
        _add_tenant(control_url, "ten_one", tenant_url)
        migrate(control_url, say=lambda _: None)
    assert not answers(control_url), "stopped, as a stopped service's is"
    monkeypatch.delenv("CONTROL_PLANE_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATA_DIR")  # the test process's own (tests/conftest.py) would win over the file's
    env_file = tmp_path / "env"
    env_file.write_text(f"CONTROL_PLANE_DATABASE_URL={control_url}\nDATA_DIR={data}\nPG_BIN={pg_bin}\n")
    back, head = _before("alembic-tenant.ini"), _head("alembic-tenant.ini")

    assert cli.main(["--env", str(env_file), "migrate", "--to", back]) == 0, capsys.readouterr().err
    assert "✓ 1 account(s) at " + back in capsys.readouterr().out
    assert not answers(control_url), "stopped again"
    with up_while(pg_bin, data, control_url, dict(os.environ)):
        assert _version(tenant_url) == back
    assert cli.main(["--env", str(env_file), "migrate", "--to", head]) == 0, capsys.readouterr().err
    assert not answers(control_url)
    with up_while(pg_bin, data, control_url, dict(os.environ)):
        assert _version(tenant_url) == head


def _answering(url: str, server: subprocess.Popen) -> None:
    deadline = time.monotonic() + 60
    while not postgres.answers(url):
        assert server.poll() is None, "it exited"
        assert time.monotonic() < deadline, "it never answered"
        time.sleep(0.2)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _children_of(pid: int) -> list[int]:
    listed = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, check=True).stdout
    return [int(child) for child, parent in (line.split() for line in listed.splitlines()) if int(parent) == pid]


def _exits_saying(argv: list[str], env: dict[str, str]) -> str:
    """What a PostgreSQL that must refuse to start says; killed, and the test failed, if it starts instead."""
    refused = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        return refused.communicate(timeout=120)[1]
    except subprocess.TimeoutExpired:
        refused.kill()
        pytest.fail("it started")


@pytest.mark.slow
@NO_POSTGRES
def test_after_a_hard_stop_another_program_with_its_old_number_doesn_t_keep_it_down(tmp_path):
    # A power cut or a forced restart: PostgreSQL's lock file stays, and once the computer is back, some other
    # program of the same person has the number in it. PostgreSQL alone takes that for a PostgreSQL still here.
    from src.server.lifecycle.postgres import up_while

    pg_bin, port = postgres_bin(), free_port()
    url = f"postgresql+psycopg2://lumiverb:pw@127.0.0.1:{port}/postgres"
    make_cluster_if_missing(pg_bin, tmp_path, url)
    lock = tmp_path / "postgres" / "postmaster.pid"
    env = postgres_env(dict(os.environ))
    server = subprocess.Popen(postgres_argv(pg_bin, tmp_path, url), env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    other = _sleeper()
    try:
        _answering(url, server)
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE kept (word text)"))
            conn.execute(text("INSERT INTO kept VALUES ('saved before the cut')"))
        engine.dispose()
        backends = _children_of(server.pid)
        assert backends, "its helpers, which hold its shared memory until they notice it's gone"
        server.kill()
        server.wait(60)
        deadline = time.monotonic() + 60
        while any(_alive(pid) for pid in backends):
            assert time.monotonic() < deadline
            time.sleep(0.1)
        lock.write_text(f"{other.pid}\n" + lock.read_text().split("\n", 1)[1])

        said = _exits_saying(postgres_argv(pg_bin, tmp_path, url), env)
        assert 'lock file "postmaster.pid" already exists' in said, said

        assert lock_left_behind(tmp_path) == {"PG_GRANDPARENT_PID": str(other.pid)}
        with up_while(pg_bin, tmp_path, url, dict(os.environ)):
            engine = create_engine(url)
            with engine.connect() as conn:
                assert conn.execute(text("SELECT word FROM kept")).scalar() == "saved before the cut"
            engine.dispose()
        assert other.poll() is None, "the other program is left alone"
    finally:
        for process in (other, server):
            if process.poll() is None:
                process.kill()
            process.wait(60)


@pytest.mark.slow
@NO_POSTGRES
def test_a_postgresql_serving_the_folder_is_refused_even_when_its_number_is_disregarded(tmp_path):
    # What makes disregarding a number safe when the look at its program is wrong: PostgreSQL's second check, the
    # shared memory a live one holds. PG_GRANDPARENT_PID isn't in PostgreSQL's manual: this holds it to that.
    pg_bin, port = postgres_bin(), free_port()
    url = f"postgresql+psycopg2://lumiverb:pw@127.0.0.1:{port}/postgres"
    make_cluster_if_missing(pg_bin, tmp_path, url)
    lock = tmp_path / "postgres" / "postmaster.pid"
    env = postgres_env(dict(os.environ))
    server = subprocess.Popen(postgres_argv(pg_bin, tmp_path, url), env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    try:
        _answering(url, server)
        assert lock_left_behind(tmp_path) == {}, "it is seen for what it is"
        elsewhere = url.replace(f":{port}/", f":{free_port()}/")  # so a taken port isn't what stops the second
        said = _exits_saying(postgres_argv(pg_bin, tmp_path, elsewhere), {**env, "PG_GRANDPARENT_PID": str(server.pid)})
        assert "is still in use" in said, said
        assert postgres.answers(url) and lock.read_text().split("\n", 1)[0] == str(server.pid), "the first is untouched"
    finally:
        server.send_signal(signal.SIGINT)
        server.wait(60)


@pytest.mark.slow
@NO_POSTGRES
@pytest.mark.skipif(sys.platform != "darwin", reason="a Mac's PostgreSQL has this way of saving")
def test_a_mac_s_postgresql_takes_the_way_of_saving_it_is_given(tmp_path):
    pg_bin, port = postgres_bin(), free_port()
    url = f"postgresql+psycopg2://lumiverb:pw@127.0.0.1:{port}/postgres"
    make_cluster_if_missing(pg_bin, tmp_path, url)
    server = subprocess.Popen(postgres_argv(pg_bin, tmp_path, url, {}), env=postgres_env(dict(os.environ)),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _answering(url, server)
        engine = create_engine(url)
        with engine.connect() as conn:
            assert conn.execute(text("SHOW wal_sync_method")).scalar() == "fsync_writethrough"
        engine.dispose()
    finally:
        server.send_signal(signal.SIGINT)
        server.wait(60)


@pytest.mark.fast
def test_a_command_line_that_can_t_be_read_as_one_adds_nothing(tmp_path, monkeypatch):
    _lock_file(tmp_path, "4242")
    monkeypatch.setattr(postgres, "_command_of", lambda pid: "/pg/bin/postgres -D /data\x00/postgres -p 6468")
    assert lock_left_behind(tmp_path) == {}
