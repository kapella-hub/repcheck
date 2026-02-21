"""RepCheck analysis engine.

Coordinates between inbound images (from CLI/bots) and the vision service.
Applies basic business logic for confidence thresholds and crafts user-facing text.

MVP: single-image, single-pass analysis.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Protocol

from repcheck.services.vision import Flag, VisionResult

logger = logging.getLogger(__name__)


Verdict = Literal["authentic", "suspicious", "likely_fake", "inconclusive"]


class VisionService(Protocol):
    def analyze_watch(
        self,
        *,
        image_path: str,
        declared_brand: str | None = None,
        declared_model: str | None = None,
        extra_context: str | None = None,
    ) -> VisionResult: ...


@dataclass(frozen=True)
class AnalysisConfig:
    # Thresholds from TECHNICAL_DESIGN.md (tunable)
    authentic_min_auth: int = 85
    authentic_min_assessment: int = 70

    likely_fake_max_auth: int = 40
    inconclusive_max_assessment: int = 40


@dataclass(frozen=True)
class AnalysisResult:
    verdict: Verdict
    authenticity_confidence: int  # 0-100
    assessment_confidence: int  # 0-100
    suspected_brand: str
    suspected_model: str
    suspected_reference: str
    top_reasons: list[str]
    missing_views: list[str]
    reply_text: str
    vision: VisionResult


class AnalysisEngine:
    def __init__(self, vision: VisionService, config: AnalysisConfig | None = None) -> None:
        self.vision = vision
        self.config = config or AnalysisConfig()

    def analyze_image(
        self,
        *,
        image_path: str,
        declared_brand: str | None = None,
        declared_model: str | None = None,
        extra_context: str | None = None,
    ) -> AnalysisResult:
        vision = self.vision.analyze_watch(
            image_path=image_path,
            declared_brand=declared_brand,
            declared_model=declared_model,
            extra_context=extra_context,
        )

        authenticity = self._score_authenticity(vision)
        assessment = self._score_assessment(vision)
        verdict = self._verdict(authenticity=authenticity, assessment=assessment, vision=vision)

        top_reasons = self._top_reasons(vision)
        reply_text = self._format_reply(
            verdict=verdict,
            authenticity=authenticity,
            assessment=assessment,
            vision=vision,
            top_reasons=top_reasons,
        )

        self._log_analysis(vision=vision, verdict=verdict, authenticity=authenticity, assessment=assessment)

        return AnalysisResult(
            verdict=verdict,
            authenticity_confidence=authenticity,
            assessment_confidence=assessment,
            suspected_brand=vision.suspected_brand,
            suspected_model=vision.suspected_model,
            suspected_reference=vision.suspected_reference,
            top_reasons=top_reasons,
            missing_views=vision.missing_views,
            reply_text=reply_text,
            vision=vision,
        )

    def _score_assessment(self, vision: VisionResult) -> int:
        # Prefer model-provided pass_confidence. Clamp to [0, 100].
        qc = int(round(max(0.0, min(1.0, vision.pass_confidence)) * 100))

        # Guardrail: missing many critical views should cap QC.
        if len(vision.missing_views) >= 4:
            qc = min(qc, 55)
        if len(vision.missing_views) >= 6:
            qc = min(qc, 40)
        return qc

    def _score_authenticity(self, vision: VisionResult) -> int:
        """Compute a rough authenticity probability from flags.

        This is a deliberately simple heuristic for the MVP. It should be replaced with
        calibrated tell weights from a knowledge base.
        """

        def weight(flag: Flag) -> float:
            sev = {"low": 0.5, "medium": 1.0, "high": 2.0}[flag.severity]
            vis = {"clear": 1.0, "partial": 0.6, "uncertain": 0.25, "not_present": 0.0}[flag.visibility]
            return sev * vis

        red = sum(weight(f) for f in vision.red_flags)
        green = sum(weight(f) for f in vision.green_flags)

        # Start at 50/50 prior and move based on evidence.
        score = 50.0
        score -= red * 12.0
        score += green * 8.0

        # If we can't even ID the watch, keep it near the prior.
        if not vision.suspected_brand and not vision.suspected_model:
            score = (score + 50.0) / 2.0

        return int(round(max(0.0, min(100.0, score))))

    def _verdict(self, *, authenticity: int, assessment: int, vision: VisionResult) -> Verdict:
        if assessment < self.config.inconclusive_max_assessment:
            return "inconclusive"

        # Fast-path: multiple watches in one photo is inherently messy.
        if vision.watch_count and vision.watch_count > 1:
            return "inconclusive"

        # Likely fake if very low authenticity OR a clear high-severity red flag.
        if authenticity <= self.config.likely_fake_max_auth:
            return "likely_fake"
        if any(f.severity == "high" and f.visibility == "clear" for f in vision.red_flags):
            return "likely_fake"

        if (
            authenticity >= self.config.authentic_min_auth
            and assessment >= self.config.authentic_min_assessment
            and not any(f.severity == "high" and f.visibility == "clear" for f in vision.red_flags)
        ):
            return "authentic"

        return "suspicious"

    def _top_reasons(self, vision: VisionResult) -> list[str]:
        reasons: list[str] = []

        # Prefer concrete evidence strings.
        for f in sorted(vision.red_flags, key=lambda x: (x.severity != "high", x.visibility != "clear")):
            if f.evidence:
                reasons.append(f"Red flag: {f.description} — {f.evidence}")
            else:
                reasons.append(f"Red flag: {f.description}")
            if len(reasons) >= 2:
                break

        for f in sorted(vision.green_flags, key=lambda x: (x.severity != "high", x.visibility != "clear")):
            if f.evidence:
                reasons.append(f"Green flag: {f.description} — {f.evidence}")
            else:
                reasons.append(f"Green flag: {f.description}")
            if len(reasons) >= 3:
                break

        if not reasons:
            reasons.append("Not enough clear tells in this photo to make a strong call.")

        return reasons

    def _format_reply(
        self,
        *,
        verdict: Verdict,
        authenticity: int,
        assessment: int,
        vision: VisionResult,
        top_reasons: list[str],
    ) -> str:
        # Snarky-but-helpful and conservative.
        header = {
            "authentic": "Looks consistent with gen from what’s visible.",
            "likely_fake": "Yeah… I’m leaning replica based on what I can actually see.",
            "suspicious": "Mixed signals. I’m not ready to call it clean.",
            "inconclusive": "Can’t call it from this photo. And no, I’m not ‘guessing’ for free.",
        }[verdict]

        id_line = ""
        if vision.suspected_brand or vision.suspected_model:
            parts = " ".join(p for p in [vision.suspected_brand, vision.suspected_model] if p).strip()
            if vision.suspected_reference:
                parts = f"{parts} ({vision.suspected_reference})".strip()
            id_line = f"ID guess: {parts}"

        bullets = "\n".join(f"- {r}" for r in top_reasons[:3])
        missing = ""
        if vision.missing_views:
            req = ", ".join(vision.missing_views[:4])
            missing = f"Need: {req}" + ("" if len(vision.missing_views) <= 4 else ", …")

        disclaimer = "Photo-based assessment, not a guarantee. If it’s expensive: get a pro to confirm."

        lines = [
            header,
            f"Verdict: {verdict.replace('_', ' ')}",
            f"Authenticity confidence: {authenticity}/100",
            f"Assessment confidence (photo quality/coverage): {assessment}/100",
        ]
        if id_line:
            lines.append(id_line)
        lines.extend(["Reasons:", bullets])
        if missing:
            lines.append(missing)
        lines.append(disclaimer)
        return "\n".join(lines).strip()

    def _log_analysis(self, *, vision: VisionResult, verdict: Verdict, authenticity: int, assessment: int) -> None:
        payload = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "verdict": verdict,
            "authenticity_confidence": authenticity,
            "assessment_confidence": assessment,
            "suspected_brand": vision.suspected_brand,
            "suspected_model": vision.suspected_model,
            "suspected_reference": vision.suspected_reference,
            "red_flags": [f.model_dump() for f in vision.red_flags],
            "green_flags": [f.model_dump() for f in vision.green_flags],
            "missing_views": vision.missing_views,
            "prompt_version": getattr(self.vision, "PROMPT_VERSION", None),
        }
        logger.info("repcheck.analysis %s", json.dumps(payload, ensure_ascii=False))
