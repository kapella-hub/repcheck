from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from PIL import Image

from repcheck.services.vision import OpenAIVisionService, VisionServiceConfig

from .conftest import DummyOpenAIClient, make_openai_text_response


def _make_jpg(tmp_path: Path, *, size=(64, 64), color=(255, 0, 0)) -> Path:
    p = tmp_path / "img.jpg"
    img = Image.new("RGB", size=size, color=color)
    img.save(p, format="JPEG", quality=90)
    return p


def test_load_and_encode_image_returns_base64_jpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    img_path = _make_jpg(tmp_path)

    # Avoid needing OPENAI_API_KEY.
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    svc = OpenAIVisionService(client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))
    b64 = svc._load_and_encode_image(str(img_path))

    raw = base64.b64decode(b64)
    assert raw[:2] == b"\xff\xd8"  # JPEG SOI


def test_load_and_encode_image_resizes_when_over_max_dim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    big = _make_jpg(tmp_path, size=(4000, 3000))
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    cfg = VisionServiceConfig(model="gpt-test", max_image_dim=512, jpeg_quality=80)
    svc = OpenAIVisionService(config=cfg, client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))

    b64 = svc._load_and_encode_image(str(big))
    raw = base64.b64decode(b64)

    # Round-trip into PIL to verify it was resized.
    out_path = Path(tmp_path) / "out.jpg"
    out_path.write_bytes(raw)
    with Image.open(out_path) as im:
        assert max(im.size) <= 512


def test_parse_result_strips_whitespace_and_validates(vision_result_json: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    svc = OpenAIVisionService(client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))

    r = svc._parse_result("\n  " + vision_result_json + "  \n")
    assert r.suspected_brand == "Rolex"
    assert r.watch_count == 1


def test_analyze_watch_retries_on_rate_limit_then_succeeds(
    tmp_path: Path,
    vision_result_json: str,
    monkeypatch: pytest.MonkeyPatch,
):
    img_path = _make_jpg(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    # Avoid depending on OpenAI SDK exception constructors.
    import repcheck.services.vision as vision_mod

    class DummyRateLimitError(Exception):
        pass

    monkeypatch.setattr(vision_mod, "RateLimitError", DummyRateLimitError)

    calls = {"n": 0}

    def _call(prompt: str, image_b64: str) -> str:  # noqa: ARG001
        calls["n"] += 1
        if calls["n"] < 2:
            raise DummyRateLimitError("rate")
        return vision_result_json

    cfg = VisionServiceConfig(model="gpt-test", max_retries=3, initial_backoff_s=0.01)
    svc = OpenAIVisionService(config=cfg, client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))
    monkeypatch.setattr(svc, "_call_openai", _call)

    slept = []
    monkeypatch.setattr("time.sleep", lambda s: slept.append(s))

    r = svc.analyze_watch(image_path=str(img_path))
    assert r.suspected_model == "Submariner"
    assert calls["n"] == 2
    assert slept  # backoff happened


def test_analyze_watch_does_not_retry_on_non_retryable_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    img_path = _make_jpg(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    cfg = VisionServiceConfig(model="gpt-test", max_retries=3, initial_backoff_s=0.01)
    svc = OpenAIVisionService(config=cfg, client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))

    import repcheck.services.vision as vision_mod

    class DummyAPIStatusError(Exception):
        def __init__(self, status_code: int):
            super().__init__(f"status={status_code}")
            self.status_code = status_code

    monkeypatch.setattr(vision_mod, "APIStatusError", DummyAPIStatusError)

    err = DummyAPIStatusError(400)

    monkeypatch.setattr(svc, "_call_openai", lambda **_: (_ for _ in ()).throw(err))
    monkeypatch.setattr("time.sleep", lambda _: (_ for _ in ()).throw(AssertionError("should not sleep")))

    with pytest.raises(Exception) as e:
        svc.analyze_watch(image_path=str(img_path))

    assert "after retries" in str(e.value)


def test_analyze_watch_retries_on_parse_error_then_succeeds(
    tmp_path: Path,
    vision_result_json: str,
    monkeypatch: pytest.MonkeyPatch,
):
    img_path = _make_jpg(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    cfg = VisionServiceConfig(model="gpt-test", max_retries=3, initial_backoff_s=0.01)
    svc = OpenAIVisionService(config=cfg, client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))

    calls = {"n": 0}

    def _call(**_):
        calls["n"] += 1
        return "{ not-json" if calls["n"] == 1 else vision_result_json

    monkeypatch.setattr(svc, "_call_openai", _call)
    monkeypatch.setattr("time.sleep", lambda _: None)

    r = svc.analyze_watch(image_path=str(img_path))
    assert r.suspected_brand == "Rolex"
    assert calls["n"] == 2


def test_analyze_watch_handles_no_watch_in_photo_edge_case(
    tmp_path: Path,
    vision_result_payload: dict,
    monkeypatch: pytest.MonkeyPatch,
):
    """Edge case: model says 0 watches / not_present; service should still parse."""

    img_path = _make_jpg(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    payload = dict(vision_result_payload)
    payload["watch_count"] = 0
    payload["suspected_brand"] = ""
    payload["suspected_model"] = ""
    payload["pass_confidence"] = 0.2

    svc = OpenAIVisionService(client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))
    monkeypatch.setattr(svc, "_call_openai", lambda **_: json.dumps(payload))

    r = svc.analyze_watch(image_path=str(img_path))
    assert r.watch_count == 0
    assert r.suspected_brand == ""


def test_analyze_watch_handles_multiple_watches_edge_case(
    tmp_path: Path,
    vision_result_payload: dict,
    monkeypatch: pytest.MonkeyPatch,
):
    img_path = _make_jpg(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    payload = dict(vision_result_payload)
    payload["watch_count"] = 3
    svc = OpenAIVisionService(client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))
    monkeypatch.setattr(svc, "_call_openai", lambda **_: json.dumps(payload))

    r = svc.analyze_watch(image_path=str(img_path))
    assert r.watch_count == 3


def test_analyze_watch_retries_on_connection_error(tmp_path: Path, vision_result_json: str, monkeypatch):
    img_path = _make_jpg(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    import repcheck.services.vision as vision_mod

    class DummyAPIConnectionError(Exception):
        pass

    monkeypatch.setattr(vision_mod, "APIConnectionError", DummyAPIConnectionError)

    cfg = VisionServiceConfig(model="gpt-test", max_retries=2, initial_backoff_s=0.01)
    svc = OpenAIVisionService(config=cfg, client=DummyOpenAIClient(lambda **_: make_openai_text_response("{}")))

    calls = {"n": 0}

    def _call(**_):
        calls["n"] += 1
        if calls["n"] == 1:
            raise DummyAPIConnectionError("conn")
        return vision_result_json

    monkeypatch.setattr(svc, "_call_openai", _call)
    monkeypatch.setattr("time.sleep", lambda _: None)

    r = svc.analyze_watch(image_path=str(img_path))
    assert r.suspected_reference == "126610LN"
