from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from euroid_forensics.domain.evidence import aggregate_evidence
from euroid_forensics.domain.investigation import build_investigation_report, save_report
from euroid_forensics.ui.investigation_report import InvestigationReportDialog


def sample_report():
    case = SimpleNamespace(
        case_id="demo-case",
        revision=2,
        image_sha256="a" * 64,
        profile="IDN/KTP-el WNI",
        profile_revision="pilot",
        status="Rejected",
        decided_at="2026-12-08T00:00:00+00:00",
        reason="PRIVATE DECISION REASON",
        fields={"name": "PRIVATE FIELD"},
        image=b"PRIVATE IMAGE",
    )
    rows = aggregate_evidence(
        source_sha256=case.image_sha256,
        photo_verified=True,
        ocr={"fields": {"name": {"status": "Mismatch", "value": "PRIVATE OCR"}}},
        ocr_source="Admin OCR",
    )
    return build_investigation_report(
        case,
        rows,
        ocr_source="Admin OCR",
        model_level="Not assessed",
        generated_at=datetime(2026, 12, 8, tzinfo=timezone.utc),
    )


def test_report_is_read_only_summary_and_omits_private_values():
    report = sample_report()
    assert "Revision: 2" in report
    assert "Workflow status: Rejected" in report
    assert "Selected OCR source: Admin OCR" in report
    assert "OCR comparison | Differences to review" in report
    assert "Official verification | Not checked" in report
    assert "not an immutable audit log" in report
    assert "PRIVATE" not in report


def test_export_requires_new_text_path(tmp_path):
    report = sample_report()
    path = tmp_path / "report.txt"
    save_report(path, report)
    assert path.read_text(encoding="utf-8") == report
    with pytest.raises(FileExistsError):
        save_report(path, "replacement")
    assert path.read_text(encoding="utf-8") == report
    with pytest.raises(ValueError, match="txt"):
        save_report(tmp_path / "report.html", report)


def test_report_preview_and_explicit_export(qtbot, tmp_path, monkeypatch):
    report = sample_report()
    path = tmp_path / "report.txt"
    dialog = InvestigationReportDialog(report)
    qtbot.addWidget(dialog)
    assert dialog.preview.isReadOnly()
    assert dialog.preview.toPlainText() == report
    assert not path.exists()
    monkeypatch.setattr(
        "euroid_forensics.ui.investigation_report.QFileDialog.getSaveFileName",
        lambda *args: ("", ""),
    )
    dialog._export()
    assert not path.exists()
    monkeypatch.setattr(
        "euroid_forensics.ui.investigation_report.QFileDialog.getSaveFileName",
        lambda *args: (str(path), ""),
    )
    dialog._export()
    assert "saved" in dialog.message.text()
    assert path.read_text(encoding="utf-8") == report
    dialog._export()
    assert "nothing overwritten" in dialog.message.text()
