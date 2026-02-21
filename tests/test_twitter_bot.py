from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from tweepy.errors import TooManyRequests

from repcheck.bots.twitter_bot import TwitterBot, TwitterBotConfig


@dataclass
class DummyAnalysisResult:
    reply_text: str


class DummyEngine:
    def __init__(self, reply_text: str = "OK"):
        self.reply_text = reply_text
        self.calls = []

    def analyze_image(self, *, image_path: str, declared_brand=None, declared_model=None, extra_context=None):
        self.calls.append(
            {
                "image_path": image_path,
                "declared_brand": declared_brand,
                "declared_model": declared_model,
                "extra_context": extra_context,
            }
        )
        return DummyAnalysisResult(reply_text=self.reply_text)


class DummyClient:
    def __init__(self):
        self.created = []
        self.mentions_calls = []

    def get_users_mentions(self, **kwargs):  # noqa: ANN003
        self.mentions_calls.append(kwargs)
        return SimpleNamespace(data=[], includes={})

    def create_tweet(self, **kwargs):  # noqa: ANN003
        self.created.append(kwargs)
        return SimpleNamespace(data={"id": "999"})

    def get_user(self, *, username: str):
        return SimpleNamespace(data=SimpleNamespace(id="123"))


def _tweet(*, id: str, author_id: str | None = "777", media_keys=None):
    t = SimpleNamespace(id=id, author_id=author_id)
    if media_keys is not None:
        t.attachments = {"media_keys": media_keys}
    return t


def _media(*, key: str, type: str = "photo", url: str = "http://example.com/x.jpg"):
    return SimpleNamespace(media_key=key, type=type, url=url)


def _make_bot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, engine=None, client=None) -> TwitterBot:
    # Avoid env credential validation by bypassing __init__ pieces.
    engine = engine or DummyEngine()
    cfg = TwitterBotConfig(state_path=str(tmp_path / "state.json"), poll_interval_s=0.01)

    bot = TwitterBot.__new__(TwitterBot)
    bot.engine = engine
    bot.config = cfg
    bot.client = client or DummyClient()
    bot.user_id = "123"
    bot._state_path = Path(cfg.state_path)
    return bot


def test_extract_photo_urls_filters_non_photos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)

    t = _tweet(id="10", media_keys=["m1", "m2", "m3"])
    media_by_key = {
        "m1": _media(key="m1", type="photo", url="http://a/1.jpg"),
        "m2": _media(key="m2", type="video", url="http://a/2.mp4"),
        "m3": _media(key="m3", type="photo", url=None),
    }

    urls = bot._extract_photo_urls(tweet=t, media_by_key=media_by_key)
    assert urls == ["http://a/1.jpg"]


def test_reply_truncates_to_fit_280_chars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)

    long = "x" * 1000
    bot._reply(tweet_id="1", text=long)

    assert bot.client.created
    sent = bot.client.created[-1]["text"]
    assert len(sent) <= 275
    assert sent.endswith("…")


def test_state_persistence_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)

    assert bot._load_since_id() is None
    bot._save_since_id("555")
    assert json.loads((tmp_path / "state.json").read_text("utf-8")) == {"since_id": "555"}
    assert bot._load_since_id() == "555"


def test_state_load_handles_corrupt_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog):
    bot = _make_bot(tmp_path, monkeypatch)

    bot._state_path.write_text("not-json", "utf-8")
    since = bot._load_since_id()
    assert since is None


def test_poll_once_processes_oldest_first_and_returns_latest_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)

    handled = []
    monkeypatch.setattr(bot, "_handle_mention", lambda tweet, media_by_key: handled.append(tweet.id))

    tweets = [_tweet(id="200"), _tweet(id="100"), _tweet(id="150")]
    bot.client.get_users_mentions = lambda **_: SimpleNamespace(data=tweets, includes={"media": []})

    latest = bot._poll_once(since_id=None)
    assert handled == ["100", "150", "200"]
    assert latest == "200"


def test_handle_mention_replies_with_instructions_when_no_photos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)
    t = _tweet(id="1", media_keys=[])

    bot._handle_mention(tweet=t, media_by_key={})

    assert bot.client.created
    assert "need at least one" in bot.client.created[-1]["text"].lower()


def test_handle_mention_downloads_photos_and_replies_with_engine_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = DummyEngine(reply_text="Verdict: suspicious")
    bot = _make_bot(tmp_path, monkeypatch, engine=engine)

    t = _tweet(id="1", media_keys=["m1", "m2"])
    media_by_key = {
        "m1": _media(key="m1", url="http://example.com/1.jpg"),
        "m2": _media(key="m2", url="http://example.com/2.jpg"),
    }

    # Don't hit network; write a valid JPEG file.
    def fake_download(url: str, out_path: Path):  # noqa: ARG001
        out_path.write_bytes(b"\xff\xd8\xff" + b"0" * 100 + b"\xff\xd9")

    monkeypatch.setattr(bot, "_download", fake_download)

    bot._handle_mention(tweet=t, media_by_key=media_by_key)

    assert engine.calls
    assert bot.client.created
    assert bot.client.created[-1]["in_reply_to_tweet_id"] == "1"
    assert "Verdict: suspicious" in bot.client.created[-1]["text"]


def test_handle_mention_skips_own_tweet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)
    t = _tweet(id="1", author_id="123", media_keys=["m1"])

    bot._handle_mention(tweet=t, media_by_key={"m1": _media(key="m1")})
    assert bot.client.created == []


def test_run_forever_rate_limit_honors_reset_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)

    # First iteration: raise TooManyRequests with a reset time ~10s from now.
    reset = str(int(time.time()) + 10)
    resp = SimpleNamespace(headers={"x-rate-limit-reset": reset})
    err = TooManyRequests("rate", response=resp)

    calls = {"n": 0}

    def poll_once(*, since_id):  # noqa: ARG001
        calls["n"] += 1
        if calls["n"] == 1:
            raise err
        raise KeyboardInterrupt

    monkeypatch.setattr(bot, "_poll_once", poll_once)

    sleeps = []
    monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))

    with pytest.raises(KeyboardInterrupt):
        bot.run_forever()

    assert any(s >= 5.0 for s in sleeps)


def test_run_forever_saves_since_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bot = _make_bot(tmp_path, monkeypatch)

    # Make one poll return new since_id then stop.
    calls = {"n": 0}

    def poll_once(*, since_id):  # noqa: ARG001
        calls["n"] += 1
        if calls["n"] == 1:
            return "999"
        raise KeyboardInterrupt

    monkeypatch.setattr(bot, "_poll_once", poll_once)
    monkeypatch.setattr("time.sleep", lambda _: None)

    with pytest.raises(KeyboardInterrupt):
        bot.run_forever()

    assert bot._state_path.exists()
    assert json.loads(bot._state_path.read_text("utf-8"))["since_id"] == "999"
