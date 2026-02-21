from __future__ import annotations

import json

import pytest

from repcheck.analysis import AnalysisEngine
from repcheck.services.vision import Flag, VisionResult


class FakeVision:
    PROMPT_VERSION = "test"

    def __init__(self, result: VisionResult):
        self._result = result

    def analyze_watch(self, *, image_path: str, declared_brand=None, declared_model=None, extra_context=None):
        return self._result


def test_inconclusive_when_low_assessment_confidence():
    v = VisionResult(pass_confidence=0.2, missing_views=["dial", "crown", "clasp", "rehaut", "date", "caseback"])
    engine = AnalysisEngine(FakeVision(v))
    r = engine.analyze_image(image_path="/tmp/doesnotmatter.jpg")
    assert r.verdict == "inconclusive"


def test_inconclusive_when_multiple_watches_in_photo():
    v = VisionResult(watch_count=2, pass_confidence=0.95, suspected_brand="Rolex", suspected_model="Sub")
    engine = AnalysisEngine(FakeVision(v))
    r = engine.analyze_image(image_path="x")
    assert r.verdict == "inconclusive"


def test_likely_fake_when_clear_high_severity_red_flag():
    v = VisionResult(
        suspected_brand="Rolex",
        suspected_model="Submariner",
        pass_confidence=0.9,
        red_flags=[
            Flag(description="Date font looks off", severity="high", visibility="clear", evidence="Numbers too thin")
        ],
    )
    engine = AnalysisEngine(FakeVision(v))
    r = engine.analyze_image(image_path="x")
    assert r.verdict == "likely_fake"
    assert "leaning replica" in r.reply_text.lower()


def test_authentic_when_high_auth_and_high_assessment_and_no_clear_high_red():
    v = VisionResult(
        suspected_brand="Rolex",
        suspected_model="Explorer",
        pass_confidence=0.95,
        green_flags=[
            Flag(description="Rehaut alignment consistent", severity="high", visibility="clear"),
            Flag(description="Dial printing crisp", severity="high", visibility="clear"),
            Flag(description="Hands/markers shape consistent", severity="high", visibility="clear"),
        ],
        red_flags=[Flag(description="Minor bezel wear", severity="low", visibility="clear")],
    )
    engine = AnalysisEngine(FakeVision(v))
    r = engine.analyze_image(image_path="x")
    assert r.verdict == "authentic"
    assert r.authenticity_confidence >= 85
    assert r.assessment_confidence >= 70
    assert "verdict: authentic" in r.reply_text.lower()


def test_suspicious_when_mid_auth_or_mid_assessment():
    v = VisionResult(
        suspected_brand="Rolex",
        suspected_model="GMT",
        pass_confidence=0.75,
        red_flags=[Flag(description="Cyclops distortion", severity="medium", visibility="partial")],
        green_flags=[Flag(description="Dial print ok", severity="low", visibility="clear")],
    )
    engine = AnalysisEngine(FakeVision(v))
    r = engine.analyze_image(image_path="x")
    assert r.verdict == "suspicious"


def test_assessment_confidence_is_capped_by_missing_views_count():
    v = VisionResult(pass_confidence=1.0, missing_views=["a", "b", "c", "d"])
    engine = AnalysisEngine(FakeVision(v))
    r = engine.analyze_image(image_path="x")
    assert r.assessment_confidence == 55

    v2 = VisionResult(pass_confidence=1.0, missing_views=["a", "b", "c", "d", "e", "f"])
    r2 = AnalysisEngine(FakeVision(v2)).analyze_image(image_path="x")
    assert r2.assessment_confidence == 40


def test_top_reasons_prefers_evidence_and_limits_count():
    v = VisionResult(
        pass_confidence=0.9,
        red_flags=[
            Flag(description="High red", severity="high", visibility="clear", evidence="clear evidence"),
            Flag(description="Low red", severity="low", visibility="clear"),
        ],
        green_flags=[
            Flag(description="Green", severity="high", visibility="clear", evidence="green evidence"),
            Flag(description="Extra green", severity="high", visibility="clear"),
        ],
    )
    r = AnalysisEngine(FakeVision(v)).analyze_image(image_path="x")
    assert len(r.top_reasons) <= 3
    assert any("—" in s for s in r.top_reasons)


def test_format_reply_includes_id_guess_and_missing_views():
    v = VisionResult(
        suspected_brand="Omega",
        suspected_model="Speedmaster",
        suspected_reference="311.30.42.30.01.005",
        pass_confidence=0.8,
        missing_views=["caseback", "clasp", "movement"],
        red_flags=[Flag(description="Unknown", severity="low", visibility="uncertain")],
    )
    r = AnalysisEngine(FakeVision(v)).analyze_image(image_path="x")
    assert "ID guess:" in r.reply_text
    assert "Need:" in r.reply_text


def test_log_analysis_emits_json_payload(caplog):
    v = VisionResult(suspected_brand="Rolex", suspected_model="Daytona", pass_confidence=0.9)
    engine = AnalysisEngine(FakeVision(v))

    with caplog.at_level("INFO"):
        engine.analyze_image(image_path="x")

    msg = next((rec.message for rec in caplog.records if rec.name == "repcheck.analysis"), None)
    assert msg is not None
    payload_str = msg.split("repcheck.analysis ", 1)[-1]
    payload = json.loads(payload_str)
    assert payload["suspected_brand"] == "Rolex"
    assert payload["prompt_version"] == "test"
