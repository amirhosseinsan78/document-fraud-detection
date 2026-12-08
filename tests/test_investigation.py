from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from euroid_forensics.domain import investigation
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


def instrument_export(monkeypatch, *, write_failure=None, after_close=None):
    open_draft = investigation.NamedTemporaryFile

    def open_instrumented(**kwargs):
        stream = open_draft(**kwargs)
        if write_failure is not None:
            write = stream.write

            def write_partial(report):
                write(report[:8])
                raise write_failure

            stream.write = write_partial
        if after_close is not None:
            close = stream.close

            def close_then_call():
                close()
                after_close()

            stream.close = close_then_call
        return stream

    monkeypatch.setattr(investigation, "NamedTemporaryFile", open_instrumented)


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


@pytest.mark.parametrize("phase", ["write", "close"])
def test_failed_export_cleans_up_and_keeps_original_error(tmp_path, monkeypatch, phase):
    path = tmp_path / "report.txt"
    error = OSError(f"Synthetic {phase} failure")

    def close_failure():
        if phase == "write":
            raise OSError("Secondary close failure")
        raise error

    with monkeypatch.context() as fault:
        write_failure = error if phase == "write" else None
        instrument_export(fault, write_failure=write_failure, after_close=close_failure)
        with pytest.raises(OSError) as caught:
            save_report(path, sample_report())
        assert caught.value is error

    assert list(tmp_path.iterdir()) == []
    save_report(path, sample_report())
    assert path.read_bytes() == sample_report().encode("utf-8")
    assert list(tmp_path.iterdir()) == [path]


def test_export_preserves_report_created_while_another_export_writes(tmp_path, monkeypatch):
    path = tmp_path / "report.txt"

    def publish_concurrent_report():
        with path.open("x", encoding="utf-8") as stream:
            stream.write("Another export")

    instrument_export(monkeypatch, after_close=publish_concurrent_report)
    with pytest.raises(FileExistsError):
        save_report(path, sample_report())
    assert path.read_text(encoding="utf-8") == "Another export"
    assert list(tmp_path.iterdir()) == [path]


def test_report_preview_and_explicit_export(qtbot, tmp_path, monkeypatch):
    report = sample_report()
    path = tmp_path / "report.txt"
    dialog = InvestigationReportDialog(report)
    qtbot.addWidget(dialog)
    dialog.show()
    export = next(
        button
        for button in dialog.findChildren(QPushButton)
        if button.text() == "Save new local text report"
    )
    assert dialog.preview.isReadOnly()
    assert dialog.preview.toPlainText() == report
    assert not path.exists()
    monkeypatch.setattr(
        "euroid_forensics.ui.investigation_report.QFileDialog.getSaveFileName",
        lambda *args: ("", ""),
    )
    qtbot.mouseClick(export, Qt.MouseButton.LeftButton)
    assert not path.exists()
    monkeypatch.setattr(
        "euroid_forensics.ui.investigation_report.QFileDialog.getSaveFileName",
        lambda *args: (str(path), ""),
    )
    with monkeypatch.context() as fault:
        instrument_export(fault, write_failure=OSError("Synthetic write failure"))
        qtbot.mouseClick(export, Qt.MouseButton.LeftButton)
    assert "Could not save" in dialog.message.text()
    assert list(tmp_path.iterdir()) == []

    qtbot.mouseClick(export, Qt.MouseButton.LeftButton)
    assert "saved" in dialog.message.text()
    assert path.read_text(encoding="utf-8") == report
    qtbot.mouseClick(export, Qt.MouseButton.LeftButton)
    assert "nothing overwritten" in dialog.message.text()
