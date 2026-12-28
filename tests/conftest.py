"""Lumiverb test suite.

Shared helpers for slow tests (testcontainers + control/tenant DB setup):
- _ensure_psycopg2: normalize Postgres URL for SQLAlchemy
- _run_control_migrations: bring a database to alembic-control.ini head
- _provision_tenant_db: bring a database to alembic-tenant.ini heads, with pgvector
- _AuthClient: TestClient wrapper that adds Authorization header to get/post

One Postgres for the whole run. Test modules start a `PostgresContainer(PG_IMAGE)`
of their own, often two; this file swaps that name for `_Database`, a fresh
empty database on a single server started once per run (once for every
worker under `-n`), with durability off and its data in memory. Each one is
dropped on exit, so modules stay as isolated from each other as they were.
The two helpers above clone an empty database from a template migrated once
per run instead of migrating it again; a test that runs alembic itself (the
migration tests) still migrates for real, as does anything marked
`migration`. LUMIVERB_TEST_PG_PER_MODULE=1 goes back to a container per
module and real migrations everywhere.

Parallel: `pytest -n auto` (pytest-xdist). Each module's tests stay together
on one worker (`--dist loadfile` unless you pick another `--dist`).
"""

import contextlib
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

# Test engines pool their connections, as the server's do (no
# SQLALCHEMY_NULLPOOL). A new connection per session opened ~26k of them in a
# full parallel run, each leaving a host port in TIME_WAIT, and that used up
# the ephemeral range: Docker then couldn't map a port for a container started
# mid-run. A database's pooled connections end when it's dropped (WITH FORCE),
# and its name is never used again in the run.
# Sessions default to a timezone that isn't UTC, as on prod (Ubuntu's
# Postgres takes the machine's), so code that leans on UTC fails here first.
os.environ.setdefault("PGTZ", "America/New_York")
# Nor does it lean on the developer's .env.local for the settings the app
# requires: a fresh checkout has none. The database URLs point at a host that
# can't resolve (tests that want a database start one and set their own), so a
# test that opens the database without one fails at once instead of reaching
# the developer's. Exported values still win (setdefault); .env.local doesn't,
# since variables beat the env files in Settings.
os.environ.setdefault("CONTROL_PLANE_DATABASE_URL", "postgresql://tests-start-their-own-db.invalid/control")
os.environ.setdefault(
    "TENANT_DATABASE_URL_TEMPLATE", "postgresql://tests-start-their-own-db.invalid/{tenant_id}"
)
os.environ.setdefault("JWT_SECRET", "lumiverb-test-jwt-secret")
# What seals the secrets kept for other services (src/server/sealing.py): a fixed Fernet key, for the tests alone.
os.environ.setdefault("LUMIVERB_SECRETS_KEY", "bHVtaXZlcmItdGVzdHMtc2VjcmV0cy1rZXktMzJieXQ=")
# Nor does a test fetch GeoNames' lists from GeoNames: a test that wants them
# serves its own (tests/plugins/geonames_lists.py). This address becomes the
# mirror of every GeoNames plug-in Lumiverb installs in a test
# (src/server/own_plugins.py), so one turned on fails to fetch at once instead
# of going to the internet (and its process gets closed proxies besides:
# _plugins_reach_no_internet).
os.environ["LUMIVERB_GEONAMES_URL"] = "http://tests-serve-their-own-geonames.invalid/"
# Nor does a test write in the checkout (tests/left_behind.py fails a run that does). DATA_DIR's default is
# ./data (src/server/config.py), the checkout's data/ when tests run from its root, and `lumiverb-server`'s
# the install's data/ (lifecycle/cli.py data_dir: the checkout again): every account's previews, uploads and
# Lumiverb's own plug-ins went there. Each test process has a DATA_DIR of its own in the system's temp folder
# instead, gone when it ends (pytest_unconfigure); never a developer's exported one either (their install's).
# A test that wants its own still sets it. Its models stay this machine's (below). It's named after the process:
# one that was killed left its own, cleared by the next run.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix=f"lumiverb-tests-data-{os.getpid()}-")
# Nor does a `uv run` a test starts (scripts/migrate.sh's, tests/test_own_plugins.py) sync the virtualenv it
# runs in: that built the project into the checkout (lumiverb.egg-info) and installed it into the virtualenv
# the tests run with, pointed at whichever checkout ran it last (a worktree's, where checkouts share one). It
# runs what's installed.
os.environ["UV_NO_SYNC"] = "1"

# pyvips imports libvips via cffi.dlopen, which on macOS only searches the
# system dyld paths. uv's standalone Python builds do not have
# /opt/homebrew/lib on that search list, so contributors who installed
# libvips via Homebrew see ImportErrors at project time. Pre-populating
# DYLD_FALLBACK_LIBRARY_PATH from the Homebrew prefix at the top of the
# test session lets dlopen find the dylib without forcing every contributor
# to export the variable in their shell.
if sys.platform == "darwin":
    _existing_dyld = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
    for _candidate_dir in ("/opt/homebrew/lib", "/usr/local/lib"):
        if os.path.isdir(_candidate_dir) and _candidate_dir not in _existing_dyld:
            _existing_dyld = (
                f"{_candidate_dir}:{_existing_dyld}" if _existing_dyld else _candidate_dir
            )
    if _existing_dyld:
        os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = _existing_dyld

import psycopg2
import pytest
import testcontainers.postgres
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

from src.processing.cache_dir import cache_dir
from src.processing.models_dir import FACES, HF
from src.server import passwords
from tests import left_behind

# Passwords are hashed at bcrypt's lowest cost in this process, never at the real one (12, about
# 0.16 s a hash and as much again a check: a run makes over a thousand). Set here, before any test
# imports the sign-in routes, whose stand-in hash for an unknown email is made as they load. Only
# this process: a program a test starts hashes as an install does. tests/test_passwords.py holds
# the real cost; a test that wants it here sets passwords.ROUNDS itself.
CHEAP_ROUNDS = 4
passwords.ROUNDS = CHEAP_ROUNDS

# This process's DATA_DIR (above), removed as it ends.
TEST_DATA_DIR = Path(os.environ["DATA_DIR"])
_DATA_DIRS = "lumiverb-tests-data-"


def _remove(folder: Path) -> None:
    """A folder and all in it, an installed plug-in's read-only program folder too."""
    for inside, _subfolders, _files in os.walk(folder):
        with contextlib.suppress(OSError):
            os.chmod(inside, 0o700)
    shutil.rmtree(folder, ignore_errors=True)


def _clear_killed_runs(temp: Path) -> None:
    for folder in temp.glob(f"{_DATA_DIRS}*-*"):
        pid = folder.name.removeprefix(_DATA_DIRS).split("-")[0]
        if pid.isdigit():
            try:
                os.kill(int(pid), 0)
            except ProcessLookupError:
                _remove(folder)
            except (OSError, OverflowError):  # another user's: running
                pass


_clear_killed_runs(TEST_DATA_DIR.parent)

# Its models stay this machine's (src/processing/models_dir.py: DATA_DIR/models, else this machine's cache
# folder's), where they were before DATA_DIR was set here: the opt-in ai tests load the weights already
# downloaded, never again into each process's DATA_DIR. Named as an operator's folder is (HF_HOME,
# INSIGHTFACE_HOME), nothing is moved into it or pruned from it; a test of where models go unsets them.
# Before anything imports Hugging Face, which reads HF_HOME as it's imported.
os.environ.setdefault("HF_HOME", str(cache_dir("models", HF)))
os.environ.setdefault("INSIGHTFACE_HOME", str(cache_dir("models", FACES)))

# The Postgres image tests run against. Keep it the version production runs
# (scripts/deploy-api.sh); LUMIVERB_TEST_PG_IMAGE overrides it to try another.
PG_IMAGE = os.environ.get("LUMIVERB_TEST_PG_IMAGE", "pgvector/pgvector:pg18")

# The install and update scripts are Linux's (systemd, apt, flock, GNU sed):
# a Mac installs and updates with Homebrew instead, so their tests run on Linux.
LINUX_INSTALLER = pytest.mark.skipif(
    sys.platform != "linux",
    reason="tests a Linux installer (systemd, apt, flock, GNU sed); a Mac installs with Homebrew",
)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PG_PER_MODULE = os.environ.get("LUMIVERB_TEST_PG_PER_MODULE") == "1"
# Each tree's alembic ini, the revision it upgrades to and the variable its env.py reads.
_MIGRATIONS = {
    "control": ("alembic-control.ini", "head", "ALEMBIC_CONTROL_URL"),
    "tenant": ("alembic-tenant.ini", "heads", "ALEMBIC_TENANT_URL"),
}


def _ensure_psycopg2(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


def _alembic_upgrade(tree: str, url: str, project_root: str = _PROJECT_ROOT) -> None:
    ini, revision, variable = _MIGRATIONS[tree]
    env = os.environ.copy()
    env[variable] = url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", ini, "upgrade", revision],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)


def _create_vector_extension(url: str) -> None:
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()
    engine.dispose()


def _run_control_migrations(url: str) -> None:
    if not _clone_migrated(url, "control"):
        _alembic_upgrade("control", url)


def _provision_tenant_db(tenant_url: str, project_root: str) -> None:
    if not _clone_migrated(tenant_url, "tenant"):
        _create_vector_extension(tenant_url)
        _alembic_upgrade("tenant", tenant_url, project_root)


# ---------------------------------------------------------------------------
# One Postgres server per run (see the module docstring)
# ---------------------------------------------------------------------------

_RealPostgresContainer = testcontainers.postgres.PostgresContainer


class _Server:
    """The run's Postgres. The process that started it holds its container."""

    def __init__(self, host: str, port: int, user: str, password: str, container=None) -> None:
        self.params = {"host": host, "port": port, "user": user, "password": password}
        self.container = container

    @classmethod
    def start(cls) -> "_Server":
        # A throwaway server needs no durability: no fsync, data in memory.
        # max_connections covers every worker's engines at once.
        container = _RealPostgresContainer(
            PG_IMAGE,
            command="-c fsync=off -c synchronous_commit=off -c full_page_writes=off"
            " -c max_connections=1000",
            tmpfs={"/var/lib/postgresql": "rw"},
            shm_size="1g",
        )
        try:
            container.start()
            host, port = container.get_container_host_ip(), int(container.get_exposed_port(5432))
        except Exception:
            with contextlib.suppress(Exception):
                container.stop()
            raise
        return cls(host, port, container.username, container.password, container)

    def url(self, dbname: str, driver: str | None = "psycopg2") -> str:
        p = self.params
        return URL.create(
            f"postgresql+{driver}" if driver else "postgresql",
            username=p["user"],
            password=p["password"],
            host=p["host"],
            port=p["port"],
            database=dbname,
        ).render_as_string(hide_password=False)

    def connect(self, dbname: str = "postgres"):
        conn = psycopg2.connect(dbname=dbname, **self.params)
        conn.autocommit = True
        return conn

    def run(self, *statements: str) -> None:
        conn = self.connect()
        try:
            with conn.cursor() as cur:
                for statement in statements:
                    cur.execute(statement)
        finally:
            conn.close()


_server: _Server | None = None
_server_error: Exception | None = None  # why it didn't start, so later modules don't wait again
_handed_out: set[str] = set()  # the empty databases this process made
_templates: set[str] = set()  # templates known to be built
_current_item: pytest.Item | None = None


def _the_server() -> _Server:
    global _server, _server_error
    if _server is None:
        if _server_error is not None:
            raise RuntimeError("the tests' Postgres didn't start") from _server_error
        try:
            _server = _Server.start()
        except Exception as e:
            _server_error = e
            raise
    return _server


class _Database:
    """Stands in for testcontainers' PostgresContainer: a new, empty database
    on the run's server rather than a server of its own, dropped on exit."""

    _numbers = itertools.count(1)

    def __new__(cls, image: str = PG_IMAGE, *args: object, **kwargs: object):
        if image != PG_IMAGE or args or set(kwargs) - {"driver"}:
            return _RealPostgresContainer(image, *args, **kwargs)  # asked for something else
        return super().__new__(cls)

    def __init__(self, image: str = PG_IMAGE, driver: str | None = "psycopg2") -> None:
        self.dbname = f"lv_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}_{next(self._numbers)}"
        self.driver = driver

    def start(self) -> "_Database":
        server = _the_server()
        self.username, self.password = server.params["user"], server.params["password"]
        server.run(f'CREATE DATABASE "{self.dbname}"')
        _handed_out.add(self.dbname)
        return self

    def stop(self, *args: object, **kwargs: object) -> None:
        _handed_out.discard(self.dbname)
        _the_server().run(f'DROP DATABASE IF EXISTS "{self.dbname}" WITH (FORCE)')

    def __enter__(self) -> "_Database":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def get_connection_url(self, host: str | None = None, driver: object = "default") -> str:
        url = _the_server().url(self.dbname, self.driver if driver == "default" else driver)
        return url if host is None else make_url(url).set(host=host).render_as_string(hide_password=False)


if not _PG_PER_MODULE:
    testcontainers.postgres.PostgresContainer = _Database


def _template(tree: str) -> str:
    """The database every migrated `tree` database is cloned from: an empty
    one with pgvector, upgraded once per run. Under -n the first worker to
    need it builds it while the others wait on the lock."""
    name = f"lv_template_{tree}"
    if name in _templates:
        return name
    server = _the_server()
    conn = server.connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(hashtext(%s))", (name,))
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
            if cur.fetchone() is None:
                building = f"{name}_building"
                cur.execute(f'DROP DATABASE IF EXISTS "{building}" WITH (FORCE)')
                cur.execute(f'CREATE DATABASE "{building}"')
                _create_vector_extension(server.url(building))
                _alembic_upgrade(tree, server.url(building))
                cur.execute(f'ALTER DATABASE "{building}" RENAME TO "{name}"')
                # A template can't be cloned while anything is connected to it.
                cur.execute(f'ALTER DATABASE "{name}" WITH IS_TEMPLATE true ALLOW_CONNECTIONS false')
    finally:
        conn.close()  # and with it the lock
    _templates.add(name)
    return name


# Nothing in the database but what every new one has, and pgvector: no
# relations, schemas, functions or types of its own (objects below 16384 come
# with Postgres; an extension's own are its members), no other extension and
# no settings of its own, none of which a clone would keep.
_IS_EMPTY = """
SELECT NOT EXISTS (SELECT 1 FROM pg_class WHERE oid >= 16384)
   AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE oid >= 16384)
   AND NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname NOT IN ('plpgsql', 'vector'))
   AND NOT EXISTS (SELECT 1 FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase
                   WHERE d.datname = current_database())
   AND NOT EXISTS (
       SELECT 1 FROM (SELECT 'pg_proc'::regclass AS cls, oid FROM pg_proc
                      UNION ALL SELECT 'pg_type'::regclass, oid FROM pg_type) o
       WHERE o.oid >= 16384 AND NOT EXISTS (
           SELECT 1 FROM pg_depend d WHERE d.classid = o.cls AND d.objid = o.oid AND d.deptype IN ('e', 'i')))
"""


def _clone_migrated(url: str, tree: str) -> bool:
    """Replace the empty database at `url` with a clone of `tree`'s template,
    if it's one this run handed out and the test isn't a migration test.
    False leaves the database for alembic to migrate."""
    if _server is None or (_current_item and _current_item.get_closest_marker("migration")):
        return False
    u = make_url(url)
    if u.database not in _handed_out or u.port != _server.params["port"]:
        return False
    conn = _server.connect(u.database)
    try:
        with conn.cursor() as cur:
            cur.execute(_IS_EMPTY)
            if not cur.fetchone()[0]:
                return False  # something's in it already: migrate it in place
    finally:
        conn.close()
    template = _template(tree)
    _server.run(
        f'DROP DATABASE "{u.database}" WITH (FORCE)',
        f'CREATE DATABASE "{u.database}" TEMPLATE "{template}"',
    )
    return True


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None):
    """Remember the running test, for module fixtures that set up inside it."""
    global _current_item
    _current_item = item
    try:
        return (yield)
    finally:
        _current_item = None


# Every failure, named with its traceback, appended here by the run that saw it
# (the xdist controller, or a run without -n), whatever happens to the run's
# output: a flaky test's name is never lost to `| tail -1` (Robert: never
# ignore a flaky test).
FAILURES_LOG = Path(".pytest_cache") / "failures.log"
_failures_log: Path | None = None
# And every skip and xfail, one line each with its reason: a test that skips
# itself only sometimes is coverage lost only sometimes, and two runs' lists
# say which one it was.
SKIPS_LOG = Path(".pytest_cache") / "skips.log"
_skips_log: Path | None = None


def _run_line(session: pytest.Session) -> str:
    return (f"--- run {datetime.now().isoformat(timespec='seconds')} pid {os.getpid()}: "
            f"{' '.join(session.config.invocation_params.args)}\n")


# What the checkout held as the run started (tests/left_behind.py), read by the run that checks it at the end:
# the xdist controller (before its workers start and after they've finished), or the run without -n.
_checkout_before: frozenset[str] | None = None
# What the run left there, one line each.
_left_in_checkout: list[str] = []


def pytest_sessionstart(session: pytest.Session) -> None:
    global _checkout_before
    if not hasattr(session.config, "workerinput"):
        _checkout_before = left_behind.paths(session.config.rootpath)
    for log in (_failures_log, _skips_log):
        if log is not None:
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a") as out:
                out.write(_run_line(session))


def _skip_reason(report: pytest.TestReport) -> str:
    if hasattr(report, "wasxfail"):
        return f"xfail: {report.wasxfail}"
    longrepr = report.longrepr
    if isinstance(longrepr, tuple) and len(longrepr) == 3:  # (file, line, "Skipped: why")
        where = os.path.relpath(longrepr[0]) if os.path.isabs(longrepr[0]) else longrepr[0]
        return f"{where}:{longrepr[1]}: {str(longrepr[2]).removeprefix('Skipped: ')}"
    return str(longrepr)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if _skips_log is not None and report.skipped:
        with _skips_log.open("a") as out:
            out.write(f"SKIPPED {report.nodeid} ({report.when}): {_skip_reason(report)}\n")
    if _failures_log is None or not report.failed:
        return
    worker = getattr(report, "node", None)
    where = getattr(getattr(worker, "gateway", None), "id", "main")
    with _failures_log.open("a") as out:
        out.write(f"=== {datetime.now().isoformat(timespec='seconds')} FAILED {report.nodeid} ({report.when}, {where})\n"
                  f"{report.longreprtext}\n\n")


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    """A run that left something in the checkout fails, naming it: in its summary (its stats line too: "2 left in
    the checkout") and in the failures log."""
    if _checkout_before is None:
        return
    root = session.config.rootpath
    _left_in_checkout[:] = left_behind.left(root, _checkout_before, left_behind.paths(root))
    if not _left_in_checkout:
        return
    if session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.stats["left in the checkout"] = list(_left_in_checkout)
    if _failures_log is not None:
        with _failures_log.open("a") as out:
            out.write(f"=== {datetime.now().isoformat(timespec='seconds')} LEFT IN THE CHECKOUT {root}\n"
                      + "".join(f"{line}\n" for line in _left_in_checkout) + "\n")


def pytest_terminal_summary(terminalreporter, exitstatus: int, config: pytest.Config) -> None:
    if _left_in_checkout:
        terminalreporter.write_sep("=", "left in the checkout", red=True)
        terminalreporter.write_line(f"This run left these in {config.rootpath}, which tests never write in "
                                    "(their tmp_path, or the DATA_DIR conftest gives each test process):", red=True)
        for line in left_behind.summary(_left_in_checkout):
            terminalreporter.write_line(f"  {line}", red=True)
    if _failures_log is not None and terminalreporter.stats.get("failed"):
        terminalreporter.write_line(f"Failures (with tracebacks) also in {_failures_log}")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    global _server, _failures_log, _skips_log
    if not hasattr(config, "workerinput"):  # the controller: workers' reports reach it too
        _failures_log = Path(config.rootpath) / FAILURES_LOG
        _skips_log = Path(config.rootpath) / SKIPS_LOG
    shared = getattr(config, "workerinput", {}).get("lumiverb_pg")
    if shared:  # an xdist worker: the controller started the server
        _server = _Server(**shared)
    # Under -n, each module's tests run on one worker: they share module
    # fixtures, and some count on what an earlier test in the module did.
    if getattr(config.option, "dist", "no") == "load" and not _dist_chosen(config):
        config.option.dist = "loadfile"


def _dist_chosen(config: pytest.Config) -> bool:
    args = [
        *config.invocation_params.args,
        *os.environ.get("PYTEST_ADDOPTS", "").split(),
        *config.getini("addopts"),
    ]
    return any(a == "-d" or a.startswith("--dist") for a in args)


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_setupnodes(config: pytest.Config, specs: list) -> None:
    """The xdist controller starts the one server its workers share."""
    if not _PG_PER_MODULE:
        try:
            _the_server()
        except Exception as e:  # each worker then tries for itself, and fails its DB tests
            print(f"lumiverb tests: could not start Postgres ({e})", file=sys.stderr)


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node) -> None:
    if _server is not None:
        node.workerinput["lumiverb_pg"] = _server.params


def pytest_unconfigure(config: pytest.Config) -> None:
    if _server is not None and _server.container is not None:
        _server.container.stop()
    _remove(TEST_DATA_DIR)


class _AuthClient:
    """HTTP client that wraps TestClient and adds Authorization. Returns response without exiting."""

    def __init__(self, client: TestClient, api_key: str) -> None:
        self._client = client
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def get(self, path: str, **kwargs: object) -> object:
        kwargs.setdefault("headers", {})
        kwargs["headers"].update(self._headers)
        return self._client.get(path, **kwargs)

    def post(self, path: str, **kwargs: object) -> object:
        kwargs.setdefault("headers", {})
        kwargs["headers"].update(self._headers)
        return self._client.post(path, **kwargs)

    def delete(self, path: str, **kwargs: object) -> object:
        kwargs.setdefault("headers", {})
        kwargs["headers"].update(self._headers)
        return self._client.request("DELETE", path, **kwargs)


@pytest.fixture(autouse=True)
def _no_host_fstab(monkeypatch: pytest.MonkeyPatch) -> None:
    """Library roots are checked against /etc/fstab: tests see none of this
    machine's mounts unless they write an fstab of their own."""
    from pathlib import Path

    from src.processing import roots

    monkeypatch.setattr(roots, "FSTAB", Path("/nonexistent/lumiverb-test-fstab"))


@pytest.fixture(autouse=True)
def _auth_limits_fresh():
    """Every test starts with nobody's requests counted (src/server/api/rate_limit.py
    counts sign-ins, a public page's searches and searches by picture per
    process): another test's on the same worker never use up this one's, and a
    test of the limits makes its own."""
    from src.server.api import rate_limit

    for limiter in vars(rate_limit).values():
        if isinstance(limiter, rate_limit.RateLimiter):
            limiter._hits.clear()


# A proxy nothing listens on, for every plug-in a test starts: one not pointed at the test's own list (a
# mirror on 127.0.0.1) can't reach the internet (geonames.org) whatever it's told. Only the plug-ins'
# processes get it (the runner hands them on, plugin_runner.HANDED_ON), never the test process, whose own
# HTTP clients, and the opt-in ai tests' model downloads, it would break.
CLOSED_PROXY = "http://127.0.0.1:9"
PLUGIN_PROXIES = {name: CLOSED_PROXY for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                                                   "http_proxy", "https_proxy", "all_proxy")}
PLUGIN_PROXIES.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")


class _PluginsEnviron(Mapping):
    """This process's environment as it is now (a test's PATH too), with the closed proxies."""

    def __getitem__(self, name: str) -> str:
        return PLUGIN_PROXIES[name] if name in PLUGIN_PROXIES else os.environ[name]

    def __iter__(self):
        return iter({*os.environ, *PLUGIN_PROXIES})

    def __len__(self) -> int:
        return len({*os.environ, *PLUGIN_PROXIES})


@pytest.fixture(autouse=True)
def _plugins_reach_no_internet(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.server import plugin_runner

    monkeypatch.setattr(plugin_runner, "ENVIRON", _PluginsEnviron())


@pytest.fixture(autouse=True)
def _default_machine():
    """This machine's processing settings (src/processing/machine.py) are the
    defaults in every test, never this machine's CLI config; a test sets its own."""
    from src.processing import machine

    machine.use(None)
    yield
    machine.use(None)
