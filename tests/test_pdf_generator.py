from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from repcheck.services.pdf_generator import PDFGenerationError, PDFReportData, PDFReportGenerator, WatchInfo


@pytest.mark.parametrize(
    "verdict,expected_word",
    [
        ("authentic", b"Authentic"),
        ("suspicious", b"Suspicious"),
        ("likely_fake", b"Likely Fake"),
        ("inconclusive", b"Inconclusive"),
    ],
)
def test_pdf_generator_produces_valid_pdf_bytes_for_all_verdicts(verdict: str, expected_word: bytes) -> None:
    gen = PDFReportGenerator()

    data = PDFReportData(
        report_id="RC-TEST-0001",
        created_at=datetime(2026, 2, 21, 8, 0, tzinfo=timezone.utc),
        watch=WatchInfo(brand="Rolex", model="Submariner", reference="126610LN"),
        verdict=verdict,  # type: ignore[arg-type]
        authenticity_confidence=62,
        assessment_confidence=58,
        key_findings=(
            "Red flag: Cyclops magnification appears low vs expected — partial visibility.",
            "Green flag: Bezel pip placement looks centered — clear.",
            "Not enough clarity to verify rehaut engraving alignment.",
        ),
        red_flags=("Cyclops magnification appears low vs expected.",),
        green_flags=("Bezel pip placement looks centered.",),
        missing_views=("Straight-on dial (no glare)", "Crown side profile", "Clasp engravings"),
        model_notes="Reference uncertain; top candidate is 126610LN based on bezel + case shape.",
    )

    pdf_bytes = gen.generate(data=data)

    assert isinstance(pdf_bytes, (bytes, bytearray))
    assert len(pdf_bytes) > 2_000
    assert pdf_bytes[:4] == b"%PDF"
    assert b"RepCheck" in pdf_bytes  # watermark/wordmark
    assert b"RC-TEST-0001" in pdf_bytes
    # Some ReportLab builds may compress streams; verdict label often appears uncompressed.
    assert expected_word in pdf_bytes


def test_pdf_generator_tolerates_missing_optional_fields() -> None:
    gen = PDFReportGenerator()

    data = PDFReportData(
        report_id="RC-TEST-EMPTY",
        created_at=datetime(2026, 2, 21, 8, 0, tzinfo=timezone.utc),
        watch=WatchInfo(brand="", model="", reference=""),
        verdict="inconclusive",
        authenticity_confidence=0,
        assessment_confidence=0,
        key_findings=(),
        red_flags=(),
        green_flags=(),
        missing_views=(),
        model_notes="",
    )

    pdf_bytes = gen.generate(data=data)
    assert pdf_bytes[:4] == b"%PDF"


def test_pdf_generator_wraps_internal_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    gen = PDFReportGenerator()

    # Force the internal ReportLab build to fail.
    monkeypatch.setattr(
        "repcheck.services.pdf_generator.SimpleDocTemplate",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )

    data = PDFReportData(
        report_id="RC-TEST-ERR",
        created_at=datetime(2026, 2, 21, 8, 0, tzinfo=timezone.utc),
        watch=WatchInfo(brand="Rolex", model="Submariner", reference=""),
        verdict="suspicious",
        authenticity_confidence=50,
        assessment_confidence=50,
        key_findings=("x",),
    )

    with pytest.raises(PDFGenerationError) as e:
        gen.generate(data=data)

    assert "Failed to generate PDF report" in str(e.value)


def test_report_data_from_analysis_result_is_defensive() -> None:
    from repcheck.services.pdf_generator import report_data_from_analysis_result

    class DummyFlag:
        def __init__(self, description):
            self.description = description

    analysis_result = SimpleNamespace(
        verdict="suspicious",
        suspected_brand=None,
        suspected_model="Submariner",
        suspected_reference=None,
        authenticity_confidence=101,  # should clamp
        assessment_confidence=-5,  # should clamp
        top_reasons=["a", "", None],
        vision=SimpleNamespace(
            red_flags=[DummyFlag("r1"), DummyFlag("")],
            green_flags=[DummyFlag("g1")],
            missing_views=["dial", ""],
            model_notes=None,
        ),
    )

    data = report_data_from_analysis_result(
        report_id="RC-X",
        created_at=datetime(2026, 2, 21, 8, 0, tzinfo=timezone.utc),
        analysis_result=analysis_result,
    )

    assert data.verdict == "suspicious"
    assert data.watch.brand == ""  # None -> ""
    assert data.watch.model == "Submariner"
    assert data.authenticity_confidence == 100
    assert data.assessment_confidence == 0
    assert data.red_flags == ("r1",)
    assert data.green_flags == ("g1",)
    assert data.missing_views == ("dial",)
