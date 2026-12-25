"""When a program reading a file is given up on (src/processing/given_up.py)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.processing import given_up, machine
from src.processing.failures import cause_of, in_words, own_doing
from src.processing.machine import Machine
from src.processing.video.analysis_proxy import source_pix_fmt
from src.processing.video.audio import audio_tracks
from src.processing.video.clip_extractor import extract_video_frame_detailed
from src.processing.video.ffmpeg_run import StalledError
from src.processing.video.probe import probe_video
from src.processing.workers.exif_extract import extract_exif, extract_exif_many

FOR_EVER = "while :; do :; done"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def here():
    """This machine's limits, in seconds."""
    yield lambda computing=900.0, stuck=300.0: machine.use(
        Machine(file_computing_min=computing / 60, file_stuck_min=stuck / 60))
    machine.use(None)


@pytest.fixture
def reader(tmp_path, monkeypatch):
    """exiftool, ffprobe and ffmpeg replaced by a shell script of these lines."""
    def put(lines: str) -> None:
        folder = tmp_path / "bin"
        folder.mkdir(exist_ok=True)
        for name in ("exiftool", "ffprobe", "ffmpeg"):
            (folder / name).write_text(f"#!/bin/sh\n{lines}\n")
            (folder / name).chmod(0o755)
        monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return put


def test_what_it_says_comes_back_as_it_was_said(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_KEY", "k")
    done = given_up.run(["sh", "-c", "echo out; echo err >&2; echo \"key:$ADMIN_KEY\"; exit 3", "x"])
    assert (done.returncode, done.stdout, done.stderr) == (3, "out\nkey:\n", "err\n")
    with pytest.raises(subprocess.CalledProcessError) as failed:
        given_up.run(["sh", "-c", "echo why >&2; exit 3"], check=True)
    assert (failed.value.cmd[0], failed.value.stderr) == ("sh", "why\n")
    assert len(given_up.run([sys.executable, "-c", "print('x' * 3_000_000)"]).stdout) == 3_000_001
    with pytest.raises(FileNotFoundError):
        given_up.run(["no-such-reader", "a.jpg"])


def test_a_file_that_sends_its_reader_round_in_circles_is_the_files_doing(here) -> None:
    here(computing=1)
    with pytest.raises(subprocess.CalledProcessError) as failed:
        given_up.run(["sh", "-c", FOR_EVER], check=True)
    assert own_doing(failed.value)
    assert cause_of(in_words(failed.value, "a.jpg")) == "Takes too long to read"


def test_a_reader_that_only_takes_long_is_waited_for(here) -> None:
    here(computing=1, stuck=600)
    assert given_up.run(["sh", "-c", "sleep 3; echo done"]).stdout == "done\n"


def test_a_reader_that_computes_nothing_is_stuck_and_that_is_the_storages_doing(here) -> None:
    here(stuck=1)
    start = time.monotonic()
    with pytest.raises(StalledError, match="sleep got stuck") as failed:
        given_up.run(["sleep", "60"])
    assert time.monotonic() - start < 30
    assert not own_doing(failed.value)


def test_a_reader_told_to_stop_says_nothing_of_the_file() -> None:
    with pytest.raises(StalledError, match="told to stop"):
        given_up.run(["sh", "-c", "kill -TERM $$"])


def test_a_reader_a_file_crashes_says_so() -> None:
    done = given_up.run(["sh", "-c", "echo last words >&2; kill -SEGV $$"])
    assert done.returncode < 0
    assert done.stderr == "last words\nit crashed the process reading it (SIGSEGV)"


def test_every_reader_of_details_is_given_up_on(here, reader, tmp_path) -> None:
    here(computing=1)
    reader(FOR_EVER)
    video = FIXTURES / "live.mov"
    for read in (probe_video, audio_tracks, lambda path: extract_exif_many([path])):
        with pytest.raises(subprocess.CalledProcessError) as failed:
            read(video)
        assert failed.value.stderr == "reading it never finished"
    assert not extract_video_frame_detailed(video, tmp_path / "frame.jpg").ok


def test_a_video_a_reader_of_details_got_stuck_on_is_tried_again(here, reader, tmp_path) -> None:
    here(stuck=1)
    reader("exec sleep 60")
    for read in (probe_video, audio_tracks, source_pix_fmt, lambda path: extract_exif_many([path])):
        with pytest.raises(StalledError):
            read(tmp_path / "a.mov")


def test_a_photo_exiftool_never_finishes_or_dies_on_comes_in_without_its_details(here, reader, tmp_path) -> None:
    here(computing=1)
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    for trouble in (FOR_EVER, "kill -KILL $$", "echo '[{'"):
        reader(trouble)
        assert extract_exif(photo) == {}


def test_a_photo_exiftool_got_stuck_on_is_tried_again_not_taken_in_without_its_details(here, reader, tmp_path) -> None:
    here(stuck=1)
    reader("exec sleep 60")
    with pytest.raises(StalledError):
        extract_exif(tmp_path / "a.jpg")
