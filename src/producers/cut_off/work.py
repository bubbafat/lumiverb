"""Reading whether a clip's file is cut off from its original, then saving it (PUT /v1/assets/{id}/cut-off)."""

from __future__ import annotations

from src.producers.names import CUT_OFF
from src.producers.runner import Work


class CutOff(Work):
    artifact = CUT_OFF

    def make(self, clip: dict) -> dict:
        from src.processing.cut_off import is_cut_off

        with self.inputs.original(clip) as source:  # the storage or the file gone: the inputs' rules
            return {"cut_off": is_cut_off(source)}

    def save(self, client, made: list[tuple[dict, dict]]) -> None:
        for clip, found in made:
            client.put(f"/v1/assets/{clip['asset_id']}/cut-off", json={**found, "lineage": self.lineage(clip)})
