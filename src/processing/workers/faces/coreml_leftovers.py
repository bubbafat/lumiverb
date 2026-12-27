"""The files CoreML leaves behind (macOS only).

For each part of a model CoreML runs, ONNX Runtime writes a model file and a
compiled folder into the user's temporary folder (some 650 MB for the face
model), and deletes them as the model is let go of. A process that's killed
never gets there, so its files stay. Each is named after the process that
made it: those of one that's gone are cleared here, before the next face
process starts (src/producers/faces/detect.py).
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

# onnxruntime-<UUID>-<the process>-<a number>.model.mlmodel, and .mlmodelc once compiled
_NAME = re.compile(r"onnxruntime-[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}-(\d+)-[0-9A-Fa-f]+\.model\.mlmodelc?")
# macOS's name for the user's own temporary folder (confstr(3)): CoreML's files go there whatever TMPDIR says,
# and Lumiverb's programs have a TMPDIR of their own (src/server/lifecycle/cli.py).
_CS_DARWIN_USER_TEMP_DIR = 65537


def _users_temporary_folder() -> Path | None:
    if sys.platform != "darwin":
        return None
    folder = os.confstr(_CS_DARWIN_USER_TEMP_DIR)
    return Path(folder) if folder else None


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):  # someone else's: running; or no process's number
        return False
    return False


def left_behind(folder: Path) -> list[Path]:
    """What this user's processes that are gone left in the folder (any program's that uses ONNX Runtime)."""
    found = []
    for path in folder.iterdir():
        name = _NAME.fullmatch(path.name)
        if name and _gone(int(name[1])):
            with contextlib.suppress(OSError):  # gone meanwhile: another of Lumiverb's programs clears them too
                if not path.is_symlink() and path.stat().st_uid == os.getuid():
                    found.append(path)
    return found


def _size(path: Path) -> int:
    files = [path] if path.is_file() else [f for f in path.rglob("*") if f.is_file()]
    return sum(f.stat().st_size for f in files)


def clear(folder: Path | None = None) -> int:
    """Delete them: how many. Never raises: a face process starts all the same."""
    folder = folder or _users_temporary_folder()
    try:
        left = left_behind(folder) if folder else []
    except OSError as e:
        logger.warning("Couldn't look for what killed face processes left in %s: %s", folder, e)
        return 0
    cleared = size = 0
    for path in left:
        try:
            own = _size(path)
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        except FileNotFoundError:
            continue
        except OSError as e:
            logger.warning("Couldn't clear what a killed face process left: %s", e)
            continue
        cleared, size = cleared + 1, size + own
    if cleared:
        logger.info("Cleared %d files (%d MB) that killed face processes left in %s", cleared, size // 2**20, folder)
    return cleared
