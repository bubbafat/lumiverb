"""Programs that open a file anyone may have made have no network (src/processing/sandbox.py). Each reader Lumiverb
has is run for real, with a program in its place that tries to get out."""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from src.processing import given_up, sandbox
from src.processing.proxy.photo_process import PhotoError, PhotoProcesses
from src.processing.video import ffmpeg_run
from src.processing.video.audio import AudioTrack, audio_tracks
from src.processing.video.clip_extractor import extract_video_frame_detailed
from src.processing.video.probe import probe_video
from src.processing.video.video_scanner import VideoScanner
from src.processing.workers.exif_extract import extract_exif_many
from src.server import uploaded_video

pytestmark = pytest.mark.fast

FIXTURES = Path(__file__).parent / "fixtures"
MAC = sys.platform == "darwin"

# Tries each way out, and says which worked.
WAYS_OUT = """
import os, socket, sys
def way(name, go):
    try:
        go()
    except OSError:
        return
    print("OUT:" + name)
def local():
    s = socket.socket(socket.AF_UNIX); s.connect(os.environ["A_SOCKET"])
way("tcp", lambda: socket.create_connection(("127.0.0.1", int(os.environ["A_PORT"])), 5))
way("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).connect(("192.0.2.1", 53)))
way("udp6", lambda: socket.socket(socket.AF_INET6, socket.SOCK_DGRAM).connect(("::1", 53)))
way("local", local)
print("tried")
"""


@pytest.fixture
def outside(monkeypatch, tmp_path_factory):
    """Something to reach: a port of this machine's, and a local socket."""
    folder = tmp_path_factory.mktemp("s")
    with socket.create_server(("127.0.0.1", 0)) as server, socket.socket(socket.AF_UNIX) as local:
        monkeypatch.chdir(folder)  # a socket's whole path is often too long
        local.bind("a")
        local.listen()
        monkeypatch.setenv("A_PORT", str(server.getsockname()[1]))
        monkeypatch.setenv("A_SOCKET", "a")
        yield


def _out(said: str) -> set[str]:
    assert "tried" in said
    return {line.removeprefix("OUT:") for line in said.splitlines() if line.startswith("OUT:")}


def test_it_works_here() -> None:
    assert sandbox.works()  # else every test below would pass for nothing


def test_a_program_has_no_way_out(outside) -> None:
    tries = [sys.executable, "-c", WAYS_OUT]
    assert _out(subprocess.run(tries, capture_output=True, text=True).stdout) >= {"tcp", "udp", "local"}
    assert _out(given_up.run(tries).stdout) == set()


def test_ffmpeg_on_nvidias_own_decoder_may_have_local_sockets_only(outside) -> None:
    tries = [sys.executable, "-c", WAYS_OUT]
    shut = sandbox.command(tries, local_sockets=True)
    assert _out(subprocess.run(shut, capture_output=True, text=True).stdout) == (set() if MAC else {"local"})
    for needs, args in ((False, []), (False, ffmpeg_run.hwaccel_args("vulkan")),
                        (False, ffmpeg_run.hwaccel_args("videotoolbox")), (True, ffmpeg_run.hwaccel_args("cuda")),
                        (True, ["-c:v", "h264_nvenc"])):
        assert ffmpeg_run._needs_sockets(["ffmpeg", *args, "-i", "a.mov", "b.mp4"]) is needs


@pytest.mark.skipif(not MAC, reason="on Linux what the service may write is its unit's")
def test_on_a_mac_a_program_writes_only_the_file_it_was_asked_for(tmp_path) -> None:
    asked, other = tmp_path / "asked", tmp_path / "other"
    other.write_text("mine")
    for way in ("ln", "ln -s", "mv"):  # nor another by the name of the one it may
        given_up.run(["sh", "-c", f"{way} '{other}' '{asked}'; echo x > '{asked}'"], writes=asked)
        assert other.read_text() == "mine"
        asked.unlink(missing_ok=True)
    other.unlink()
    write = f"echo x > '{asked}'; echo x > '{other}'"
    given_up.run(["sh", "-c", write], writes=asked)
    assert (asked.exists(), other.exists()) == (True, False)
    asked.unlink()
    given_up.run(["sh", "-c", write])
    assert not asked.exists()


def _tries_to_get_out(photo: Path, *, jpeg_quality: int) -> tuple[bytes, int, int]:
    """In a photo's process, in place of making its preview: what it starts can do no more than it can."""
    return subprocess.run([sys.executable, "-c", WAYS_OUT], capture_output=True, check=True).stdout, 1, 1


def test_the_process_a_photo_is_opened_in_has_no_way_out(outside) -> None:
    with PhotoProcesses(1, make=_tries_to_get_out) as photos:
        assert _out(photos.preview(FIXTURES / "live.heic")[0].decode()) == set()


def _writes(photo: Path, *, jpeg_quality: int) -> tuple[bytes, int, int]:
    """In a photo's process: which of its own folder, the shared temporary one and another it may write in."""
    own = Path(tempfile.gettempdir())
    said = []
    for name, folder in (("own", own), ("shared", own.parent), ("another", photo.parent)):
        with contextlib.suppress(PermissionError):
            (folder / f"lumiverb-test-{os.getpid()}").write_text("x")
            said.append(name)
    return f"{own}\n{' '.join(said)}".encode(), 1, 1


@pytest.mark.skipif(not MAC, reason="on Linux what the service may write is its unit's")
def test_on_a_mac_a_photos_process_writes_only_in_a_folder_of_its_own(tmp_path) -> None:
    with PhotoProcesses(1, make=_writes) as photos:
        own, said = photos.preview(tmp_path / "a.jpg")[0].decode().split("\n")
        assert said == "own" and Path(own).is_dir()
    assert not Path(own).exists()  # gone with it


def test_a_library_that_already_has_threads_is_shut_in_with_them(outside) -> None:
    said = subprocess.run([sys.executable, "-c", f"""
import threading
from src.processing import sandbox
go = threading.Event()
thread = threading.Thread(target=lambda: (go.wait(), exec({WAYS_OUT!r}, {{}})))
thread.start()
sandbox.shut_in()
go.set()
"""], capture_output=True, text=True, cwd=Path(sandbox.__file__).parents[2],
                          env={**os.environ, "A_SOCKET": os.path.join(os.getcwd(), "a")}).stdout
    assert _out(said) == set()


@pytest.mark.parametrize("name", ["live.heic", "live.mov"])
def test_a_real_photo_opens_shut_in(name) -> None:
    with PhotoProcesses(1) as photos:
        if name.endswith(".mov"):
            with pytest.raises(PhotoError):
                photos.preview(FIXTURES / name)
        else:
            jpeg, width, height = photos.preview(FIXTURES / name)
            assert jpeg.startswith(b"\xff\xd8") and width and height


def _playback_duration(path: Path, tmp: Path) -> None:
    from src.server.api.routers import playback

    playback._duration(path)


# Every reader of a file, run for real with its program replaced.
READERS = {
    "probe_video": lambda p, t: probe_video(p),
    "audio_tracks": lambda p, t: audio_tracks(p),
    "exif": lambda p, t: extract_exif_many([p]),
    "a frame": lambda p, t: extract_video_frame_detailed(p, t / "frame.jpg"),
    "ffmpeg_run": lambda p, t: ffmpeg_run.run(["ffmpeg", "-i", str(p), str(t / "out.mp4")]),
    "finding scenes": lambda p, t: list(VideoScanner(p).scan(0.0, 1.0)),
    "an upload": lambda p, t: uploaded_video.probe(p),
    "playback: duration": _playback_duration,
    "the sound, for its words": lambda p, t: _sound(p, t),
}


def _sound(path: Path, tmp: Path) -> None:
    from src.producers.transcript import work

    with patch("src.processing.video.audio.audio_tracks", return_value=[AudioTrack(0, 1, "aac")]):
        work.transcribe(path, None, work_dir=tmp)


@pytest.mark.parametrize("name", READERS)
def test_every_reader_is_started_shut_in(name, monkeypatch, tmp_path) -> None:
    started: list[list[str]] = []
    real = subprocess.Popen

    class Recorded(real):
        def __init__(self, args, *a, **k):
            started.append([str(arg) for arg in args])
            super().__init__(args, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", Recorded)
    with contextlib.suppress(Exception):  # how it went is the reader's own tests'
        READERS[name](FIXTURES / "live.mov", tmp_path)
    readers = [command for command in started if str(FIXTURES / "live.mov") in command]
    assert readers
    for command in readers:
        assert command[3] == os.path.abspath(sandbox.__file__) and command[5] == sandbox.NO_SOCKETS, command


@pytest.fixture
def afresh(monkeypatch):
    monkeypatch.setattr(sandbox, "_works", None)


def test_where_the_system_cant_files_are_read_without_and_the_log_says_so_once(afresh, monkeypatch, caplog) -> None:
    monkeypatch.setattr(sys, "executable", "/usr/bin/false")
    with caplog.at_level(logging.INFO):
        assert not sandbox.works()
        assert not sandbox.works()
    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert sandbox.command(["sh", "-c", "exit 3"])[1:] == ["-c", "exit 3"]


@pytest.mark.parametrize("said", ["false", "0", "Off"])
def test_a_setting_turns_it_off_and_keeps_the_limit_on_computing(afresh, monkeypatch, caplog, outside, said) -> None:
    monkeypatch.setenv(sandbox.SETTING, said)
    with caplog.at_level(logging.INFO):
        assert "tcp" in _out(given_up.run([sys.executable, "-c", WAYS_OUT]).stdout)
    assert [r.levelname for r in caplog.records] == ["INFO"]
    limit = "import resource; print(resource.getrlimit(resource.RLIMIT_CPU)[0])"
    assert given_up.run([sys.executable, "-c", limit]).stdout == "900\n"
