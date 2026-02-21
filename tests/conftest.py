from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest


@dataclass
class DummyOpenAIResponses:
    """Minimal shim matching OpenAI().responses.create usage."""

    create_fn: Any

    def create(self, **kwargs):  # noqa: ANN003
        return self.create_fn(**kwargs)


class DummyOpenAIClient:
    """Minimal OpenAI client stub for OpenAIVisionService."""

    def __init__(self, create_fn):
        self.responses = DummyOpenAIResponses(create_fn=create_fn)


def make_openai_text_response(text: str):
    """Return an object with the OpenAI SDK's `output_text` convenience field."""

    return SimpleNamespace(output_text=text)


@pytest.fixture()
def vision_result_payload() -> dict[str, Any]:
    # Full-ish schema payload for VisionResult; tests can modify.
    return {
        "watch_count": 1,
        "suspected_brand": "Rolex",
        "suspected_model": "Submariner",
        "suspected_reference": "126610LN",
        "confidence_brand_model": 0.8,
        "observations": {"dial": ["Glossy black"], "hands": [], "markers": [], "date": [], "bezel": [], "rehaut": [],
                         "case": [], "crown": [], "bracelet": [], "clasp": [], "engraving_serial": [],
                         "movement": [], "packaging_papers": []},
        "red_flags": [],
        "green_flags": [],
        "image_quality": {
            "lighting": "good",
            "focus": "sharp",
            "angle": "front",
            "occlusions": [],
            "notes": "",
        },
        "missing_views": [],
        "model_notes": "",
        "pass_confidence": 0.9,
    }


@pytest.fixture()
def vision_result_json(vision_result_payload: dict[str, Any]) -> str:
    return json.dumps(vision_result_payload)
