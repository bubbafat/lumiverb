"""The licenses of models Lumiverb fetches but doesn't own (Robert 2026-12-24): what a server admin accepts before
one is downloaded or used (src/server/repository/model_licenses.py keeps who, which text and when).

Lumiverb's code is MIT; a model listed here isn't Lumiverb's to license, and its makers limit what it may be used
for. By the model's name, so another model for the same job asks for its own license, or for none.
"""

from __future__ import annotations

from src.plugins.contract import Acknowledgment, Link

MODEL_LICENSES: dict[str, Acknowledgment] = {
    # InsightFace's pack of face models (src/processing/workers/faces/insightface_provider.py MODEL_VERSION).
    "buffalo_l": Acknowledgment(
        version="1",
        title="InsightFace's license",
        text="Finding faces uses a model by InsightFace, licensed for non-commercial research only. It's downloaded "
             "(about 330 MB) when you accept. You're responsible for using it within its license.",
        links=(Link("Read InsightFace's license",
                    "https://github.com/deepinsight/insightface/tree/master/model_zoo"),),
    ),
}
