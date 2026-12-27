"""The face process ends itself when it's let go of (src/producers/faces/detect.py), so that the files CoreML made
go with its model; one that's stuck is killed; what killed ones left is cleared before the next starts
(src/processing/workers/faces/coreml_leftovers.py). Real processes, with a stand-in for the model but in the last test."""

from __future__ import annotations

import multiprocessing as mp
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.processing.workers.faces import coreml_leftovers as leftovers
from src.producers.faces import detect
from src.producers.faces.detect import FaceDetector

FACE = (Path(__file__).resolve().parents[1] / "clients/lumiverb-app/Sources/LumiverbKit/Tests/LumiverbKitTests"
        / "Fixtures/face_single.jpg")
UUID = "036CE4AD-32DB-4854-BF27-2EF144D47A4E"


class Model:
    """A model with a file of its own, deleted as the model goes: what ONNX Runtime does with CoreML's."""

    def __init__(self, file: str) -> None:
        self.file = Path(file)
        self.file.write_text("x")

    def __del__(self) -> None:
        self.file.unlink()


def load(file: str) -> int:
    detect._PROVIDER = Model(file)
    return os.getpid()


def load_and_work(file: str, stuck: bool) -> None:
    if stuck:  # deep in a model: SIGTERM is never heard
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    load(file)
    time.sleep(600)


@pytest.fixture
def detector():
    detector = FaceDetector(500)
    detector._pool = detector._new_pool()
    yield detector
    detector.close()


def _until(true) -> None:
    deadline = time.monotonic() + 60
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.02)


@pytest.mark.fast
@pytest.mark.parametrize("how", ["idle", "stopping", "the server's stop first"])
def test_a_process_let_go_of_takes_its_models_files_with_it(detector, tmp_path, how, caplog):
    file = tmp_path / "model"
    pid = detector._pool.apply(load, (str(file),))
    assert file.exists()
    if how == "the server's stop first":
        os.kill(pid, signal.SIGTERM)
    assert detector.close_if_idle() if how == "idle" else detector.close()
    assert not file.exists()
    assert not caplog.records, "it ended by itself, and its pool with it"


@pytest.mark.fast
def test_so_does_one_in_the_middle_of_a_photo(detector, tmp_path):
    file = tmp_path / "model"
    detector._pool.apply_async(load_and_work, (str(file), False))
    _until(file.exists)
    assert detector.close()
    assert not file.exists()


@pytest.mark.fast
def test_a_stuck_one_is_killed(detector, tmp_path):
    file = tmp_path / "model"
    detector._pool.apply_async(load_and_work, (str(file), True))
    _until(file.exists)
    pool, detector._pool = detector._pool, None
    process = pool._pool[0]
    detect._let_go(pool, within=0.5)
    assert process.exitcode == -signal.SIGKILL
    assert file.exists(), "killed: what it left is the next one's to clear"


@pytest.mark.fast
def test_one_killed_while_it_waits_for_a_photo_holds_no_one_up(detector, tmp_path, caplog):
    # It held the pool's lock: terminate() then waits for good.
    pid = detector._pool.apply(load, (str(tmp_path / "model"),))
    os.kill(pid, signal.SIGKILL)
    pool, detector._pool = detector._pool, None
    before = time.monotonic()
    detect._let_go(pool, within=0.5)
    assert time.monotonic() - before < 30
    _until(lambda: not any(p.is_alive() for p in pool._pool))
    assert "left its pool waiting" in caplog.text


def _left_by(pid: int, folder: Path, ending: str = "mlmodelc") -> Path:
    path = folder / f"onnxruntime-{UUID}-{pid}-000049DF9C0BE781.model.{ending}"
    if ending == "mlmodelc":
        (path / "weights").mkdir(parents=True)
        (path / "weights" / "weight.bin").write_bytes(b"x" * 100)
    else:
        path.write_bytes(b"x")
    return path


@pytest.fixture
def gone() -> int:
    """The id of a process that has ended."""
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    return ended.pid


@pytest.mark.fast
def test_what_killed_processes_left_is_cleared_and_nothing_else(tmp_path, gone):
    theirs = [_left_by(gone, tmp_path), _left_by(gone, tmp_path, "mlmodel")]
    kept = [_left_by(os.getpid(), tmp_path), _left_by(1, tmp_path, "mlmodel"),
            tmp_path / f"onnxruntime-{gone}.log", tmp_path / f"mine-{theirs[0].name}"]
    for file in kept[2:]:
        file.write_text("x")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    kept.append(tmp_path / theirs[0].name.replace("781.model", "782.model"))
    kept[-1].symlink_to(elsewhere)
    assert leftovers.clear(tmp_path) == 2
    assert not any(p.exists() for p in theirs)
    assert all(p.exists() for p in [*kept, elsewhere])
    assert leftovers.clear(tmp_path) == 0


@pytest.mark.fast
def test_a_folder_that_cant_be_read_stops_no_one(tmp_path):
    assert leftovers.clear(tmp_path / "none") == 0


@pytest.mark.fast
def test_one_that_cant_be_deleted_doesnt_keep_the_rest(tmp_path, gone, monkeypatch):
    stuck, other = _left_by(gone, tmp_path), _left_by(gone, tmp_path, "mlmodel")
    _left_by(10**30, tmp_path)  # no process's number
    monkeypatch.setattr(leftovers.shutil, "rmtree", lambda path: (_ for _ in ()).throw(PermissionError(path)))
    assert leftovers.clear(tmp_path) == 1
    assert stuck.exists() and not other.exists()


@pytest.mark.fast
def test_they_are_cleared_before_a_process_starts(monkeypatch):
    done: list[str] = []
    monkeypatch.setattr(leftovers, "clear", lambda: done.append("cleared"))
    monkeypatch.setattr(mp, "get_context", lambda how: done.append(how) or mp)
    monkeypatch.setattr(mp, "Pool", lambda *a, **kw: done.append("started"))
    FaceDetector(500)._new_pool()
    assert done == ["cleared", "spawn", "started"]


@pytest.mark.ai
@pytest.mark.skipif(sys.platform != "darwin", reason="CoreML is macOS's")
def test_the_real_model_leaves_nothing():
    from src.processing.workers.faces.insightface_provider import model_available

    if not model_available():
        pytest.skip("InsightFace's buffalo_l isn't downloaded")
    folder = leftovers._users_temporary_folder()
    detector = FaceDetector(500)
    try:
        assert "error" not in detector.detect(FACE.read_bytes(), {})
        pid = detector._pool._pool[0].pid
        made = [p.name for p in folder.iterdir() if f"-{pid}-" in p.name]
        assert made and all(leftovers._NAME.fullmatch(n) for n in made), "ONNX Runtime names them another way now"
        assert detector.close_if_idle()
    finally:
        detector.close()
    assert not [p.name for p in folder.iterdir() if f"-{pid}-" in p.name]
