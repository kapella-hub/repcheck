from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import repcheck.cli as cli


runner = CliRunner()


class DummyVision:
    def analyze_watch(self, *, image_path: str, declared_brand=None, declared_model=None, extra_context=None):
        # minimal VisionResult-like object with model_dump
        return SimpleNamespace(
            suspected_brand="Rolex",
            suspected_model="Submariner",
            suspected_reference="126610LN",
            missing_views=["dial"],
            pass_confidence=0.9,
            red_flags=[],
            green_flags=[],
            model_dump=lambda: {"suspected_brand": "Rolex"},
        )


class DummyEngine:
    def __init__(self, vision):
        self.vision = vision

    def analyze_image(self, *, image_path: str, declared_brand=None, declared_model=None, extra_context=None):
        return SimpleNamespace(
            verdict="suspicious",
            authenticity_confidence=55,
            assessment_confidence=80,
            suspected_brand="Rolex",
            suspected_model="Submariner",
            suspected_reference="126610LN",
            missing_views=["dial"],
            reply_text="Verdict: suspicious\nReasons:\n- x",
            vision=self.vision.analyze_watch(image_path=image_path),
        )


def test_cli_config_doctor_all_missing_exits_1(monkeypatch: pytest.MonkeyPatch):
    for k in [
        "OPENAI_API_KEY",
        "X_API_KEY",
        "X_API_SECRET",
        "X_ACCESS_TOKEN",
        "X_ACCESS_TOKEN_SECRET",
    ]:
        monkeypatch.delenv(k, raising=False)

    result = runner.invoke(cli.app, ["config", "doctor"])
    assert result.exit_code == 1
    assert "Missing OpenAI vars" in result.stdout
    assert "Missing X/Twitter vars" in result.stdout


def test_cli_config_doctor_ok_exits_0(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("X_API_KEY", "x")
    monkeypatch.setenv("X_API_SECRET", "x")
    monkeypatch.setenv("X_ACCESS_TOKEN", "x")
    monkeypatch.setenv("X_ACCESS_TOKEN_SECRET", "x")

    result = runner.invoke(cli.app, ["config", "doctor"])
    assert result.exit_code == 0
    assert "All required env vars" in result.stdout


def test_cli_test_command_text_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    img = tmp_path / "x.jpg"
    img.write_bytes(b"\xff\xd8\xff" + b"0" * 50)

    monkeypatch.setattr(cli, "OpenAIVisionService", lambda: DummyVision())
    monkeypatch.setattr(cli, "AnalysisEngine", lambda vision: DummyEngine(vision))

    result = runner.invoke(cli.app, ["test", str(img)])
    assert result.exit_code == 0
    assert "Verdict: suspicious" in result.stdout


def test_cli_test_command_json_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    img = tmp_path / "x.jpg"
    img.write_bytes(b"\xff\xd8\xff" + b"0" * 50)

    monkeypatch.setattr(cli, "OpenAIVisionService", lambda: DummyVision())
    monkeypatch.setattr(cli, "AnalysisEngine", lambda vision: DummyEngine(vision))

    result = runner.invoke(cli.app, ["test", str(img), "--json"])
    assert result.exit_code == 0

    payload = json.loads(result.stdout)
    assert payload["verdict"] == "suspicious"
    assert payload["suspected_brand"] == "Rolex"
    assert "vision" in payload


def test_cli_bot_twitter_builds_bot_with_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    # Don't actually run forever.
    built = {}

    class DummyBot:
        def __init__(self, config):
            self.config = config

        def run_forever(self):
            built["ran"] = True

    monkeypatch.setattr(cli, "TwitterBot", SimpleNamespace(from_env=lambda config: DummyBot(config)))

    state_path = tmp_path / "state.json"
    result = runner.invoke(cli.app, ["bot", "twitter", "--poll-interval", "0.5", "--state-path", str(state_path)])
    assert result.exit_code == 0
    assert built.get("ran") is True
