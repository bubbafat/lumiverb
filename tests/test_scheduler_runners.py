"""Running one job of a producer's (ADR-016 phase 4).

Every producer's work goes through one runner (src/producers/runner.py):
the producer makes a clip's artifact and saves it; the runner owns
stopping, saving (no NUL), and whose an error is (#70: the clip's is
charged now, the API or its database away charges nothing, anything else
is a crash, counted). The AI machines' trouble goes through their guard,
which charges no clip for it.
"""

from __future__ import annotations

import contextlib
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.processing.api import LumiverbAPIError
from src.processing.machine import Machine
from src.processing.producer_settings import ProducerSettings
from src.producers import runner
from src.producers.runner import NOT_TRIED, Crashed, run
from src.server.scheduler import runners
from src.server.scheduler.dispatch import Job
from src.server.scheduler.inputs import Inputs
from src.server.storage.store import Unavailable

SHA = "sha256:" + "a" * 64

pytestmark = pytest.mark.fast


class FakeAccount:
    def __init__(self, tmp_path: Path) -> None:
        self.tenant_id = "t1"
        self.client = MagicMock()
        self.client.base_url, self.client.token = "http://api", "lv_key"
        self.producers = ProducerSettings(None)
        self.failures = MagicMock()
        self.vision = MagicMock()
        self.vision.model = "qwen3-vl:8b-instruct"
        self.vision.charges.return_value = True
        self.transcripts = MagicMock()
        self.transcripts.model = "small"
        self.transcripts.charges.return_value = True
        self.clip = MagicMock()
        self.clip.model = "ViT-B-32"
        self.clip.charges.return_value = True
        self.faces = MagicMock()
        self.faces.model = "buffalo_l"
        self.faces.charges.return_value = True
        # The built-in machine alone: the scheduler's face process, models' (a stand-in).
        from src.processing.faces_guard import BuiltInFaces

        self.faces.detector.side_effect = BuiltInFaces
        self.analysis_cache = MagicMock()  # held: what get says, as the cache holds it for the block
        self.analysis_cache.held.side_effect = lambda asset_id: contextlib.nullcontext(self.analysis_cache.get(asset_id))
        self.machine = Machine(analysis_proxy_decoder="cpu", gpu_decodes=0)
        self.roots = {"lib_1": tmp_path}
        self.cache = MagicMock()
        self.cache.path = tmp_path / "proxies"
        self.models = MagicMock()
        self.stopping = threading.Event()
        self.gone: list[str] = []
        self.to_send: dict[str, tuple[int, int]] = {}
        # Not beside the API's Store: inputs come from the caches above (inputs.py).
        self.inputs = Inputs(self, None)

    def to_upload(self, library_id: str, files: int, size: int) -> None:
        self.to_send[library_id] = (files, size)

    def guard(self, job: str):
        return {"vision": self.vision, "transcripts": self.transcripts, "clip": self.clip, "faces": self.faces}[job]

    def originals(self, library_id: str):
        """The library's originals in its folder in roots (the latest look)."""
        from src.processing.originals import Folder

        root = self.roots.get(library_id)
        return None if root is None else Folder(root, library_id)

    def unreachable(self, library_id: str) -> None:
        self.gone.append(library_id)
        self.roots[library_id] = None

    def storage_gone(self, library_id: str) -> bool:
        """As the account looks (an empty or missing folder is gone)."""
        root = self.roots.get(library_id)
        return root is None or not root.is_dir() or not any(root.iterdir())

    def proxy_cache(self, library_id: str):
        return self.cache

    def vision_provider(self):
        return "provider", self.vision.model

    def transcriber(self):
        return "transcriber"


def _job(kind: str, *ids: str, **extra) -> Job:
    return Job("t1", kind, 3, tuple({"asset_id": i, "library_id": "lib_1", "rel_path": f"{i}.jpg", "content_hash": SHA,
                                     **extra} for i in ids))


def _run(acct: FakeAccount, kind: str, *ids: str, **extra):
    """What the scheduler runs for the kind (its producer's work, through the runner)."""
    return runners.runners()[kind](acct, _job(kind, *ids, **extra))


@pytest.fixture
def acct(tmp_path: Path) -> FakeAccount:
    return FakeAccount(tmp_path)


def _posted(acct: FakeAccount) -> dict[str, dict]:
    return {c.args[0]: c.kwargs.get("json") for c in acct.client.post.call_args_list}


def _item_posted(acct: FakeAccount, route: str) -> tuple[dict, dict]:
    """(the one item, the batch's lineage) a batch route was sent."""
    body = _posted(acct)[route]
    [item] = body["items"]
    return item, body["lineage"]


def _charged(acct: FakeAccount) -> list[tuple[str, str]]:
    return [c.args[:2] for c in acct.failures.add.call_args_list]


# ---------------------------------------------------------------------------
# Each producer's work: made, and saved with its lineage
# ---------------------------------------------------------------------------


def test_a_description_is_saved_with_its_lineage(acct, monkeypatch) -> None:
    monkeypatch.setattr("src.producers.vision.work.describe_clip", lambda **kw: {
        "asset_id": kw["asset_id"], "model_id": kw["model"], "model_version": "1",
        "description": "a dog on a beach", "tags": ["dog"]})
    assert _run(acct, "lumiverb.image.description", "ast_1") is None
    # The batch route, one clip: search is left to the upkeep sweep, not committed per clip.
    item, lineage = _item_posted(acct, "/v1/assets/batch-vision")
    assert item["description"] == "a dog on a beach" and item["asset_id"] == "ast_1"
    assert item["source_hash"] == SHA
    assert lineage == acct.producers.lineage("lumiverb.image.description", None,
                                             used=acct.producers.with_model("lumiverb.image.description", acct.vision.model))


def test_a_description_that_fails_goes_through_the_machines_guard(acct, monkeypatch) -> None:
    error = RuntimeError("machine gone")
    monkeypatch.setattr("src.producers.vision.work.describe_clip", MagicMock(side_effect=error))
    acct.vision.charges.return_value = False  # the machines' trouble: it waits, uncharged
    assert _run(acct, "lumiverb.image.description", "ast_1") == ["ast_1"]
    acct.vision.charges.assert_called_once_with(error)
    acct.failures.add.assert_not_called()
    acct.vision.charges.return_value = True  # the clip's: charged
    assert _run(acct, "lumiverb.image.description", "ast_2") is None
    assert _charged(acct) == [("lumiverb.image.description", "ast_2")]
    acct.client.post.assert_not_called()


def test_no_proxy_on_the_server_either_goes_to_the_guard(acct) -> None:
    """Not in the cache, and the server's says 404: nothing to describe, and the guard decides."""
    acct.cache.get.return_value = None
    acct.client.get.side_effect = LumiverbAPIError("not_found", "no proxy", 404)
    assert _run(acct, "lumiverb.image.description", "ast_1") is None
    assert "no description" in str(acct.vision.charges.call_args.args[0])
    assert _charged(acct) == [("lumiverb.image.description", "ast_1")]


@pytest.mark.parametrize("status, outcome", [(503, "waits"), (500, "crash")])
def test_the_servers_proxy_failing_otherwise_is_judged_by_whose(acct, status, outcome) -> None:
    acct.cache.get.return_value = None
    acct.client.get.side_effect = LumiverbAPIError("e", "x", status)
    if outcome == "crash":
        with pytest.raises(Crashed):
            _run(acct, "lumiverb.image.description", "ast_1")
    else:
        assert _run(acct, "lumiverb.image.description", "ast_1") == ["ast_1"]
    acct.vision.charges.assert_not_called()
    acct.failures.add.assert_not_called()


def test_text_in_an_image_is_saved_with_its_lineage(acct, monkeypatch) -> None:
    monkeypatch.setattr("src.producers.ocr.work.read_text", lambda **kw: {"asset_id": kw["asset_id"],
                                                                          "ocr_text": "STOP"})
    _run(acct, "lumiverb.image.text", "ast_1")
    body = _posted(acct)["/v1/assets/batch-ocr"]
    assert body["items"] == [{"asset_id": "ast_1", "ocr_text": "STOP", "source_hash": SHA}]
    assert body["model_id"] == acct.vision.model and body["lineage"]["producer"] == "lumiverb.image.text"


def test_no_text_result_is_judged_by_the_guard(acct, monkeypatch) -> None:
    monkeypatch.setattr("src.producers.ocr.work.read_text", lambda **kw: None)
    acct.vision.charges.return_value = False
    assert _run(acct, "lumiverb.image.text", "ast_3") == ["ast_3"]
    assert "no OCR result" in str(acct.vision.charges.call_args.args[0])


def test_a_clip_embedding_is_saved_with_its_lineage(acct) -> None:
    # Whichever of the CLIP job's machines is free makes it (ADR-022): here, a stand-in for the guard's.
    acct.cache.get.return_value = b"the preview"
    acct.clip.embedder.return_value.embed.return_value = {
        "vector": [0.1, 0.2], "model_id": "clip", "model_version": "ViT-B-32-openai"}
    _run(acct, "lumiverb.image.likeness", "ast_1")
    item, lineage = _item_posted(acct, "/v1/assets/batch-embeddings")
    assert item["vector"] == [0.1, 0.2] and item["source_hash"] == SHA
    assert (item["model_id"], item["model_version"]) == ("clip", "ViT-B-32-openai")
    assert lineage["producer"] == "lumiverb.image.likeness"
    # The built-in machine's model is the scheduler's.
    acct.clip.embedder.assert_called_once_with(acct.models)
    acct.clip.embedder.return_value.embed.assert_called_once_with(b"the preview")


def test_the_gpu_running_out_of_memory_charges_no_clip(acct) -> None:
    from src.processing.workers.embeddings.base import EmbeddingError

    def embed(image):
        if embed.calls == 1:
            raise EmbeddingError("Out of memory: CUDA out of memory. Tried to allocate 20.00 MiB", endpoint_fault=True)
        embed.calls += 1
        return {"vector": [0.1], "model_id": "clip", "model_version": "ViT-B-32-openai"}

    embed.calls = 0
    acct.cache.get.return_value = b"the preview"
    acct.clip.embedder.return_value.embed.side_effect = embed
    assert _run(acct, "lumiverb.image.likeness", "ast_1", "ast_2") == ["ast_2"]
    acct.failures.add.assert_not_called()


def test_a_vector_made_with_another_model_isnt_saved(acct) -> None:
    acct.cache.get.return_value = b"the preview"
    acct.clip.embedder.return_value.embed.return_value = {
        "vector": [0.1], "model_id": "clip", "model_version": "ViT-L-14-laion2b"}
    acct.clip.charges.return_value = False  # the machine's: it served another model under the name
    assert _run(acct, "lumiverb.image.likeness", "ast_1") == ["ast_1"]  # it waits, uncharged
    assert not [c for c in acct.client.post.call_args_list if c.args and c.args[0] == "/v1/assets/batch-embeddings"]
    acct.failures.add.assert_not_called()

def test_a_probe_runs_on_the_librarys_storage_and_saves_the_facet(acct, monkeypatch, tmp_path) -> None:
    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    seen = []
    monkeypatch.setattr("src.processing.video.probe.probe_video",
                        lambda source: seen.append(source) or MagicMock(to_dict=lambda: {"duration_sec": 2.0}))
    assert _run(acct, "lumiverb.video.format", "ast_1") is None
    assert seen == [tmp_path / "ast_1.jpg"]
    body = acct.client.put.call_args.kwargs["json"]
    assert acct.client.put.call_args.args[0] == "/v1/assets/ast_1/video-facet"
    assert body["duration_sec"] == 2.0 and body["lineage"]["producer"] == "lumiverb.video.format"
    assert body["lineage"]["source_hash"] == SHA


def test_a_probe_that_ffprobe_cant_read_is_the_clips(acct, monkeypatch, tmp_path) -> None:
    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    monkeypatch.setattr("src.processing.video.probe.probe_video", MagicMock(side_effect=ValueError("invalid data")))
    assert _run(acct, "lumiverb.video.format", "ast_1") is None
    assert _charged(acct) == [("lumiverb.video.format", "ast_1")]


@pytest.mark.parametrize("error", [FileNotFoundError(2, "No such file or directory: 'ffprobe'"),
                                   OSError(5, "Input/output error")])
def test_a_probe_this_machine_cant_run_is_a_crash_not_the_clips(acct, monkeypatch, tmp_path, error) -> None:
    """Review: OSError was the clip's, so no ffprobe or the mount's EIO charged
    every video at once. It's a crash: counted, uncharged."""
    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    monkeypatch.setattr("src.processing.video.probe.probe_video", MagicMock(side_effect=error))
    with pytest.raises(Crashed) as crashed:
        _run(acct, "lumiverb.video.format", "ast_1")
    assert crashed.value.asset_ids == ["ast_1"]
    acct.failures.add.assert_not_called()


def test_a_probe_ffprobe_refuses_is_the_clips(acct, monkeypatch, tmp_path) -> None:
    import subprocess

    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    monkeypatch.setattr("src.processing.video.probe.probe_video",
                        MagicMock(side_effect=subprocess.CalledProcessError(1, "ffprobe")))
    assert _run(acct, "lumiverb.video.format", "ast_1") is None
    assert _charged(acct) == [("lumiverb.video.format", "ast_1")]


def test_probing_waits_while_the_storage_is_away(acct, monkeypatch) -> None:
    probe = MagicMock()
    monkeypatch.setattr("src.processing.video.probe.probe_video", probe)
    acct.roots = {}
    assert _run(acct, "lumiverb.video.format", "ast_1") == NOT_TRIED
    probe.assert_not_called()
    acct.failures.add.assert_not_called()
    assert acct.gone == ["lib_1"]  # storage work there waits for the next look


def test_a_file_gone_from_reachable_storage_waits_for_its_scan(acct, tmp_path) -> None:
    (tmp_path / "other.mov").write_bytes(b"x")  # the storage is there; this file isn't
    assert _run(acct, "lumiverb.video.format", "ast_1") == ["ast_1"]
    assert _run(acct, "lumiverb.video.analysis_proxy", "ast_2") == ["ast_2"]
    assert acct.gone == []


def test_storage_that_went_away_since_the_last_look_isnt_tried(acct, tmp_path) -> None:
    # Review round 2: an unmounted share is an empty folder; every file in it
    # read as missing, held an hour each.
    assert _run(acct, "lumiverb.video.format", "ast_1") == NOT_TRIED
    assert acct.gone == ["lib_1"]
    acct.roots = {"lib_1": tmp_path / "gone"}
    assert _run(acct, "lumiverb.video.analysis_proxy", "ast_2") == NOT_TRIED


def test_rendering_uses_the_servers_settings_and_this_machines_decoder(acct, monkeypatch, tmp_path) -> None:
    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    used = []

    def render(source, dest, settings):
        used.append(settings)
        dest.write_bytes(b"mp4")

    monkeypatch.setattr("src.processing.video.analysis_proxy.render_analysis_proxy", render)
    sent = _sends(monkeypatch)
    assert _run(acct, "lumiverb.video.analysis_proxy", "ast_1") is None
    [settings] = used
    assert settings.decoder == "cpu" and settings.gpu_decodes == 0
    assert settings.max_edge == acct.producers.settings("lumiverb.video.analysis_proxy")["max_edge"]
    # Sent in chunks (ADR-018 decision 9), the render as a path from the job's scratch.
    [(asset_id, artifact, body, lineage)] = sent
    assert (asset_id, artifact, body) == ("ast_1", "lumiverb.video.analysis_proxy", b"mp4")
    assert lineage["producer"] == "lumiverb.video.analysis_proxy"
    acct.analysis_cache.put.assert_called_once()


def _sends(monkeypatch) -> list[tuple]:
    """What's sent in chunks (src/processing/uploads.py send): each clip, artifact, file's bytes and lineage."""
    sent: list[tuple] = []

    def send(client, asset_id, artifact, path, lineage, **kw):
        sent.append((asset_id, artifact, path.read_bytes(), lineage))
        return {"key": "k", "sha256": "s", "duration_sec": 1.0}

    monkeypatch.setattr("src.processing.uploads.send", send)
    return sent


def test_a_render_that_fails_is_the_clips_and_leaves_nothing(acct, monkeypatch, tmp_path) -> None:
    from src.processing.video.analysis_proxy import RenderError

    (tmp_path / "ast_1.jpg").write_bytes(b"x")

    dests = []

    def render(source, dest, settings):
        dests.append(dest)
        dest.write_bytes(b"half")
        raise RenderError("ffmpeg exit 1")

    monkeypatch.setattr("src.processing.video.analysis_proxy.render_analysis_proxy", render)
    assert _run(acct, "lumiverb.video.analysis_proxy", "ast_1") is None
    assert _charged(acct) == [("lumiverb.video.analysis_proxy", "ast_1")]
    [dest] = dests
    assert dest.parent.parent == runner.scratch_root(), "rendered in the job's scratch"
    assert not dest.parent.exists()
    acct.client.post.assert_not_called()


def _renders(monkeypatch) -> list[Path]:
    """Renders that write their file; the files they were told to write."""
    dests: list[Path] = []

    def render(source, dest, settings):
        dests.append(dest)
        dest.write_bytes(b"mp4")

    monkeypatch.setattr("src.processing.video.analysis_proxy.render_analysis_proxy", render)
    return dests


def test_an_upload_that_fails_leaves_nothing_in_the_cache(acct, monkeypatch, tmp_path) -> None:
    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    dests = _renders(monkeypatch)
    acct.client.post.side_effect = LumiverbAPIError("bad", "refused", 422)
    assert _run(acct, "lumiverb.video.analysis_proxy", "ast_1") is None
    assert _charged(acct) == [("lumiverb.video.analysis_proxy", "ast_1")]
    acct.analysis_cache.put.assert_not_called()
    [dest] = dests
    assert not dest.exists() and not dest.parent.exists(), "the render went with the job's scratch"


def test_an_analysis_proxys_lineage_leaves_out_this_machines_way_of_rendering(acct, monkeypatch, tmp_path) -> None:
    from src.processing.video.analysis_proxy import AnalysisProxySettings

    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    _renders(monkeypatch)
    sent = _sends(monkeypatch)
    hashes = []
    for encoder, decoder, gpus in (("libx264", "cpu", 0), ("h264_nvenc", "cuda", 2)):
        acct.machine = Machine(analysis_proxy_encoder=encoder, analysis_proxy_decoder=decoder, gpu_decodes=gpus)
        sent.clear()
        _run(acct, "lumiverb.video.analysis_proxy", "ast_1")
        hashes.append(sent[-1][3]["settings_hash"])
    settings = AnalysisProxySettings.for_producer(acct.producers.settings("lumiverb.video.analysis_proxy"), "libx264")
    assert hashes == [acct.producers.lineage("lumiverb.video.analysis_proxy", SHA, used=settings.output())["settings_hash"]] * 2


def test_a_transcript_is_saved_with_its_lineage(acct, monkeypatch, tmp_path) -> None:
    acct.analysis_cache.get.return_value = tmp_path / "a.mp4"
    heard = MagicMock(return_value=("1\n00:00:00,000 --> 00:00:01,000\nhola\n", "es"))
    monkeypatch.setattr("src.producers.transcript.work.transcribe", heard)
    assert _run(acct, "lumiverb.video.transcript", "ast_1") is None
    assert heard.call_args.args == (tmp_path / "a.mp4", "transcriber", 500)
    work_dir = heard.call_args.kwargs["work_dir"]
    assert work_dir.parent.parent == runner.scratch_root(), "its WAVs in the job's scratch"
    assert not work_dir.parent.exists()
    body = _posted(acct)["/v1/assets/ast_1/transcript"]
    assert body["language"] == "es" and body["source"] == "whisper"
    assert body["lineage"]["producer"] == "lumiverb.video.transcript"


def test_a_transcripts_lineage_says_its_model(acct, monkeypatch, tmp_path) -> None:
    acct.analysis_cache.get.return_value = tmp_path / "a.mp4"
    monkeypatch.setattr("src.producers.transcript.work.transcribe", lambda *a, **kw: ("", ""))
    _run(acct, "lumiverb.video.transcript", "ast_1")
    lineage = _posted(acct)["/v1/assets/ast_1/transcript"]["lineage"]
    assert lineage == acct.producers.lineage("lumiverb.video.transcript", SHA, used=acct.producers.with_model("lumiverb.video.transcript", "small"))
    assert lineage != acct.producers.lineage("lumiverb.video.transcript", SHA,
                                             used=acct.producers.with_model("lumiverb.video.transcript", "large-v3"))


def test_this_machines_trouble_transcribing_is_a_crash(acct, monkeypatch, tmp_path) -> None:
    acct.analysis_cache.get.return_value = tmp_path / "a.mp4"
    monkeypatch.setattr("src.producers.transcript.work.transcribe",
                        MagicMock(side_effect=FileNotFoundError(2, "No such file or directory: 'ffmpeg'")))
    with pytest.raises(Crashed):
        _run(acct, "lumiverb.video.transcript", "ast_1")
    acct.failures.add.assert_not_called()


def test_the_machines_trouble_with_a_transcript_charges_no_clip(acct, monkeypatch, tmp_path) -> None:
    from src.processing.workers.transcripts.base import TranscriptError

    acct.analysis_cache.get.return_value = tmp_path / "a.mp4"
    error = TranscriptError("speaches broke off", endpoint_fault=True)
    monkeypatch.setattr("src.producers.transcript.work.transcribe", MagicMock(side_effect=error))
    acct.transcripts.charges.return_value = False
    assert _run(acct, "lumiverb.video.transcript", "ast_1") == ["ast_1"]
    acct.transcripts.charges.assert_called_once_with(error)
    acct.failures.add.assert_not_called()


def test_a_transcript_that_could_not_be_tried_is_a_failure(acct, monkeypatch, tmp_path) -> None:
    acct.analysis_cache.get.return_value = tmp_path / "a.mp4"
    monkeypatch.setattr("src.producers.transcript.work.transcribe", lambda *a, **kw: None)
    _run(acct, "lumiverb.video.transcript", "ast_1")
    assert acct.failures.add.call_args.args == ("lumiverb.video.transcript", "ast_1", "transcription failed (see the log)")


def test_a_transcript_whose_analysis_copy_cant_be_read_is_a_failure(acct) -> None:
    acct.analysis_cache.get.return_value = None
    _run(acct, "lumiverb.video.transcript", "ast_1")
    assert _charged(acct) == [("lumiverb.video.transcript", "ast_1")]


# ---------------------------------------------------------------------------
# Saving: once stopping nothing more; whose an error is, one rule
# ---------------------------------------------------------------------------


def test_once_stopping_nothing_more_is_made_or_saved(acct, monkeypatch, tmp_path) -> None:
    # A stop (an update, a reboot) kills ffmpeg mid-clip; what a job made of
    # that mustn't be saved as the clip's (an empty transcript, for good).
    describe = MagicMock()
    monkeypatch.setattr("src.producers.vision.work.describe_clip", describe)
    acct.stopping.set()
    assert _run(acct, "lumiverb.image.description", "ast_1") == NOT_TRIED
    assert _run(acct, "lumiverb.video.transcript", "ast_2") == NOT_TRIED
    assert _run(acct, "lumiverb.video.format", "ast_3") == NOT_TRIED
    describe.assert_not_called()
    acct.client.post.assert_not_called()


def test_probe_and_render_save_nothing_once_stopping(acct, monkeypatch, tmp_path) -> None:
    """Review (Oct 9): probe and render saved after the scheduler said stop."""
    (tmp_path / "ast_1.jpg").write_bytes(b"x")

    def probe_video(source):
        acct.stopping.set()  # the stop comes while the clip is probed
        return MagicMock(to_dict=lambda: {"duration_sec": 1.0})

    monkeypatch.setattr("src.processing.video.probe.probe_video", probe_video)
    assert _run(acct, "lumiverb.video.format", "ast_1") == NOT_TRIED
    acct.client.put.assert_not_called()
    acct.failures.add.assert_not_called()


@pytest.mark.parametrize("status, outcome", [(422, "charged"), (503, "waits"), (500, "crash")])
def test_a_save_error_is_judged_like_every_producers(acct, monkeypatch, tmp_path, status, outcome) -> None:
    """One rule for errors saving (runner.whose): the clip's (the API refused
    it) is charged; the API or its database away waits; anything else is a
    crash, counted by the service (Crashed)."""
    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    monkeypatch.setattr("src.processing.video.probe.probe_video", lambda source: MagicMock(to_dict=lambda: {}))
    acct.client.put.side_effect = LumiverbAPIError("e", "saving failed", status)
    if outcome == "crash":
        with pytest.raises(Crashed) as crashed:
            _run(acct, "lumiverb.video.format", "ast_1")
        assert crashed.value.asset_ids == ["ast_1"]
    else:
        assert _run(acct, "lumiverb.video.format", "ast_1") == (None if outcome == "charged" else ["ast_1"])
    assert _charged(acct) == ([("lumiverb.video.format", "ast_1")] if outcome == "charged" else [])


def test_whose_an_error_is() -> None:
    import httpx

    assert runner.whose(LumiverbAPIError("bad", "x", 400)) == "clip"
    assert runner.whose(LumiverbAPIError("too_big", "x", 413)) == "clip"
    assert runner.whose(LumiverbAPIError("unavailable", "x", 503)) == "transient"
    assert runner.whose(LumiverbAPIError("not_found", "x", 404)) == "crash"  # one that keeps coming is counted
    assert runner.whose(httpx.ConnectError("refused")) == "transient"
    assert runner.whose(LumiverbAPIError("internal", "x", 500)) == "crash"
    assert runner.whose(RuntimeError("boom")) == "crash"


def _answers(acct, *gone: str) -> None:
    """The API as it answers for a clip out of sight: 404 to whatever is saved for it, and to itself."""

    def asked(path, **kwargs):
        if any(asset_id in path for asset_id in gone):
            raise LumiverbAPIError("not_found", "Asset not found", 404)
        return MagicMock()

    acct.client.get.side_effect = acct.client.put.side_effect = asked


def test_a_clip_gone_while_its_worked_on_is_no_crash_and_the_rest_go_on(acct, monkeypatch, tmp_path, caplog) -> None:
    """A Live Photo's video goes out of sight once it's paired with its photo, whatever is being made for it. Two in
    a row counted as crashes, which put the rest of the job off for an hour."""
    ids = ("ast_1", "ast_2", "ast_3")
    for asset_id in ids:
        (tmp_path / f"{asset_id}.jpg").write_bytes(b"x")
    monkeypatch.setattr("src.processing.video.probe.probe_video", lambda source: MagicMock(to_dict=lambda: {}))
    _answers(acct, "ast_1", "ast_2")
    with caplog.at_level("INFO"):
        assert _run(acct, "lumiverb.video.format", *ids) is None
    assert [c.args[0] for c in acct.client.put.call_args_list][-1] == "/v1/assets/ast_3/video-facet"
    assert _charged(acct) == []
    assert [r.levelname for r in caplog.records if "gone" in r.message] == ["INFO", "INFO"]
    assert not any(r.exc_info for r in caplog.records), "one line each, no traceback"


def test_so_is_one_gone_before_it_could_be_made(acct) -> None:
    class Asks(runner.Work):
        artifact = "lumiverb.location.guess"

        def make(self, clip):
            self.acct.client.get(f"/v1/assets/locations/context/{clip['asset_id']}")

    _answers(acct, "ast_1")
    assert run(Asks, acct, _job("lumiverb.location.guess", "ast_1")) is None


def test_a_404_about_a_clip_thats_there_is_still_a_crash(acct, monkeypatch, tmp_path) -> None:
    (tmp_path / "ast_1.jpg").write_bytes(b"x")
    monkeypatch.setattr("src.processing.video.probe.probe_video", lambda source: MagicMock(to_dict=lambda: {}))
    acct.client.put.side_effect = LumiverbAPIError("not_found", "Not Found", 404)
    for clip in (None, LumiverbAPIError("unavailable", "x", 503)):  # it's there; nobody can say
        acct.client.get.side_effect = clip
        with pytest.raises(Crashed):
            _run(acct, "lumiverb.video.format", "ast_1")


def test_this_machines_trouble_saving_isnt_the_clips(acct, monkeypatch, tmp_path) -> None:
    (tmp_path / "ast_1.jpg").write_bytes(b"x")

    def render(source, dest, settings):
        dest.write_bytes(b"mp4")

    monkeypatch.setattr("src.processing.video.analysis_proxy.render_analysis_proxy", render)
    acct.analysis_cache.put.side_effect = OSError(28, "No space left on device")
    with pytest.raises(Crashed):  # counted, uncharged
        _run(acct, "lumiverb.video.analysis_proxy", "ast_1")
    acct.failures.add.assert_not_called()


def test_work_saves_through_a_client_that_refuses_once_stopping_and_sends_no_nul(acct) -> None:
    client = runner.Saving(acct.client, acct.stopping)
    client.post("/v1/assets/ast_1/x", json={"d": "a\x00b"})
    assert acct.client.post.call_args.kwargs["json"] == {"d": "ab"}
    acct.stopping.set()
    with pytest.raises(runner.Stopped):
        client.post("/v1/assets/ast_1/x")
    assert acct.client.post.call_count == 1


def test_clips_the_api_refuses_together_are_saved_one_by_one(acct) -> None:
    """A batch the API refuses (one bad clip) is saved one clip at a time:
    only the clip it refuses is charged."""

    class Two(runner.Work):
        artifact = "lumiverb.image.faces"
        together = True

        def make(self, clip):
            return clip["asset_id"]

        def save(self, client, made):
            ids = [m for _, m in made]
            if "ast_bad" in ids:
                raise LumiverbAPIError("bad", "no", 422)
            client.post("/saved", json=ids)

    assert run(Two, acct, _job("lumiverb.image.faces", "ast_1", "ast_bad", "ast_3")) is None
    assert [c.kwargs["json"] for c in acct.client.post.call_args_list] == [["ast_1"], ["ast_3"]]
    assert _charged(acct) == [("lumiverb.image.faces", "ast_bad")]


def test_two_clips_crashing_in_a_row_leave_the_rest_waiting(acct) -> None:
    """A hung GPU kills every process: trying each of 25 clips alone would hold
    the GPU for hours."""

    class Dies(runner.Work):
        artifact = "lumiverb.image.faces"

        def make(self, clip):
            raise runner.Died("device hung")

        def save(self, client, made):
            raise AssertionError("nothing made")

    with pytest.raises(Crashed) as crashed:
        run(Dies, acct, _job("lumiverb.image.faces", "ast_1", "ast_2", "ast_3", "ast_4"))
    assert crashed.value.asset_ids == ["ast_1", "ast_2"]
    assert crashed.value.waiting == ["ast_3", "ast_4"]


# ---------------------------------------------------------------------------
# Scenes and their descriptions
# ---------------------------------------------------------------------------


def _scenes_with(acct, monkeypatch, index, tmp_path) -> object:
    monkeypatch.setattr("src.producers.scenes.work.index_video_scenes", index)
    proxy = tmp_path / "ast_1.mp4"
    proxy.write_bytes(b"x")
    acct.analysis_cache.get.return_value = proxy
    return _run(acct, "lumiverb.video.scenes", "ast_1", duration_sec=30.0)


def test_scenes_are_found_from_the_analysis_copy_and_saved_as_found(acct, monkeypatch, tmp_path) -> None:
    seen = {}

    def index(**kw):
        seen.update(kw)
        return {"scenes": 3, "chunks": 1, "elapsed": 0.1}

    assert _scenes_with(acct, monkeypatch, index, tmp_path) is None
    assert seen["asset_id"] == "ast_1" and seen["duration_sec"] == 30.0
    assert seen["lineage"]["producer"] == "lumiverb.video.scenes" and seen["stopping"] is acct.stopping
    assert isinstance(seen["client"], runner.Saving)  # its chunks are saved through the runner's client


def test_a_failed_chunk_charges_the_clips_scenes(acct, monkeypatch, tmp_path) -> None:
    from src.producers.scenes.work import ChunkFailed

    def index(**kw):
        raise ChunkFailed("chunk 3 failed: FFmpeg hung")

    assert _scenes_with(acct, monkeypatch, index, tmp_path) is None
    assert _charged(acct) == [("lumiverb.video.scenes", "ast_1")]


def test_scenes_that_cant_be_saved_for_now_charge_nothing(acct, monkeypatch, tmp_path) -> None:
    def index(**kw):
        raise LumiverbAPIError("database_unavailable", "away", 503)

    assert _scenes_with(acct, monkeypatch, index, tmp_path) == ["ast_1"]
    acct.failures.add.assert_not_called()


def test_scenes_stopped_mid_clip_are_not_tried(acct, monkeypatch, tmp_path) -> None:
    def index(**kw):
        acct.stopping.set()
        raise runner.Stopped(kw["asset_id"])

    assert _scenes_with(acct, monkeypatch, index, tmp_path) == NOT_TRIED
    acct.failures.add.assert_not_called()


def test_a_video_without_its_analysis_copy_or_duration_waits(acct) -> None:
    acct.analysis_cache.get.return_value = None
    assert _run(acct, "lumiverb.video.scenes", "ast_1", duration_sec=30.0) == ["ast_1"]
    assert _run(acct, "lumiverb.video.scenes", "ast_2") == ["ast_2"]
    acct.failures.add.assert_not_called()


def _described(acct, monkeypatch, tmp_path, scenes: list[dict], describe=None, patch=None, extract=None, **extra):
    proxy = tmp_path / "v.mp4"
    proxy.write_bytes(b"x")
    acct.analysis_cache.get.return_value = proxy

    def extracted(source, dest, timestamp):
        dest.write_bytes(b"jpg")
        return MagicMock(ok=True)

    monkeypatch.setattr("src.processing.video.clip_extractor.extract_video_frame_detailed", extract or extracted)
    provider = MagicMock()
    provider.describe.side_effect = describe or (lambda path: {"description": "a beach", "tags": ["sea"]})
    acct.vision.provider.return_value = provider
    acct.client.get.return_value.json.return_value = {"scenes": scenes}
    if patch is not None:
        acct.client.patch.side_effect = patch
    return _run(acct, "lumiverb.video.scene_descriptions", "ast_1", **extra)


def _scene(scene_id: str, ms: int = 1000, **extra) -> dict:
    return {"scene_id": scene_id, "rep_frame_ms": ms, "description": None, **extra}


def test_each_scene_is_saved_as_its_described(acct, monkeypatch, tmp_path) -> None:
    assert _described(acct, monkeypatch, tmp_path, [_scene("s1"), _scene("s2", 5000)]) is None
    patched = [c.args[0] for c in acct.client.patch.call_args_list]
    assert patched == ["/v1/video/scenes/s1", "/v1/video/scenes/s2"]
    body = acct.client.patch.call_args.kwargs["json"]
    assert body["description"] == "a beach" and body["lineage"]["producer"] == "lumiverb.video.scene_descriptions"
    # Searchable once saved (ADR-019): no sync to ask for (its route is retired, 410).
    assert not [p for p in _posted(acct) if p.endswith("/sync")]


def test_a_transient_api_error_saving_a_scene_charges_nothing(acct, monkeypatch, tmp_path) -> None:
    """#70's leftover: the error was turned into the video's failure, so the
    API or its database away was charged to the clip. Now it waits."""
    away = LumiverbAPIError("database_unavailable", "away", 503)
    assert _described(acct, monkeypatch, tmp_path, [_scene("s1")], patch=away) == ["ast_1"]
    acct.failures.add.assert_not_called()
    acct.vision.charges.assert_not_called()


def test_a_scene_dropped_while_its_described_is_skipped_not_failed(acct, monkeypatch, tmp_path) -> None:
    gone = LumiverbAPIError("scene_gone", "found again", 409)
    assert _described(acct, monkeypatch, tmp_path, [_scene("s1")], patch=gone) is None
    acct.failures.add.assert_not_called()


def test_a_scene_the_model_cant_describe_is_the_videos_once_the_rest_are_saved(acct, monkeypatch, tmp_path) -> None:
    from src.processing.workers.captions.base import CaptionError

    calls = []

    def describe(path):
        calls.append(path)
        if len(calls) == 1:
            raise CaptionError("not JSON", endpoint_fault=False)
        return {"description": "x", "tags": []}

    assert _described(acct, monkeypatch, tmp_path, [_scene("s1"), _scene("s2")], describe=describe) is None
    assert [c.args[0] for c in acct.client.patch.call_args_list] == ["/v1/video/scenes/s2"]
    assert _charged(acct) == [("lumiverb.video.scene_descriptions", "ast_1")]
    assert "1 of 2 scenes failed" in str(acct.failures.add.call_args.args[2])


def test_the_machines_trouble_stops_a_videos_scenes_uncharged(acct, monkeypatch, tmp_path) -> None:
    from src.processing.workers.captions.base import CaptionError

    acct.vision.charges.return_value = False
    fault = CaptionError("connection refused", endpoint_fault=True)
    assert _described(acct, monkeypatch, tmp_path, [_scene("s1")], describe=MagicMock(side_effect=fault)) == ["ast_1"]
    acct.failures.add.assert_not_called()


def test_scenes_described_this_way_already_are_skipped(acct, monkeypatch, tmp_path) -> None:
    lineage = acct.producers.lineage("lumiverb.video.scene_descriptions", SHA,
                                     used=acct.producers.with_model("lumiverb.video.scene_descriptions", acct.vision.model))
    done = _scene("s1", description="old", lineage={k: lineage[k] for k in ("producer", "version", "settings_hash")})
    assert _described(acct, monkeypatch, tmp_path, [done, _scene("s2")]) is None
    assert [c.args[0] for c in acct.client.patch.call_args_list] == ["/v1/video/scenes/s2"]


def _this_way(acct) -> dict:
    """A scene's record as this job would make it."""
    lineage = acct.producers.lineage("lumiverb.video.scene_descriptions", SHA,
                                     used=acct.producers.with_model("lumiverb.video.scene_descriptions", acct.vision.model))
    return {k: lineage[k] for k in ("producer", "version", "settings_hash")}


def test_a_redo_with_every_scene_described_this_way_describes_them_all_again(acct, monkeypatch, tmp_path) -> None:
    """Every scene matches but the video was handed out: its own record is
    what's stale (made before its file had a hash, say). Describing them all
    again records it; skipping them would hand it out forever."""
    done = [_scene("s1", description="a cat", lineage=_this_way(acct)),
            _scene("s2", description="a dog", lineage=_this_way(acct))]
    assert _described(acct, monkeypatch, tmp_path, done, redo=True) is None
    assert [c.args[0] for c in acct.client.patch.call_args_list] == ["/v1/video/scenes/s1", "/v1/video/scenes/s2"]


def test_without_a_redo_scenes_described_this_way_are_left(acct, monkeypatch, tmp_path) -> None:
    done = [_scene("s1", description="a cat", lineage=_this_way(acct))]
    assert _described(acct, monkeypatch, tmp_path, done) is None
    acct.client.patch.assert_not_called()


def test_a_scene_described_another_way_is_described_again() -> None:
    from src.producers.scene_vision.work import described

    now = {"producer": "lumiverb.video.scene_descriptions", "version": 2, "settings_hash": "abc"}
    assert described({"description": "x", "lineage": dict(now)}, now)
    for key, other in (("producer", "other"), ("version", 1), ("settings_hash", "def")):
        assert not described({"description": "x", "lineage": {**now, key: other}}, now)
    assert not described({"description": "x", "lineage": None}, now)  # said, but not how: described again
    assert not described({"description": None, "lineage": dict(now)}, now)


LIKENESS_MODEL = "ViT-B-32-openai"


def _embedded(acct, monkeypatch, tmp_path, scenes: list[dict], embed=None, **extra):
    """A video's scenes embedded by their producer's work (src/producers/scene_likeness), through the runner:
    each scene's frame a stand-in's, each picture embedded by the CLIP job's machines (a stand-in for the guard's)."""
    proxy = tmp_path / "v.mp4"
    proxy.write_bytes(b"x")
    acct.analysis_cache.get.return_value = proxy

    def extracted(source, dest, timestamp):
        dest.write_bytes(f"frame at {timestamp:g} s".encode())
        return MagicMock(ok=True)

    monkeypatch.setattr("src.processing.video.clip_extractor.extract_video_frame_detailed", extracted)
    acct.clip.embedder.return_value.embed.side_effect = embed or (lambda image: {
        "vector": [0.1, 0.2], "model_id": "clip", "model_version": LIKENESS_MODEL})
    acct.client.get.return_value.json.return_value = {"scenes": scenes}
    return _run(acct, "lumiverb.video.scene_likeness", "ast_1", **extra)


def _likeness_saved(acct) -> list[list[str]]:
    """The scene ids of each request saving a video's scenes' vectors, in order."""
    return [[i["scene_id"] for i in c.kwargs["json"]["scenes"]] for c in acct.client.post.call_args_list
            if c.args[0] == "/v1/video/ast_1/scene-likeness"]


def test_a_videos_scenes_are_embedded_and_saved_a_few_at_a_time(acct, monkeypatch, tmp_path) -> None:
    scenes = [_scene(f"s{i}", i * 1000, likeness_model=None) for i in range(120)]
    scenes[3]["likeness_model"] = LIKENESS_MODEL  # embedded already, with the model in use: passed by
    assert _embedded(acct, monkeypatch, tmp_path, scenes) is None
    sent = [s["scene_id"] for s in scenes if s["scene_id"] != "s3"]
    assert _likeness_saved(acct) == [sent[:50], sent[50:100], sent[100:]]  # a long video's kept as it goes
    images = [c.args[0] for c in acct.clip.embedder.return_value.embed.call_args_list]
    assert images[:2] == [b"frame at 0 s", b"frame at 1 s"]  # each scene's frame, at its rep_frame_ms
    body = acct.client.post.call_args.kwargs["json"]
    assert (body["model_id"], body["model_version"]) == ("clip", LIKENESS_MODEL)
    assert body["lineage"]["producer"] == "lumiverb.video.scene_likeness" and body["lineage"]["source_hash"] == SHA
    acct.clip.embedder.assert_called_once_with(acct.models)  # the built-in machine's model is the scheduler's
    acct.failures.add.assert_not_called()


def test_a_scene_embedded_with_another_model_is_embedded_again(acct, monkeypatch, tmp_path) -> None:
    scenes = [_scene("s1", likeness_model="ViT-L-14-laion2b"), _scene("s2", likeness_model=LIKENESS_MODEL)]
    assert _embedded(acct, monkeypatch, tmp_path, scenes) is None
    assert _likeness_saved(acct) == [["s1"]]


def test_a_video_without_its_analysis_copy_waits_for_its_vectors(acct) -> None:
    acct.analysis_cache.get.return_value = None
    assert _run(acct, "lumiverb.video.scene_likeness", "ast_1") == ["ast_1"]
    acct.clip.embedder.return_value.embed.assert_not_called()
    acct.failures.add.assert_not_called()


def test_the_clip_machines_trouble_stops_a_videos_vectors_uncharged(acct, monkeypatch, tmp_path) -> None:
    from src.processing.workers.embeddings.base import EmbeddingError

    acct.clip.charges.return_value = False  # the machines': it waits, uncharged
    fault = EmbeddingError("connection refused", endpoint_fault=True)
    assert _embedded(acct, monkeypatch, tmp_path, [_scene("s1"), _scene("s2")],
                     embed=MagicMock(side_effect=fault)) == ["ast_1"]
    acct.clip.charges.assert_called_once_with(fault)
    assert _likeness_saved(acct) == [] and acct.clip.embedder.return_value.embed.call_count == 1
    acct.failures.add.assert_not_called()


def test_a_scenes_vector_made_with_another_model_isnt_saved(acct, monkeypatch, tmp_path) -> None:
    acct.clip.charges.return_value = False  # the machine's: it served another model under the name
    other = {"vector": [0.1], "model_id": "clip", "model_version": "ViT-L-14-laion2b"}
    assert _embedded(acct, monkeypatch, tmp_path, [_scene("s1")], embed=lambda image: other) == ["ast_1"]
    assert _likeness_saved(acct) == []
    acct.failures.add.assert_not_called()


def test_a_picture_the_machine_cant_read_is_the_videos_once_the_rest_are_saved(acct, monkeypatch, tmp_path) -> None:
    from src.processing.workers.embeddings.base import EmbeddingError

    def embed(image):
        if image == b"frame at 1 s":
            raise EmbeddingError("its proxy can't be read: truncated", endpoint_fault=False)
        return {"vector": [0.1], "model_id": "clip", "model_version": LIKENESS_MODEL}

    scenes = [_scene("s1", 1000), _scene("s2", 2000)]
    assert _embedded(acct, monkeypatch, tmp_path, scenes, embed=embed) is None
    assert _likeness_saved(acct) == [["s2"]]
    assert _charged(acct) == [("lumiverb.video.scene_likeness", "ast_1")]
    assert "1 of 2 scenes failed: its proxy can't be read" in str(acct.failures.add.call_args.args[2])


def test_a_scene_whose_record_isnt_said_counts_as_described() -> None:
    from src.producers.scene_vision.work import described

    now = {"producer": "lumiverb.video.scene_descriptions", "version": 2, "settings_hash": "abc"}
    assert described({"description": "x"}, now)  # no lineage key: the old rule, described is done
    assert described({"description": "x", "lineage": {}}, None)


def test_a_video_without_scenes_is_done(acct, monkeypatch, tmp_path) -> None:
    assert _described(acct, monkeypatch, tmp_path, []) is None
    acct.client.patch.assert_not_called()
    acct.failures.add.assert_not_called()


def _no_frame_at(ms: int, how: str):
    """An extract that gives no frame for the scene at ms: ok=False, or an empty file."""
    def extract(source, dest, timestamp):
        if round(timestamp * 1000) == ms:
            if how == "empty":
                dest.write_bytes(b"")
                return MagicMock(ok=True)
            return MagicMock(ok=False)
        dest.write_bytes(b"jpg")
        return MagicMock(ok=True)
    return extract


@pytest.mark.parametrize("case", ["not ok", "empty", "nothing said", "empty description"])
def test_a_scene_with_no_frame_or_no_description_is_the_videos_once_the_rest_are_saved(
        acct, monkeypatch, tmp_path, case) -> None:
    frames: list[Path] = []  # every frame file the job makes
    order: list[str] = []
    acct.failures.add.side_effect = lambda *a, **k: order.append("charged")

    def patched(path, **kw):
        order.append(path)

    describe = None
    extract = _no_frame_at(-1, "")  # a frame at every scene's time
    if case in ("not ok", "empty"):
        extract = _no_frame_at(1000, "empty" if case == "empty" else "not ok")
    else:
        said = None if case == "nothing said" else {"description": "  ", "tags": ["sea"]}
        describe = lambda path: said if path == frames[0] else {"description": "a beach", "tags": []}  # noqa: E731

    def extracted(source, dest, timestamp):
        frames.append(dest)
        return extract(source, dest, timestamp)

    assert _described(acct, monkeypatch, tmp_path, [_scene("s1", 1000), _scene("s2", 5000)], describe=describe,
                      patch=patched, extract=extracted) is None
    assert order == ["/v1/video/scenes/s2", "charged"]
    assert _charged(acct) == [("lumiverb.video.scene_descriptions", "ast_1")]
    assert "1 of 2 scenes failed" in str(acct.failures.add.call_args.args[2])
    assert len(frames) == 2 and not any(f.exists() for f in frames)
    assert all(f.parent.parent == runner.scratch_root() for f in frames), "in the job's scratch"
    assert not frames[0].parent.exists(), "the job's scratch goes with the job"


# ---------------------------------------------------------------------------
# Faces: the scheduler's face process, a job's photos saved together
# ---------------------------------------------------------------------------


def _faces(acct, monkeypatch, found) -> MagicMock:
    """The face work with its previews in hand; found(asset_id) is what the process says."""
    acct.cache.get.side_effect = lambda asset_id, content_hash=None: asset_id.encode()
    detector = MagicMock()
    detector.detect.side_effect = lambda image, settings: found(image.decode())
    acct.models.faces.return_value = detector
    return detector


def _face(asset_id: str) -> dict:
    return {"detection_model": "insightface", "detection_model_version": "buffalo_l", "embedding_model": "buffalo_l",
            "faces": [{"bounding_box": {"x": 0, "y": 0, "w": 0.1, "h": 0.1}, "detection_confidence": 0.9,
                       "embedding": [0.1]}]}


def test_a_jobs_faces_are_saved_together_and_the_clips_that_failed_charged(acct, monkeypatch) -> None:
    detector = _faces(acct, monkeypatch, lambda a: {"error": "bad image"} if a == "ast_2" else _face(a))
    assert _run(acct, "lumiverb.image.faces", "ast_1", "ast_2", "ast_3") is None
    body = _posted(acct)["/v1/assets/batch-faces"]
    assert [i["asset_id"] for i in body["items"]] == ["ast_1", "ast_3"]
    assert body["items"][0]["source_hash"] == SHA and body["lineage"]["producer"] == "lumiverb.image.faces"
    assert _charged(acct) == [("lumiverb.image.faces", "ast_2")]
    from src.producers.faces.levels import gates

    # The settings, with the gates of its level (Normal's by default).
    assert detector.detect.call_args.args[1] == {**acct.producers.settings("lumiverb.image.faces"), **gates("normal")}


def test_faces_say_which_clips_wait(acct, monkeypatch) -> None:
    # The GPU running out of memory charges no clip.
    _faces(acct, monkeypatch, lambda a: {
        "ast_2": {"error": "[ONNXRuntimeError] : 6 : RUNTIME_EXCEPTION : CUDA failure 2: out of memory"},
        "ast_3": {"error": "Failed to allocate memory for requested buffer of size 1048576"},
        "ast_4": {"error": "bad image"}}.get(a) or _face(a))
    assert _run(acct, "lumiverb.image.faces", "ast_2", "ast_3", "ast_4", "ast_5") == ["ast_2", "ast_3"]
    assert _charged(acct) == [("lumiverb.image.faces", "ast_4")]


def test_a_face_photo_with_no_proxy_is_the_clips(acct, monkeypatch) -> None:
    detector = _faces(acct, monkeypatch, _face)
    acct.cache.get.side_effect = lambda asset_id, content_hash=None: None
    assert _run(acct, "lumiverb.image.faces", "ast_1") is None
    assert acct.failures.add.call_args.args == ("lumiverb.image.faces", "ast_1", "no proxy")
    detector.detect.assert_not_called()


def test_a_face_save_the_api_cant_take_now_charges_nothing(acct, monkeypatch) -> None:
    """#70's leftover: the face process saved and turned a save error into a
    string, charged to the clips. Now the parent saves, judged by whose()."""
    _faces(acct, monkeypatch, _face)
    acct.client.post.side_effect = LumiverbAPIError("database_unavailable", "away", 503)
    assert _run(acct, "lumiverb.image.faces", "ast_1", "ast_2") == ["ast_1", "ast_2"]
    acct.failures.add.assert_not_called()


def test_a_face_process_that_dies_counts_the_clip_and_the_rest_go_on(acct, monkeypatch) -> None:
    """Review (Oct 9): one photo that kills the process held the other 24 of
    its batch back. Each photo is its own call: only the one whose process
    died counts as crashed, and the rest are saved."""
    def found(a):
        if a == "ast_bad":
            raise runner.Died("face detection's process died or hung")
        return {"error": "no face data"} if a == "ast_3" else _face(a)

    _faces(acct, monkeypatch, found)
    with pytest.raises(Crashed) as crashed:
        _run(acct, "lumiverb.image.faces", "ast_1", "ast_bad", "ast_3", "ast_4")
    assert crashed.value.asset_ids == ["ast_bad"]
    assert [i["asset_id"] for i in _posted(acct)["/v1/assets/batch-faces"]["items"]] == ["ast_1", "ast_4"]
    assert _charged(acct) == [("lumiverb.image.faces", "ast_3")]


def test_a_face_process_let_go_of_meanwhile_isnt_tried(acct, monkeypatch) -> None:
    def found(a):
        raise runner.Stopped("face detection let go of")

    _faces(acct, monkeypatch, found)
    assert _run(acct, "lumiverb.image.faces", "ast_1") == NOT_TRIED
    acct.client.post.assert_not_called()


def test_a_stored_preview_is_the_clip_as_hashed_so_faces_read_it_and_nothing_else(acct, monkeypatch) -> None:
    # Where the API keeps the previews on this machine the faces step reads
    # the clip's there (its inputs): nothing is read from the original (the
    # producer doesn't read the storage) or kept in the cache.
    detector = _faces(acct, monkeypatch, _face)
    monkeypatch.setattr(acct.inputs, "stored_preview", lambda clip: b"stored " + clip["asset_id"].encode())
    detector.detect.side_effect = lambda image, settings: _face("ast_1") if image == b"stored ast_1" else {}
    assert _run(acct, "lumiverb.image.faces", "ast_1") is None
    assert [i["asset_id"] for i in _posted(acct)["/v1/assets/batch-faces"]["items"]] == ["ast_1"]
    acct.cache.get.assert_not_called()


class _Away:
    """The API's Store, beside the scheduler, with its drive unplugged."""

    def read(self, key: str) -> bytes:
        raise Unavailable("its drive isn't plugged in")

    def local_file(self, key: str):
        raise Unavailable("its drive isn't plugged in")


@pytest.mark.parametrize("kind", ["lumiverb.image.likeness", "lumiverb.image.text", "lumiverb.image.description", "lumiverb.image.faces", "lumiverb.video.transcript", "lumiverb.video.scenes", "lumiverb.video.scene_descriptions",
                                  "lumiverb.video.faces"])
def test_a_clip_whose_stored_files_cant_be_reached_waits_and_isnt_charged(acct, kind) -> None:
    """Nothing is taken for missing (ADR-020): every producer reading a
    clip's stored preview or analysis proxy waits until it can be reached."""
    acct.inputs = Inputs(acct, _Away())
    keys = {"proxy_key": "t1/lib_1/proxies/00/ast_1_x.webp", "analysis_proxy_key": "t1/lib_1/analysis/00/ast_1_x.mp4"}
    assert _run(acct, kind, "ast_1", duration_sec=30.0, **keys) == ["ast_1"]
    acct.failures.add.assert_not_called()
    acct.cache.get.assert_not_called()
    acct.analysis_cache.held.assert_not_called()


# ---------------------------------------------------------------------------
# The scan pass
# ---------------------------------------------------------------------------


def _checked_in(acct, libs: list[dict], scan_now: set[str] | None = None) -> list[str]:
    """The account's check-in as the server would answer it: these libraries (the ones this server reads)."""
    calls: list[str] = []

    def check_in() -> None:
        calls.append("check_in")
        acct.reading = lambda: list(libs)
        acct.scan_now = set(scan_now or ())

    acct.check_in = check_in
    acct.reading = lambda: []
    acct.scan_now = set()
    return calls


def test_a_scan_look_notes_which_libraries_can_be_reached(acct, monkeypatch) -> None:
    _checked_in(acct, [{"library_id": "lib_1", "name": "Footage"}])
    acct.set_reachable = MagicMock()
    acct.scan_state = MagicMock()
    seen = {}

    def scan_pass(client, *a, on_roots, **kw):
        seen["client"] = client
        on_roots({"lib_1": Path("/mnt/x")})  # before any scan
        return {"lib_1": Path("/mnt/x")}

    monkeypatch.setattr("src.server.scheduler.scans.scan_pass", scan_pass)
    runners.scan(acct, _job("scan", "scan:t1"), now=123.0)
    assert acct.set_reachable.call_args_list[0].args == ({"lib_1": Path("/mnt/x")},)
    assert isinstance(seen["client"], runner.Saving)  # no NUL in what a scan saves (a file's EXIF)


def test_the_scan_pass_checks_in_first_and_leaves_out_paused_libraries(acct, monkeypatch) -> None:
    # ADR-018: the libraries this server reads are what its check-in hears (phase 4: the server
    # leaves out a device's); of those, a library's own Scans pause (phase 1) leaves it out.
    libs = [{"library_id": "lib_1", "name": "Footage", "reader": "server", "scans_paused": False},
            {"library_id": "lib_2", "name": "Paused", "reader": "server", "scans_paused": True}]
    calls = _checked_in(acct, libs, scan_now={"lib_1"})
    acct.set_reachable = MagicMock()
    acct.scan_state = MagicMock()
    passed = {}

    def scan_pass(client, libraries, *a, scan_now, scanning, to_upload, **kw):
        calls.append("scan_pass")
        passed["ids"] = [lib["library_id"] for lib in libraries]
        passed["scan_now"] = scan_now
        scanning("lib_1")
        passed["scanning"] = acct.scanning
        to_upload("lib_1", 3, 4096)  # what its scan has left to send
        scanning(None)
        return {}

    monkeypatch.setattr("src.server.scheduler.scans.scan_pass", scan_pass)
    runners.scan(acct, _job("scan", "scan:t1"), now=123.0)
    assert calls == ["check_in", "scan_pass"]
    assert passed == {"ids": ["lib_1"], "scan_now": {"lib_1"}, "scanning": "lib_1"}
    assert acct.scanning is None  # what its check-ins say: scanning while it is
    assert acct.to_send == {"lib_1": (3, 4096)}  # and what its scans have left to send


# ---------------------------------------------------------------------------
# A video's own description, written from its scenes'
# ---------------------------------------------------------------------------


def _video_described(acct, scenes: list[dict], answer=None, **clip):
    provider = MagicMock()
    provider.describe_text.side_effect = answer or (lambda text: {"description": "A day at the beach.",
                                                                  "tags": ["beach", " "]})
    acct.vision.provider.return_value = provider
    acct.client.get.return_value.json.return_value = {"scenes": scenes}
    return _run(acct, "lumiverb.video.description", "ast_1", **clip), provider


def test_a_videos_description_is_written_from_its_scenes_in_order(acct) -> None:
    result, provider = _video_described(acct, [
        {"start_ms": 0, "description": " Waves roll onto an empty beach. The mood is calm and serene. ",
         "tags": ["sea", ""]},
        {"start_ms": 75_400, "description": "Two people walk along the shore at sunset.", "tags": []}],
        duration_sec=97.6)
    assert result is None
    acct.client.get.assert_called_once_with("/v1/video/ast_1/scenes")  # the scenes shown, in order
    [text] = provider.describe_text.call_args.args
    # Its length, then each scene without what it says of mood (scenes described with the photos' prompt).
    assert text == ("The video is 1 min 38 s long. Its moments, in order:\n"
                    "1. (0:00) Waves roll onto an empty beach. [tags: sea]\n"
                    "2. (1:15) Two people walk along the shore at sunset.")
    item, lineage = _item_posted(acct, "/v1/assets/batch-vision")
    assert (item["asset_id"], item["description"], item["tags"], item["source_hash"]) == (
        "ast_1", "A day at the beach.", ["beach"], SHA)
    used = acct.producers.with_model("lumiverb.video.description", acct.vision.model)
    assert lineage == acct.producers.lineage("lumiverb.video.description", None, used=used)
    # Its own settings on the machines: the video's prompt, what it is as a whole first, then 3 to 5 details.
    assert acct.vision.provider.call_args.kwargs["settings"] == used
    assert '"gist"' in used["prompt"] and "3 to 5 short sentences" in used["prompt"]
    assert "no mood, lighting, praise or sales words" in used["prompt"]


def test_a_scene_said_only_as_mood_is_kept_and_a_length_unknown_unsaid(acct) -> None:
    _, provider = _video_described(acct, [{"start_ms": 0, "description": "A serene, evocative atmosphere."}])
    [text] = provider.describe_text.call_args.args
    assert text == "Its moments, in order:\n1. (0:00) A serene, evocative atmosphere."
    from src.producers.video_description.work import length_said

    assert [length_said(x) for x in (None, 0, "12.4", 59.6, 3600)] == ["", "", "12 seconds", "1 min 0 s", "60 min 0 s"]


def _scenes(n: int) -> list[dict]:
    """n scenes as scene descriptions write them: a few sentences each, with tags, one every 32 seconds."""
    return [{"start_ms": i * 32_000,
             "description": (f"Scene {i + 1} shows a woman at a table on a covered porch of a restaurant. Large "
                             "windows frame lush greenery behind her, and warm pink walls, wooden beams and hanging "
                             "chandeliers fill the room. A red rose and a martini glass sit on the table."),
             "tags": ["woman", "restaurant", "porch", "rose", "martini", "greenery", "chandelier"]}
            for i in range(n)]


def test_a_long_videos_scenes_are_sent_as_a_small_context_holds_them(acct) -> None:
    """A video of 55 scenes failed every try: a machine with Ollama's 4,096 tokens cut the request from its start,
    the prompt with it, and the model summed up "your 55 prompts" instead. The scenes are sent at most MOST_CHARS
    of them (without tags, then first sentences, then evenly spaced scenes), so they, the prompt and the answer
    fit; a short video's are sent whole."""
    from src.producers.prompts import VIDEO_PROMPT
    from src.producers.video_description.work import MOST_CHARS, scenes_text

    def lines(n):
        text = scenes_text(_scenes(n))
        # At a cautious 3 characters a token, the scenes and the prompt leave the answer's 900 of 4,096.
        # (With "The video is 213 min 20 s long. Its moments, in order:" before them.)
        assert len(text) <= MOST_CHARS and len(text) + 60 + 2 + len(VIDEO_PROMPT) <= 3 * (4096 - 900)
        return text.splitlines()

    whole = lines(10)
    assert len(whole) == 10 and whole[0].endswith("on the table. [tags: woman, restaurant, porch, rose, martini, "
                                                  "greenery, chandelier]")
    untagged = lines(30)
    assert len(untagged) == 30 and untagged[-1] == ("30. (15:28) Scene 30 shows a woman at a table on a covered "
                                                    "porch of a restaurant. Large windows frame lush greenery "
                                                    "behind her, and warm pink walls, wooden beams and hanging "
                                                    "chandeliers fill the room. A red rose and a martini glass sit "
                                                    "on the table.")
    first_sentences = lines(55)
    assert len(first_sentences) == 55
    assert first_sentences[54] == "55. (28:48) Scene 55 shows a woman at a table on a covered porch of a restaurant."
    spaced = lines(400)
    assert 50 < len(spaced) < 400
    assert spaced[0] == "1. (0:00) Scene 1 shows a woman at a table on a covered porch of a restaurant."
    assert spaced[-1].endswith("(212:48) Scene 400 shows a woman at a table on a covered porch of a restaurant.")
    shown = [int(line.split(" Scene ")[1].split()[0]) for line in spaced]
    assert shown == sorted(set(shown))  # in order, none twice
    gaps = [b - a for a, b in zip(shown, shown[1:], strict=False)]
    assert max(gaps) - min(gaps) <= 1  # evenly spaced

    # A first sentence that never ends is cut at a word.
    endless = scenes_text([{"start_ms": 0, "description": "waves " * 2000}])
    assert endless.endswith("waves…") and len(endless) <= 320

    # What the producer sends.
    _video_described(acct, _scenes(55))
    [text] = acct.vision.provider.return_value.describe_text.call_args.args
    assert text == "Its moments, in order:\n" + "\n".join(first_sentences)


def test_a_video_whose_scenes_arent_all_described_waits(acct) -> None:
    for scenes in ([{"start_ms": 0, "description": "Waves."}, {"start_ms": 5000, "description": None}], []):
        result, provider = _video_described(acct, scenes)
        assert result == ["ast_1"]
        provider.describe_text.assert_not_called()
    acct.failures.add.assert_not_called()
    acct.client.post.assert_not_called()


def test_a_videos_description_the_machines_cant_make_goes_through_their_guard(acct) -> None:
    from src.processing.workers.captions.base import CaptionError

    error = CaptionError("machine gone", endpoint_fault=True)

    def fails(text):
        raise error

    acct.vision.charges.return_value = False  # the machines' trouble: it waits, uncharged
    assert _video_described(acct, [{"start_ms": 0, "description": "Waves."}], answer=fails)[0] == ["ast_1"]
    acct.vision.charges.assert_called_once_with(error)
    acct.failures.add.assert_not_called()
    acct.vision.charges.return_value = True  # the model saying nothing is the clip's: charged
    assert _video_described(acct, [{"start_ms": 0, "description": "Waves."}],
                            answer=lambda text: {"description": " ", "tags": []})[0] is None
    assert _charged(acct) == [("lumiverb.video.description", "ast_1")]
    acct.client.post.assert_not_called()

