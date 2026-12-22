"""The GPU models the scheduler holds: one of each, shared by every account
(ADR-016 phase 4).

Nothing in a model is an account's: CLIP turns an image into a vector, and
the face process finds faces in an image; each account saves what's made
through its own API client. So a model is loaded once for the scheduler,
keyed by the settings it's loaded with (CLIP's model and weights; the face
process takes each photo's settings), and every account's jobs use it. A
model unused for IDLE_SEC is let go of, so the GPU is free for the rest
(the AI machines that may share it).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

# A model unused this long is let go of (its GPU memory with it).
IDLE_SEC = 600.0


class Models:
    def __init__(self, *, face_batches_per_process: int = 20, batch: int | None = None,
                 clip_factory: Callable[[str, str], Any] | None = None,
                 face_factory: Callable[[], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        from src.producers.names import FACES
        from src.shared.producers import PRODUCERS

        # The face process does so many jobs' photos before a fresh one takes over.
        self._face_clips = max(1, face_batches_per_process) * (batch or PRODUCERS[FACES].batch)
        self._clip_factory = clip_factory or _clip
        self._face_factory = face_factory or self._face_detector
        self._clock = clock
        self._lock = threading.Lock()
        # Loading takes seconds (minutes, downloading weights): never under _lock,
        # which the dispatching thread takes every tick.
        self._loading = threading.Lock()
        self._clip: tuple[tuple[str, str], Any] | None = None
        self._faces: Any = None
        self._used: dict[str, float] = {}
        # CLIP and face detection take turns on this machine's GPU (gpu_turn).
        self._turn = threading.Lock()

    def gpu_turn(self) -> threading.Lock:
        """Held while this machine's CLIP or face detection works on an image:
        they take turns on its GPU, as they always have (CLIP is an AI job now,
        ADR-022, and its built-in machine is dispatched apart from faces)."""
        return self._turn

    def _face_detector(self) -> Any:
        from src.producers.faces.detect import FaceDetector

        return FaceDetector(self._face_clips)

    def clip(self, model: str, pretrained: str) -> Any:
        """CLIP loaded with these settings (loaded again only when they change)."""
        key = (model, pretrained)
        with self._loading:
            with self._lock:
                current = self._clip
                self._used["clip"] = self._clock()
            if current is not None and current[0] == key:
                return current[1]
            if current is not None:
                logger.info("scheduler: CLIP's settings changed; loading %s/%s", model, pretrained)
                with self._lock:
                    self._clip = None
                del current
                _free_gpu_memory()  # the old model's memory before the new one's
            loaded = (key, self._clip_factory(model, pretrained))
            with self._lock:
                self._clip = loaded
                self._used["clip"] = self._clock()
            return loaded[1]

    def faces(self) -> Any:
        """The face detection process (src/producers/faces/detect.py)."""
        with self._lock:
            if self._faces is None:
                self._faces = self._face_factory()
            self._used["faces"] = self._clock()
            return self._faces

    def let_go_of_idle(self, *, at_once: bool = False) -> None:
        """Let go of what's been unused for IDLE_SEC, or of everything now
        (at_once: the AI and video pause holds every account's work, none
        of which is running; the face process still only when no call is
        under way)."""
        now = self._clock()
        idle = 0.0 if at_once else IDLE_SEC
        why = "AI and video paused" if at_once else "unused"
        with self._lock:
            clip = self._clip if self._clip is not None and now - self._used.get("clip", now) >= idle else None
            if clip is not None:
                self._clip = None
            faces = self._faces
            idle_faces = faces is not None and now - self._used.get("faces", now) >= idle
        if clip is not None:
            del clip
            _free_gpu_memory()
            logger.info("scheduler: let go of the CLIP model (%s)", why)
        if idle_faces and faces.close_if_idle():
            logger.info("scheduler: let go of the face detection process (%s)", why)

    def close(self) -> None:
        """Let go of everything (a call under way ends, not tried)."""
        with self._lock:
            faces, self._faces, self._clip = self._faces, None, None
        if faces is not None:
            faces.close()


def _clip(model: str, pretrained: str) -> Any:
    from src.processing.workers.embeddings.clip_provider import CLIPEmbeddingProvider

    return CLIPEmbeddingProvider(model_name=model, pretrained=pretrained)


def _free_gpu_memory() -> None:
    import gc

    gc.collect()  # the model's tensors, held by reference cycles, before the cache is emptied
    try:
        from src.shared.torch_device import empty_torch_cache

        empty_torch_cache()  # CUDA's, or Apple's GPU's on a Mac
    except Exception:  # noqa: BLE001 — no torch, or no GPU
        pass
