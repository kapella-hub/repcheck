"""OpenAI Vision adapter.

This module is intentionally small and mockable. It wraps the OpenAI SDK and provides:
- image loading/encoding
- structured JSON output parsing
- basic retry/backoff

MVP scope: single-pass "global scan" analysis.

Environment:
- OPENAI_API_KEY (required)
- OPENAI_MODEL_VISION (optional; default chosen in code)
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Literal

from openai import APIConnectionError, APIStatusError, OpenAI, RateLimitError
from pydantic import BaseModel, Field, ValidationError
from PIL import Image

logger = logging.getLogger(__name__)


Severity = Literal["low", "medium", "high"]
Visibility = Literal["clear", "partial", "uncertain", "not_present"]


class Flag(BaseModel):
    tell_code: str = Field(default="", description="Optional internal tell code")
    description: str
    severity: Severity = "medium"
    visibility: Visibility = "uncertain"
    evidence: str = ""
    needs_more_photos: bool = False


class ImageQuality(BaseModel):
    lighting: Literal["good", "mixed", "poor"] = "mixed"
    focus: Literal["sharp", "soft", "blurry"] = "soft"
    angle: Literal["front", "tilted", "side", "unknown"] = "unknown"
    occlusions: list[str] = Field(default_factory=list)
    notes: str = ""


class VisionResult(BaseModel):
    watch_count: int = 1

    suspected_brand: str = ""
    suspected_model: str = ""
    suspected_reference: str = ""
    confidence_brand_model: float = 0.0

    observations: dict[str, list[str]] = Field(default_factory=dict)
    red_flags: list[Flag] = Field(default_factory=list)
    green_flags: list[Flag] = Field(default_factory=list)

    image_quality: ImageQuality = Field(default_factory=ImageQuality)
    missing_views: list[str] = Field(default_factory=list)
    model_notes: str = ""

    pass_confidence: float = 0.0


@dataclass(frozen=True)
class VisionServiceConfig:
    model: str
    max_image_dim: int = 2048
    jpeg_quality: int = 90
    timeout_s: float = 60.0
    max_retries: int = 4
    initial_backoff_s: float = 1.0


class VisionServiceError(RuntimeError):
    """Raised when the vision service fails after retries."""


class OpenAIVisionService:
    """Wrapper around OpenAI Vision-capable models."""

    PROMPT_VERSION = "vision-auth-v1.0.0"

    def __init__(self, config: VisionServiceConfig | None = None, client: OpenAI | None = None):
        model = os.getenv("OPENAI_MODEL_VISION") or "gpt-4o-mini"
        self.config = config or VisionServiceConfig(model=model)
        self._client = client or OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

        if not os.getenv("OPENAI_API_KEY") and client is None:
            # OpenAI() will also raise later; fail early with a clear message.
            raise ValueError("OPENAI_API_KEY is not set")

    def analyze_watch(
        self,
        *,
        image_path: str,
        declared_brand: str | None = None,
        declared_model: str | None = None,
        extra_context: str | None = None,
    ) -> VisionResult:
        """Analyze a single image of a watch.

        Returns a structured VisionResult. Any networking/transient errors are retried.
        """

        img_b64 = self._load_and_encode_image(image_path)
        prompt = self._build_prompt(
            declared_brand=declared_brand, declared_model=declared_model, extra_context=extra_context
        )

        last_err: Exception | None = None
        backoff = self.config.initial_backoff_s

        for attempt in range(1, self.config.max_retries + 1):
            try:
                raw = self._call_openai(prompt=prompt, image_b64=img_b64)
                return self._parse_result(raw)
            except (RateLimitError, APIConnectionError, APIStatusError) as e:
                last_err = e
                retryable = True
                if isinstance(e, APIStatusError) and e.status_code is not None:
                    retryable = 500 <= e.status_code < 600
                if not retryable or attempt == self.config.max_retries:
                    break

                sleep_s = backoff
                backoff = min(backoff * 2, 20)
                logger.warning(
                    "OpenAI vision call failed (attempt %s/%s): %s; sleeping %.1fs",
                    attempt,
                    self.config.max_retries,
                    type(e).__name__,
                    sleep_s,
                )
                time.sleep(sleep_s)
            except (json.JSONDecodeError, ValidationError) as e:
                # Treat schema/parse failures as retryable once or twice: sometimes the model emits
                # invalid JSON under load.
                last_err = e
                if attempt == self.config.max_retries:
                    break
                logger.warning(
                    "Vision output parse failed (attempt %s/%s): %s; retrying",
                    attempt,
                    self.config.max_retries,
                    type(e).__name__,
                )
                time.sleep(backoff)
                backoff = min(backoff * 2, 20)

        raise VisionServiceError(f"Vision analysis failed after retries: {last_err}")

    def _call_openai(self, *, prompt: str, image_b64: str) -> str:
        """Call OpenAI Responses API and return the model text."""

        # NOTE: OpenAI Python SDK returns a Responses object; output_text is a convenience.
        resp = self._client.responses.create(
            model=self.config.model,
            input=[
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": prompt},
                        {
                            "type": "input_image",
                            "image_url": f"data:image/jpeg;base64,{image_b64}",
                        },
                    ],
                }
            ],
            temperature=0.2,
        )
        return resp.output_text

    def _build_prompt(
        self, *, declared_brand: str | None, declared_model: str | None, extra_context: str | None
    ) -> str:
        brand_hint = declared_brand or ""
        model_hint = declared_model or ""

        # Prompting strategy: constrain output, separate observation vs interpretation, and
        # explicitly force the model to say "uncertain" when it can't see something.
        return (
            "You are RepCheck, an expert watch authenticator. Be conservative. "
            "Do not guess details you cannot see. Separate observations from conclusions.\n\n"
            "Return ONLY valid JSON matching this schema (no markdown, no commentary):\n"
            "{\n"
            '  "watch_count": 1,\n'
            '  "suspected_brand": "",\n'
            '  "suspected_model": "",\n'
            '  "suspected_reference": "",\n'
            '  "confidence_brand_model": 0.0,\n'
            '  "observations": {"dial": [], "hands": [], "markers": [], "date": [], "bezel": [], '
            '"rehaut": [], "case": [], "crown": [], "bracelet": [], "clasp": [], '
            '"engraving_serial": [], "movement": [], "packaging_papers": []},\n'
            '  "red_flags": [{"tell_code":"", "description":"", "severity":"low|medium|high", '
            '"visibility":"clear|partial|uncertain|not_present", "evidence":"", '
            '"needs_more_photos": false}],\n'
            '  "green_flags": [{"tell_code":"", "description":"", "severity":"low|medium|high", '
            '"visibility":"clear|partial|uncertain|not_present", "evidence":"", '
            '"needs_more_photos": false}],\n'
            '  "image_quality": {"lighting":"good|mixed|poor", "focus":"sharp|soft|blurry", '
            '"angle":"front|tilted|side|unknown", "occlusions": [], "notes": ""},\n'
            '  "missing_views": [],\n'
            '  "model_notes": "",\n'
            '  "pass_confidence": 0.0\n'
            "}\n\n"
            f"Prompt version: {self.PROMPT_VERSION}\n"
            f"User-declared brand (may be wrong): {brand_hint!r}\n"
            f"User-declared model (may be wrong): {model_hint!r}\n"
            f"Extra context: {extra_context or ''}\n\n"
            "Task:\n"
            "1) Identify probable brand/model/reference if possible (top choice only).\n"
            "2) List observable features by component.\n"
            "3) List red flags (replica-consistent) and green flags (gen-consistent).\n"
            "4) If image quality or missing angles prevent key checks, say so and fill missing_views.\n"
            "5) Provide pass_confidence from 0.0 to 1.0 based on photo quality + coverage.\n"
        )

    def _parse_result(self, text: str) -> VisionResult:
        # Some models sometimes prefix whitespace; strip.
        text = text.strip()
        data = json.loads(text)
        return VisionResult.model_validate(data)

    def _load_and_encode_image(self, image_path: str) -> str:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            w, h = img.size
            max_dim = max(w, h)
            if max_dim > self.config.max_image_dim:
                scale = self.config.max_image_dim / float(max_dim)
                new_w = max(1, int(w * scale))
                new_h = max(1, int(h * scale))
                img = img.resize((new_w, new_h))

            # Encode as JPEG in memory.
            from io import BytesIO

            buf = BytesIO()
            img.save(buf, format="JPEG", quality=self.config.jpeg_quality, optimize=True)
            b = buf.getvalue()
            return base64.b64encode(b).decode("ascii")
