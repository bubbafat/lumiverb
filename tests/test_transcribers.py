"""The machines that hear the speech (the transcripts job): the built-in
Whisper and transcription servers (OpenAI's /audio/transcriptions).

Each says what was said, timed in the speech it was sent, and whether a
failure was the machine's (its work goes to another machine; with none
left the job waits, and no clip is charged) or the clip's.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import threading
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from src.processing import machine
from src.processing.machine import Machine
from src.processing.workers.transcripts import local
from src.processing.workers.transcripts.base import Heard, Segment, TranscriptError
from src.processing.workers.transcripts.local import BuiltInWhisper, unavailable
from src.processing.workers.transcripts.openai_compatible import OpenAITranscriber
from src.processing.workers.transcripts.speech import SpeechError, find_speech

pytestmark = pytest.mark.fast

VERBOSE = {"task": "transcribe", "language": "english", "duration": 2.5, "text": " The quick brown fox.",
           "segments": [{"id": 0, "seek": 0, "start": 0.0, "end": 2.4, "text": " The quick brown fox.",
                         "tokens": [1, 2], "temperature": 0.0, "avg_logprob": -0.2, "compression_ratio": 1.0,
                         "no_speech_prob": 0.01}]}


@pytest.fixture
def speech(tmp_path: Path) -> Path:
    wav = tmp_path / "speech.wav"
    wav.write_bytes(b"RIFF....WAVEfmt speech")
    return wav


class _Server:
    """A transcription server on localhost: answers each POST with what `answer` says."""

    def __init__(self, answer):
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
                form = BytesParser(policy=HTTP).parsebytes(head + body)
                fields = {p.get_param("name", header="content-disposition"): p for p in form.iter_parts()}
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                       "fields": {k: (v.get_filename(), v.get_content_type(), v.get_payload(decode=True))
                                                  for k, v in fields.items()}})
                status, payload = answer
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_port}/v1"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def close(self):
        self._httpd.shutdown()


@pytest.fixture
def server():
    made = []

    def make(answer=(200, VERBOSE)):
        made.append(_Server(answer))
        return made[-1]

    yield make
    for s in made:
        s.close()


# ---------------------------------------------------------------------------
# A transcription server
# ---------------------------------------------------------------------------


def test_the_speech_goes_to_the_server_with_the_model_as_it_names_it(server, speech):
    s = server()
    heard = OpenAITranscriber(s.url + "/", "sk-1", "Systran/faster-whisper-small").transcribe(speech)
    # no_speech_prob: how likely it thought it wasn't speech (speech.cleaned).
    assert heard == Heard([Segment(0.0, 2.4, " The quick brown fox.", 0.01)], "english")
    [req] = s.requests
    assert req["path"] == "/v1/audio/transcriptions" and req["auth"] == "Bearer sk-1"
    fields = req["fields"]
    assert fields["file"] == ("speech.wav", "audio/wav", speech.read_bytes())
    assert fields["model"][2] == b"Systran/faster-whisper-small"
    assert fields["response_format"][2] == b"verbose_json"
    assert fields["timestamp_granularities[]"][2] == b"segment"
    # It's asked not to skip silences (the worker already did) and to time its segments.
    assert fields["vad_filter"][2] == b"false" and fields["without_timestamps"][2] == b"false"
    # Detect, as the Language setting's default says: no language sent.
    assert "language" not in fields


def test_a_server_is_asked_to_hear_the_language_chosen(server, speech):
    """OpenAI's API doesn't say how sure it was of another language, so a server hears the one chosen."""
    s = server()
    OpenAITranscriber(s.url, None, "small").transcribe(speech, "en")
    assert s.requests[0]["fields"]["language"][2] == b"en"


@pytest.mark.parametrize(("said", "kept"), [(0.62, 0.62), (0, 0.0), (1, 1.0), (None, None), ("0.6", None),
                                            (True, None), (1.5, None), (-0.1, None)])
def test_a_segments_no_speech_is_kept_only_as_a_probability(server, speech, said, kept):
    s = server((200, {"language": "en", "segments": [{"start": 0, "end": 1, "text": " hi", "no_speech_prob": said}]}))
    assert OpenAITranscriber(s.url, None, "small").transcribe(speech).segments[0].no_speech == kept


def test_no_key_no_authorization(server, speech):
    s = server()
    OpenAITranscriber(s.url, None, "small").transcribe(speech)
    assert s.requests[0]["auth"] is None


def test_nothing_said_is_no_segments(server, speech):
    s = server((200, {"text": "", "language": "en"}))
    assert OpenAITranscriber(s.url, None, "small").transcribe(speech) == Heard([], "en")


@pytest.mark.parametrize(("answer", "fault", "says"), [
    ((401, {"error": "bad key"}), True, "refused the key."),
    ((404, {"detail": "Model 'small' is not installed"}), True, "has no small or no transcription API there."),
    ((429, {"error": "busy"}), True, "answered 429."),
    ((500, {"error": "CUDA out of memory"}), True, "answered 500."),
    ((503, b""), True, "answered 503."),
    # The server took it but couldn't make sense of this clip's audio.
    ((400, {"error": "audio too short"}), False, "answered 400."),
    ((413, {"error": "too large"}), False, "answered 413."),
    # It isn't speaking the API this needs.
    ((200, b"<html>hello</html>"), True, "OpenAI's JSON"),
    ((200, {"text": "said without times"}), True, "without times"),
    ((200, {"segments": [], "text": "said without times"}), True, "without times"),
    ((200, {"segments": [{"text": "no times"}]}), True, "without times"),
])
def test_a_failure_says_whose_it_is(server, speech, answer, fault, says, caplog):
    """In Lumiverb's words: what the server said with a failure is the log's (Admin › Logs), never the error's,
    which every signed-in person sees (the machine's status, why work waits, a clip's failure)."""
    s = server(answer)
    with caplog.at_level("WARNING", logger="src.shared.ai_requests"), pytest.raises(TranscriptError) as e:
        OpenAITranscriber(s.url, None, "small").transcribe(speech)
    assert e.value.endpoint_fault is fault and says in str(e.value), str(e.value)
    status, said = answer
    if status >= 400 and said:
        reply = said if isinstance(said, bytes) else json.dumps(said).encode()
        assert reply.decode() not in str(e.value) and reply.decode() in caplog.text


def test_a_server_that_isnt_there_or_breaks_off_is_the_machines_fault(speech):
    with pytest.raises(TranscriptError) as e:
        OpenAITranscriber("http://127.0.0.1:9/v1", None, "small").transcribe(speech)
    assert e.value.endpoint_fault and "Couldn't reach" in str(e.value)
    for error, says in ((requests.ConnectTimeout(), "didn't answer"),
                        (requests.exceptions.ChunkedEncodingError(), "broke off")):
        with patch("src.shared.ai_requests.post", side_effect=error):
            with pytest.raises(TranscriptError) as e:
                OpenAITranscriber("http://gaming-pc/v1", None, "small").transcribe(speech)
        assert e.value.endpoint_fault and says in str(e.value)


def _real_wav(path: Path, seconds: float) -> Path:
    import wave

    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        w.writeframes(b"\x00\x00" * int(16_000 * seconds))
    return path


def test_a_server_gets_time_for_the_speech_it_was_sent_and_running_out_is_the_clips(tmp_path):
    """Ten minutes and four times the speech; a server reached but not done in
    that time is stuck on this clip, which is charged once the machine checks out."""
    wav = _real_wav(tmp_path / "speech.wav", 100)
    with patch("src.shared.ai_requests.post",
               side_effect=requests.ReadTimeout()) as post:
        with pytest.raises(TranscriptError) as e:
            OpenAITranscriber("http://gaming-pc/v1", None, "small").transcribe(wav)
    assert post.call_args.kwargs["timeout"] == (10, 1000.0)
    assert e.value.endpoint_fault is False and "100 s of speech within 1000 s" in str(e.value)


def test_times_that_cant_be_seconds_are_the_machines_fault(server, tmp_path):
    """A server whose times aren't seconds (old LocalAI sent nanoseconds) can't make a transcript."""
    wav = _real_wav(tmp_path / "speech.wav", 2)
    s = server((200, {"language": "en", "segments": [{"start": 0, "end": 2_000_000_000, "text": " hi"}]}))
    with pytest.raises(TranscriptError) as e:
        OpenAITranscriber(s.url, None, "small").transcribe(wav)
    assert e.value.endpoint_fault and "aren't seconds" in str(e.value)
    s = server((200, {"language": "en", "segments": [{"start": 0, "end": 2.3, "text": " hi"}]}))
    assert OpenAITranscriber(s.url, None, "small").transcribe(wav).segments == [Segment(0, 2.3, " hi")]


# ---------------------------------------------------------------------------
# The built-in Whisper
# ---------------------------------------------------------------------------


CHILD = "src.processing.workers.transcripts.local.in_child"


def _ran(returncode=0, stdout="", stderr=""):
    return MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)


def test_the_built_in_whisper_runs_the_model_on_the_speech_in_a_subprocess(speech):
    out = json.dumps({"segments": [{"start": 0.0, "end": 1.5, "text": " Hi.", "no_speech": 0.04}], "language": "en"})
    with patch(CHILD, return_value=_ran(stdout=out)) as run:
        heard = BuiltInWhisper("small").transcribe(speech)
    assert heard == Heard([Segment(0.0, 1.5, " Hi.", 0.04)], "en")
    assert run.call_args.args[0] == ["transcribe", str(speech), "small", "auto", ""]
    with patch(CHILD, return_value=_ran(stdout=out)) as run:
        BuiltInWhisper("small").transcribe(speech, "en")
    assert run.call_args.args[0][-1] == "en"  # the Language setting's code
    with patch(CHILD, return_value=_ran(stdout=out)) as run:
        BuiltInWhisper("small").transcribe(speech, several_places=True)
    assert run.call_args.args[0][-2:] == ["", "several-places"]


@pytest.mark.parametrize(("ran", "fault"), [
    # The model won't load (not downloaded, no room): the computer's trouble.
    (_ran(1, json.dumps({"error": "Couldn't load small: no space left", "stage": "load"})), True),
    (_ran(1, json.dumps({"error": "CUDA failed with error out of memory", "stage": "transcribe"})), True),
    # Whisper itself failed on this audio.
    (_ran(1, json.dumps({"error": "Invalid data found when processing input", "stage": "transcribe"})), False),
    # Died without a word (killed for memory, a crash): charged once the machine checks out,
    # so a clip that kills it every time isn't tried forever without showing as failing.
    (_ran(-9, "", "Killed"), False),
])
def test_a_built_in_failure_says_whose_it_is(speech, ran, fault):
    with patch(CHILD, return_value=ran):
        with pytest.raises(TranscriptError) as e:
            BuiltInWhisper("small").transcribe(speech)
    assert e.value.endpoint_fault is fault


@pytest.fixture
def child(tmp_path, monkeypatch):
    """child.py replaced by these lines of Python, on a machine that gives up on what's stuck after a second."""
    def put(lines: str) -> None:
        script = tmp_path / "child.py"
        script.write_text(f"import json, sys, time\n{lines}\n")
        monkeypatch.setattr("src.processing.workers.transcripts.child.__file__", str(script))
    machine.use(Machine(file_stuck_min=1 / 60))
    yield put
    machine.use(None)


def test_a_slow_computer_is_waited_for(child, tmp_path):
    """However long it computes, against a second's limit on being stuck."""
    wav = _real_wav(tmp_path / "in.wav", 1)
    busy = "until = time.monotonic() + 3\nwhile time.monotonic() < until: pass\n"
    child(busy + "print(json.dumps({'chunks': [{'start': 0, 'end': 9}]}))")
    assert find_speech(wav, tmp_path / "speech.wav", 500) == [{"start": 0, "end": 9}]
    child(busy + "print(json.dumps({'segments': [], 'language': 'en'}))")
    assert BuiltInWhisper("small").transcribe(wav) == Heard([], "en")


def test_one_thats_stuck_is_ended_and_says_so(child, tmp_path):
    """Whisper's is the clip's, once a check finds the machine fine."""
    wav = _real_wav(tmp_path / "in.wav", 1)
    child("time.sleep(600)")
    with pytest.raises(SpeechError, match="finding the speech got stuck"):
        find_speech(wav, tmp_path / "speech.wav", 500)
    with pytest.raises(TranscriptError, match="Whisper got stuck") as e:
        BuiltInWhisper("small").transcribe(wav)
    assert e.value.endpoint_fault is False


@pytest.fixture
def nvidia_wheels(tmp_path, monkeypatch):
    """CUDA's libraries as torch's Linux wheels install them: site-packages/nvidia/<name>/lib. A package of its own
    (__init__.py), as the wheels' is, so it's the one found ahead of a real one on Linux."""
    site = tmp_path / "site"
    (site / "nvidia").mkdir(parents=True)
    (site / "nvidia" / "__init__.py").write_text("")
    for name in ("cublas", "cudnn"):
        (site / "nvidia" / name / "lib").mkdir(parents=True)
        (site / "nvidia" / name / "lib" / f"lib{name}.so.12").write_bytes(b"")
    (site / "nvidia" / "nvjitlink").mkdir()  # a package without libraries
    monkeypatch.syspath_prepend(str(site))
    for name in [m for m in sys.modules if m == "nvidia" or m.startswith("nvidia.")]:
        monkeypatch.delitem(sys.modules, name)
    importlib.invalidate_caches()
    return site / "nvidia"


def test_the_built_in_whisper_is_given_cudas_libraries_on_linux(speech, nvidia_wheels, monkeypatch):
    """CTranslate2 loads libcublas.so.12 by name, and Linux's loader doesn't look in site-packages: it found it
    only through torch, which CTranslate2 happens to import (media, Oct 30: without torch, no Whisper on the GPU)."""
    ours = [str(nvidia_wheels / "cublas" / "lib"), str(nvidia_wheels / "cudnn" / "lib")]
    assert local.cuda_libraries() == ours
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/before")
    out = json.dumps({"segments": [], "language": "en"})
    with patch(CHILD, return_value=_ran(stdout=out)) as run:
        BuiltInWhisper("small").transcribe(speech)
    env = run.call_args.args[2]
    folders = env["LD_LIBRARY_PATH"].split(os.pathsep)
    assert folders[-1] == "/opt/before" and set(ours) <= set(folders[:-1])
    assert env["PATH"] == os.environ["PATH"]  # the rest of the environment as it was
    # A Mac's Whisper uses no CUDA: its environment as it is.
    monkeypatch.setattr(sys, "platform", "darwin")
    assert local.child_environment() is None


def test_the_cuda_libraries_reach_the_child(nvidia_wheels, monkeypatch):
    """The environment is what the child process starts with (a real one)."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    seen = subprocess.run([sys.executable, "-c", "import os; print(os.environ['LD_LIBRARY_PATH'])"],
                          capture_output=True, text=True, env=local.child_environment(), check=True)
    assert str(nvidia_wheels / "cublas" / "lib") in seen.stdout.strip().split(os.pathsep)


def test_the_built_in_whisper_needs_faster_whisper():
    assert unavailable() == ""
    with patch("importlib.util.find_spec", return_value=None):
        assert "faster-whisper isn't installed" in unavailable()
