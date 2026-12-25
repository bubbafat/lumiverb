"""Incomplete files (cut off): whether a clip's file is missing its end, as a copy that stopped leaves it (assets.cut_off:
true, false, or null when its kind of file doesn't say), read from the file's own structure
(src/processing/cut_off.py), a few KB of it.

The scan sends it with the EXIF, and says so (its lineage), so new and changed files have it: a copy finished
later is a changed file, and its mark goes. This producer reads it for the rest, clips scanned before."""

from src.producers import names
from src.producers.capture import EXIF
from src.producers.contract import ALL, PREPARE, Data, Field, ProducerSpec

MAKES = Data(
    names.CUT_OFF, "Whether its file is cut off: the end is missing, as when a copy stopped. Empty when its kind "
    "of file doesn't say.",
    (Field("cut_off", "yes or no"),),
    stored=("assets.cut_off",),
)

PRODUCER = ProducerSpec(
    makes=MAKES, reads=(names.ORIGINAL,),
    artifact=names.CUT_OFF, version="1", media=ALL, title="Incomplete files", order=17,
    applies="true",
    # Made once its lineage says so: a file that can't be told is null for good.
    made=("EXISTS (SELECT 1 FROM artifact_lineage cl WHERE cl.asset_id = a.asset_id"
          f" AND cl.artifact = '{names.CUT_OFF}' AND cl.producer <> '')"),
    run="src.producers.cut_off.work:CutOff", tier=PREPARE, pool=EXIF,
    batch=50, storage=True,
)
