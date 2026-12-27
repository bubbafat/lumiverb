"""Files a route answers with, and those handed out to be saved."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Any
from urllib.parse import quote

from fastapi import Response

# What a spreadsheet takes for a formula's start, the wide forms some take too, and what can hide one.
_FORMULA = tuple("=+-@\t\r\n\uff1d\uff0b\uff0d\uff20")
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


def sends(*types: str) -> dict[str, Any]:
    """For the decorator of a route that answers with a file: the kinds it can be, in the API's description (it would
    say JSON otherwise)."""
    file = {"schema": {"type": "string", "format": "binary"}}
    return {"response_class": Response, "responses": {200: {"content": {t: file for t in types}}}}


def file_name(name: str) -> str:
    """The name without what a file's name can't hold somewhere."""
    return _UNSAFE.sub("_", name).strip()


def content_disposition(filename: str, otherwise: str) -> str:
    """attachment; ASCII filename for old clients (otherwise: its name when none of it is ASCII), the real one in
    filename*.

    HTTP headers are Latin-1: a raw "Mike’s wedding" or "東京" would fail.
    """
    stem, dot, extension = filename.rpartition(".")
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    ascii_stem = ascii_stem.replace('"', "_").replace("\\", "_").strip()
    if not any(ch.isalnum() for ch in ascii_stem):
        ascii_stem = otherwise
    ascii_name = f"{ascii_stem}{dot}{extension}"
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename, errors="replace")}'


def as_csv(header: Sequence[str], rows: Iterable[Sequence[object]]) -> bytes:
    """A spreadsheet's file. It opens with the mark Excel needs to read UTF-8, and text a spreadsheet would run as a
    formula ("=…", from a file's name) has a ' in front, as spreadsheets write text."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([f"'{cell}" if str(cell).lstrip(" ").startswith(_FORMULA) else cell for cell in row]
                     for row in rows)
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8", errors="replace")
