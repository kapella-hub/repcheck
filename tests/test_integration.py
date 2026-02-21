from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from repcheck.analysis import AnalysisEngine
from repcheck.bots.twitter_bot import TwitterBot, TwitterBotConfig
from repcheck.services.vision import Flag, VisionResult


class FakeVision:
    def __init__(self, vision_result: VisionResult):
        self.PROMPT_VERSION = "integration-test"
        self._r = vision_result

    def analyze_watch(self, *, image_path: str, declared_brand=None, declared_model=None, extra_context=None):
        return self._r


class DummyClient:
    def __init__(self):
        self.created = []

    def create_tweet(self, **kwargs):  # noqa: ANN003
        self.created.append(kwargs)


def _make_bot(tmp_path: Path, engine: AnalysisEngine) -> TwitterBot:
    cfg = TwitterBotConfig(state_path=str(tmp_path / "state.json"), poll_interval_s=0.01)
    bot = TwitterBot.__new__(TwitterBot)
    bot.engine = engine
    bot.config = cfg
    bot.client = DummyClient()
    bot.user_id = "123"
    bot._state_path = Path(cfg.state_path)
    return bot


def test_end_to_end_mention_to_analysis_to_reply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    vision = VisionResult(
        suspected_brand="Rolex",
        suspected_model="Submariner",
        pass_confidence=0.9,
        red_flags=[Flag(description="Date font looks off", severity="high", visibility="clear")],
        missing_views=["caseback", "movement"],
    )
    engine = AnalysisEngine(FakeVision(vision))
    bot = _make_bot(tmp_path, engine)

    # Tweet with one image
    tweet = SimpleNamespace(id="777", author_id="999", attachments={"media_keys": ["m1"]})
    media_by_key = {"m1": SimpleNamespace(media_key="m1", type="photo", url="http://example.com/1.jpg")}

    # Download writes a fake jpeg so the temp file exists.
    monkeypatch.setattr(bot, "_download", lambda url, out_path: out_path.write_bytes(b"\xff\xd8\xff" + b"0" * 50))

    bot._handle_mention(tweet=tweet, media_by_key=media_by_key)

    assert bot.client.created
    text = bot.client.created[-1]["text"]
    assert "Verdict:" in text
    assert "likely fake" in text.lower()


def test_poll_once_continues_on_handler_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog):
    """Integration-ish: _poll_once should catch exceptions per tweet and continue."""

    engine = AnalysisEngine(FakeVision(VisionResult(pass_confidence=0.9)))
    bot = _make_bot(tmp_path, engine)

    tweets = [SimpleNamespace(id="100", author_id="999"), SimpleNamespace(id="200", author_id="999")]
    bot.client.get_users_mentions = lambda **_: SimpleNamespace(data=tweets, includes={"media": []})

    def handler(*, tweet, media_by_key):  # noqa: ARG001
        if tweet.id == "100":
            raise RuntimeError("boom")

    monkeypatch.setattr(bot, "_handle_mention", handler)

    with caplog.at_level("ERROR"):
        latest = bot._poll_once(since_id=None)

    assert latest == "200"
    assert any("Failed to handle mention" in rec.message for rec in caplog.records)
