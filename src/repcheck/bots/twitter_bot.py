"""Twitter/X bot (MVP).

Implements a simple mentions listener using polling (not streaming) via Tweepy.

Responsibilities:
- poll for mentions of the authenticated user
- extract attached photos
- run RepCheck analysis
- reply with snarky-but-helpful verdict

Environment (see docs/API_KEYS.md):
- X_API_KEY
- X_API_SECRET
- X_ACCESS_TOKEN
- X_ACCESS_TOKEN_SECRET

Optional (recommended):
- X_BEARER_TOKEN (for higher-rate read access)
- X_USER_ID (numeric). If not provided, X_USERNAME may be used to look it up.

Notes:
- This is an MVP and intentionally avoids a persistent DB; it stores since_id in a local file
  if configured.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import tweepy
from tweepy.errors import TooManyRequests

from repcheck.analysis import AnalysisEngine
from repcheck.services.vision import OpenAIVisionService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TwitterBotConfig:
    poll_interval_s: float = 20.0
    state_path: str = ".repcheck-twitter-state.json"
    max_images_per_tweet: int = 2


class TwitterBot:
    def __init__(self, engine: AnalysisEngine, *, config: TwitterBotConfig | None = None) -> None:
        self.engine = engine
        self.config = config or TwitterBotConfig()
        self.client = self._build_client()
        self.user_id = self._resolve_user_id()
        self._state_path = Path(self.config.state_path)

    @classmethod
    def from_env(cls, *, config: TwitterBotConfig | None = None) -> "TwitterBot":
        vision = OpenAIVisionService()
        engine = AnalysisEngine(vision)
        return cls(engine, config=config)

    def run_forever(self) -> None:
        since_id = self._load_since_id()
        logger.info("TwitterBot starting (user_id=%s, since_id=%s)", self.user_id, since_id)

        while True:
            try:
                since_id = self._poll_once(since_id=since_id) or since_id
                if since_id is not None:
                    self._save_since_id(since_id)
                time.sleep(self.config.poll_interval_s)
            except TooManyRequests as e:
                # Basic rate-limit handling: honor reset time if present.
                reset = getattr(e.response, "headers", {}).get("x-rate-limit-reset") if e.response else None
                if reset and str(reset).isdigit():
                    sleep_s = max(5.0, float(int(reset) - int(time.time())) + 1.0)
                else:
                    sleep_s = 60.0
                logger.warning("Rate limited by X API; sleeping %.1fs", sleep_s)
                time.sleep(sleep_s)
            except KeyboardInterrupt:
                raise
            except Exception:
                logger.exception("TwitterBot loop error")
                time.sleep(5.0)

    def _poll_once(self, *, since_id: str | None) -> str | None:
        resp = self.client.get_users_mentions(
            id=self.user_id,
            since_id=since_id,
            expansions=["attachments.media_keys", "author_id", "referenced_tweets.id"],
            media_fields=["url", "type"],
            tweet_fields=["conversation_id", "created_at", "attachments"],
            max_results=10,
        )
        tweets = resp.data or []
        includes = resp.includes or {}
        media = {m.media_key: m for m in includes.get("media", [])} if includes else {}

        if not tweets:
            return None

        # Process oldest first so the since_id can move forward.
        tweets_sorted = sorted(tweets, key=lambda t: int(t.id))
        latest_id: str | None = None

        for t in tweets_sorted:
            latest_id = t.id
            try:
                self._handle_mention(tweet=t, media_by_key=media)
            except TooManyRequests:
                raise
            except Exception:
                logger.exception("Failed to handle mention tweet_id=%s", t.id)

        return latest_id

    def _handle_mention(self, *, tweet: tweepy.Tweet, media_by_key: dict[str, Any]) -> None:
        # Skip if it's our own tweet (paranoia).
        if getattr(tweet, "author_id", None) == self.user_id:
            return

        image_urls = self._extract_photo_urls(tweet=tweet, media_by_key=media_by_key)
        if not image_urls:
            self._reply(
                tweet_id=tweet.id,
                text=(
                    "I need at least one *clear* watch photo to do my job. "
                    "Reply with a straight-on dial shot (no flash, minimal glare)."
                ),
            )
            return

        with TemporaryDirectory() as tmpdir:
            tmpdir_p = Path(tmpdir)
            local_paths: list[Path] = []
            for i, url in enumerate(image_urls[: self.config.max_images_per_tweet]):
                p = tmpdir_p / f"tweet_{tweet.id}_{i}.jpg"
                self._download(url, p)
                local_paths.append(p)

            # MVP: analyze first image only (cheaper).
            result = self.engine.analyze_image(image_path=str(local_paths[0]))
            self._reply(tweet_id=tweet.id, text=result.reply_text)

    def _extract_photo_urls(self, *, tweet: tweepy.Tweet, media_by_key: dict[str, Any]) -> list[str]:
        attachments = getattr(tweet, "attachments", None) or {}
        keys = attachments.get("media_keys") or []
        urls: list[str] = []
        for k in keys:
            m = media_by_key.get(k)
            if not m:
                continue
            if getattr(m, "type", None) != "photo":
                continue
            url = getattr(m, "url", None)
            if url:
                urls.append(url)
        return urls

    def _reply(self, *, tweet_id: str, text: str) -> None:
        # X has a 280 char limit. Keep it tight; truncate with a hint.
        if len(text) > 275:
            text = text[:272].rstrip() + "…"
        self.client.create_tweet(text=text, in_reply_to_tweet_id=tweet_id)

    def _download(self, url: str, out_path: Path) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": "repcheck-bot/0.1"})
        with urllib.request.urlopen(req, timeout=30) as r:
            out_path.write_bytes(r.read())

    def _build_client(self) -> tweepy.Client:
        api_key = os.getenv("X_API_KEY")
        api_secret = os.getenv("X_API_SECRET")
        access_token = os.getenv("X_ACCESS_TOKEN")
        access_secret = os.getenv("X_ACCESS_TOKEN_SECRET")
        bearer = os.getenv("X_BEARER_TOKEN")

        missing = [k for k, v in {
            "X_API_KEY": api_key,
            "X_API_SECRET": api_secret,
            "X_ACCESS_TOKEN": access_token,
            "X_ACCESS_TOKEN_SECRET": access_secret,
        }.items() if not v]
        if missing:
            raise ValueError(f"Missing X credentials: {', '.join(missing)}")

        return tweepy.Client(
            bearer_token=bearer,
            consumer_key=api_key,
            consumer_secret=api_secret,
            access_token=access_token,
            access_token_secret=access_secret,
            wait_on_rate_limit=False,
        )

    def _resolve_user_id(self) -> str:
        if os.getenv("X_USER_ID"):
            return os.getenv("X_USER_ID")  # type: ignore[return-value]
        username = os.getenv("X_USERNAME")
        if not username:
            raise ValueError("Set X_USER_ID or X_USERNAME")
        u = self.client.get_user(username=username)
        if not u.data or not u.data.id:
            raise RuntimeError("Could not resolve X user id")
        return str(u.data.id)

    def _load_since_id(self) -> str | None:
        if not self._state_path.exists():
            return None
        try:
            data = json.loads(self._state_path.read_text("utf-8"))
            return data.get("since_id")
        except Exception:
            logger.warning("Could not read state file %s; starting fresh", self._state_path)
            return None

    def _save_since_id(self, since_id: str) -> None:
        self._state_path.write_text(json.dumps({"since_id": since_id}), "utf-8")
