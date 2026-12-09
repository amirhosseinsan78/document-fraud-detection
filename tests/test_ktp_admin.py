import hashlib
import io
import sqlite3
from contextlib import closing
from threading import Event

import pytest
from PIL import Image
from PIL.ExifTags import IFD, Base
from PySide6.QtCore import Qt, QTimer

from euroid_forensics.domain.ktp_intake import validate_fields
from euroid_forensics.fraud_detection.signed_provenance import SignatureValidation
from euroid_forensics.image_processing.loading import MAX_BYTES
from euroid_forensics.ocr.ktp import compare_fields
from euroid_forensics.storage.case_repository import (
    APPROVED,
    PHOTO_REQUESTED,
    REJECTED,
    CaseRepository,
)
from euroid_forensics.ui.ktp_admin import CaseReviewDialog
from euroid_forensics.ui.ktp_intake import KtpIntakeDialog


def tab_mark(dialog, tab):
    index = dialog.tabs.indexOf(tab)
    assert not dialog.tabs.tabIcon(index).isNull()
    return dialog.tabs.tabToolTip(index).split(" · ", 1)[0]


def row_mark(table, check, status_column=1):
    row = next(row for row in range(table.rowCount()) if table.item(row, 0).text() == check)
    item = table.item(row, status_column)
    assert not item.icon().isNull()
    return item.data(Qt.ItemDataRole.AccessibleDescriptionRole)


@pytest.fixture
def saved_case(tmp_path):
    repo = CaseRepository(tmp_path / "cases.sqlite3")
    photo = io.BytesIO()
    Image.new("RGB", (180, 100), "blue").save(photo, format="JPEG")
    image = photo.getvalue()
    values = {
        "nik": "0000000000000000",
        "name": "TEST",
        "birth_place": "Test City",
        "birth_date": "01-01-2000",
        "gender": "Perempuan",
        "address": "Synthetic Lane",
        "province": "Test Province",
        "city": "Test City",
        "district": "Test District",
        "village": "Test Village",
        "rt": "001",
        "rw": "002",
    }
    repo.submit("legacy-case", values, {}, image, hashlib.sha256(image).hexdigest())
    return repo, image, values


@pytest.mark.parametrize("decision", [APPROVED, REJECTED, PHOTO_REQUESTED])
def test_review_legacy_case_shows_photo_and_form_and_persists_decision(
    qtbot, saved_case, decision, monkeypatch
):
    repo, image, values = saved_case
    with closing(sqlite3.connect(repo.path)) as conn, conn:
        conn.execute("DROP TABLE ktp_decisions")
        conn.execute("PRAGMA user_version = 1")

    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    assert dialog.card.asset.width == 180
    assert [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())] == [
        "Document Preview",
        "OCR Comparison",
        "Document Consistency",
        "File checks",
        "Image Forensics",
        "AI model results",
        "Visual validation",
        "Evidence Overview",
    ]
    assert all(not dialog.tabs.tabIcon(i).isNull() for i in range(dialog.tabs.count()))
    assert tab_mark(dialog, dialog.preview_tab) == "Local check passed"
    assert tab_mark(dialog, dialog.ocr_tab) == "Informational or not checked"
    assert tab_mark(dialog, dialog.file_tab) == "Informational or not checked"
    assert dialog.form.columnCount() == 6
    assert dialog.form.horizontalHeaderItem(4).text() == "OCR Confidence"
    assert dialog.form.horizontalHeaderItem(5).text() == "Field score"
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    assert dialog.forensics_button.isVisible()
    assert not dialog.model_button.isVisible()
    qtbot.mouseClick(dialog.forensics_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 0)
    assert "consider requesting a new photo" in dialog.file_note.text()
    assert "whole photo" in dialog.file_note.text()
    assert dialog.file_summary.text() == "Photo quality review · C2PA: Unsigned"
    for name in ("Sharpness", "Lighting", "Contrast"):
        [match] = dialog.forensics_table.findItems(name, Qt.MatchFlag.MatchExactly)
        assert dialog.forensics_table.item(match.row(), 1).text() == "Consider retake"
    assert dialog.forensics_table.item(0, 1).text() == "Consistent"
    assert not dialog.forensics_table.findItems(
        "Learned tamper localization", Qt.MatchFlag.MatchExactly
    )
    [signature] = dialog.forensics_table.findItems(
        "Signed provenance (C2PA)", Qt.MatchFlag.MatchExactly
    )
    assert dialog.forensics_table.item(signature.row(), 1).text() == "Unsigned"
    assert row_mark(dialog.forensics_table, "Signed provenance (C2PA)") == (
        "Informational or not checked"
    )
    assert repo.load_review("legacy-case").image == image
    assert not dialog.ocr_button.isVisible()
    assert not dialog.result_source.isVisible()
    monkeypatch.setattr("euroid_forensics.fraud_detection.model_runner._config", lambda _: None)
    dialog.tabs.setCurrentWidget(dialog.model_tab)
    assert dialog.model_button.isVisible()
    assert not dialog.forensics_button.isVisible()
    qtbot.mouseClick(dialog.model_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.model_table.rowCount() == 2)
    assert dialog.model_table.item(0, 1).text() == "Not configured"
    assert tab_mark(dialog, dialog.model_tab) == "Informational or not checked"
    assert "0 of 2 models returned valid scores" in dialog.model_note.text()
    assert not dialog.calibration_button.isEnabled()
    assert dialog.forensics_table.item(0, 1).text() == "Consistent"
    saved = repo.load_review("legacy-case").forensics
    assert saved["file"]["checks"][0][1] == "Consistent"
    saved_checks = {name: (status, evidence) for name, status, evidence in saved["file"]["checks"]}
    assert saved_checks["Sharpness"][0] == "Consider retake"
    assert "focus on the NIK" in saved_checks["Sharpness"][1]
    assert saved_checks["Lighting"][0] == "Consider retake"
    assert saved_checks["Contrast"][0] == "Consider retake"
    assert len(saved["models"]["results"]) == 2
    reopened = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: reopened.worker is None)
    assert reopened.model_table.rowCount() == 2
    assert "Saved summary" in reopened.model_note.text()
    assert "Saved report" in reopened.file_note.text()
    assert "consider requesting a new photo" in reopened.file_note.text()
    assert reopened.file_summary.text() == dialog.file_summary.text()
    assert reopened.actions.findData(APPROVED) >= 0
    assert reopened.tabs.currentIndex() == 0
    assert reopened.forensics_view.model.count() == 2
    assert not reopened.forensics_view.mode.isEnabled()
    reopened.close()
    dialog.tabs.setCurrentWidget(dialog.ocr_tab)
    assert dialog.form.isVisible()
    assert dialog.ocr_button.isVisible()
    assert not dialog.model_button.isVisible()
    assert dialog.form.item(0, 1).text() == values["nik"]
    assert dialog.form.item(1, 1).text() == values["name"]
    dialog.actions.setCurrentIndex(dialog.actions.findData(decision))
    if decision != APPROVED:
        qtbot.mouseClick(dialog.save, Qt.MouseButton.LeftButton)
        assert "reason" in dialog.message.text()
        assert len(repo.list_pending()) == 1

    dialog.reason.setText("Synthetic review reason")
    qtbot.mouseClick(dialog.save, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and decision in dialog.case_header.text())
    assert not dialog.save.isEnabled()
    result = CaseRepository(repo.path).load_review("legacy-case")
    assert result.image == image
    assert result.status == decision
    assert result.reason == "Synthetic review reason"
    assert result.decided_at
    assert not repo.list_pending()
    with pytest.raises(ValueError, match="no longer pending"):
        repo.record_decision("legacy-case", APPROVED, "")

    queue = KtpIntakeDialog(repo)
    qtbot.addWidget(queue)
    queue.show()
    queue.tabs.setCurrentIndex(1)
    assert queue.queue.item(0, 0).text() == "legacy-case"
    assert queue.queue.item(0, 3).text() == decision

    details_from_queue = []
    timer = QTimer(queue)

    def inspect_open_case():
        reopened = queue.findChild(CaseReviewDialog)
        if reopened is not None and reopened.worker is None:
            details_from_queue.append(
                (reopened.case_id, reopened.details.text(), reopened.save.isEnabled())
            )
            reopened.reject()

    timer.timeout.connect(inspect_open_case)
    timer.start(20)
    row = queue.queue.visualItemRect(queue.queue.item(0, 0))
    qtbot.mouseClick(queue.queue.viewport(), Qt.MouseButton.LeftButton, pos=row.center())
    timer.stop()
    assert len(details_from_queue) == 1
    case_id, details, can_save = details_from_queue[0]
    assert case_id == "legacy-case"
    assert "Synthetic review reason" in details
    assert not can_save


@pytest.mark.parametrize(
    "failure, check, reason, priority",
    [
        ("hash", "Stored file integrity", "SHA-256 differs", "Integrity blocked"),
        ("truncated", "File structure", "corrupt or incomplete", "Replacement needed"),
        ("empty", "Stored photo", "missing or empty", "Replacement needed"),
        ("oversize", "File size", "exceeds the 25 MiB file limit", "Replacement needed"),
    ],
)
def test_admin_can_inspect_saved_photo_even_when_preview_is_unavailable(
    qtbot, saved_case, failure, check, reason, priority
):
    repo, image, _ = saved_case
    with closing(sqlite3.connect(repo.path)) as conn, conn:
        if failure == "oversize":
            conn.execute("UPDATE ktp_cases SET image = zeroblob(?)", (MAX_BYTES + 1,))
        else:
            data = b"" if failure == "empty" else image[:-16]
            if failure == "hash":
                data = image + b"changed"
                conn.execute("UPDATE ktp_cases SET image = ?", (data,))
            else:
                conn.execute(
                    "UPDATE ktp_cases SET image = ?, image_sha256 = ?",
                    (data, hashlib.sha256(data).hexdigest()),
                )

    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 0)
    assert dialog.card.asset is None
    assert tab_mark(dialog, dialog.preview_tab) == "Risk or discrepancy"
    assert reason in dialog.details.text()
    assert dialog.actions.findData(APPROVED) == -1
    assert dialog.actions.findData(PHOTO_REQUESTED) >= 0
    assert not dialog.ocr_button.isEnabled()
    assert not dialog.model_button.isEnabled()
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    assert dialog.forensics_button.isEnabled()
    matches = dialog.forensics_table.findItems(check, Qt.MatchFlag.MatchExactly)
    assert len(matches) == 1
    assert dialog.forensics_table.item(matches[0].row(), 1).text() == "Review"
    assert reason in dialog.forensics_table.item(matches[0].row(), 2).text()
    assert dialog.forensics_table.item(matches[0].row(), 3).text() == priority
    coverage = "Not verified" if failure == "truncated" else "Not run"
    assert dialog.file_summary.text() == f"{priority} · C2PA: {coverage}"

    qtbot.mouseClick(dialog.forensics_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None)
    case = repo.load_review("legacy-case")
    assert any(
        name == check and status == "Review" and reason in evidence
        for name, status, evidence in case.forensics["file"]["checks"]
    )


def test_admin_can_refresh_a_report_saved_before_c2pa_checks(qtbot, saved_case):
    repo, _, _ = saved_case
    case = repo.load_review("legacy-case")
    repo.save_forensics(
        case,
        "file",
        {
            "version": 4,
            "checks": [
                ("File structure", "Readable", "Old container-only evidence."),
                ("Learned tamper localization", "Not run", "No model configured."),
            ],
        },
    )
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() == 1)
    assert "Rerun to refresh this older file report" in dialog.file_note.text()
    assert dialog.file_summary.text() == "No file alerts · C2PA: Not run"
    assert "The C2PA check did not run for this report" in dialog.file_note.text()
    assert "matches the upload" not in dialog.file_note.text()
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    qtbot.mouseClick(dialog.forensics_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 1)
    assert "Rerun" not in dialog.file_note.text()
    assert any(
        name == "Capture time" and status == "Not available"
        for name, status, _ in repo.load_review("legacy-case").forensics["file"]["checks"]
    )
    assert any(
        name == "Signed provenance (C2PA)" and status == "Unsigned"
        for name, status, _ in repo.load_review("legacy-case").forensics["file"]["checks"]
    )


def test_admin_displays_and_restores_stored_metadata_details(qtbot, saved_case):
    repo, _, values = saved_case
    photo = io.BytesIO()
    exif = Image.Exif()
    exif[Base.Orientation] = 6
    exif[Base.Software] = "Synthetic Camera"
    exif[IFD.Exif] = {Base.DateTimeOriginal: "2025:02:03 14:23:45"}
    Image.new("RGB", (180, 100), "blue").save(photo, format="JPEG", exif=exif)
    image = photo.getvalue()
    repo.submit("metadata-case", values, {}, image, hashlib.sha256(image).hexdigest())
    dialog = CaseReviewDialog(repo, "metadata-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    qtbot.mouseClick(dialog.forensics_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 0)

    reopened = CaseReviewDialog(repo, "metadata-case")
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: reopened.worker is None and "Saved report" in reopened.file_note.text())
    for panel in (dialog, reopened):
        for name, evidence in (
            ("Image orientation", "Rotate 90° clockwise"),
            ("Capture time", "2025-02-03 14:23:45"),
            ("Software metadata", "Synthetic Camera"),
        ):
            [match] = panel.forensics_table.findItems(name, Qt.MatchFlag.MatchExactly)
            assert panel.forensics_table.item(match.row(), 1).text() == "Observed"
            assert evidence in panel.forensics_table.item(match.row(), 2).text()


def test_admin_shows_highest_alert_and_each_reason_after_reopening(qtbot, saved_case, monkeypatch):
    repo, _, _ = saved_case
    monkeypatch.setattr(
        "euroid_forensics.fraud_detection.provenance.validate_signed_provenance",
        lambda *_: SignatureValidation("Invalid signature", "Signed content differs.", True),
    )
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    qtbot.mouseClick(dialog.forensics_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 0)
    reopened = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: reopened.worker is None and "Saved report" in reopened.file_note.text())

    for panel in (dialog, reopened):
        assert panel.file_summary.text() == "High provenance alert · C2PA: Invalid signature"
        assert tab_mark(panel, panel.file_tab) == "Risk or discrepancy"
        assert tab_mark(panel, panel.evidence_tab) == "Risk or discrepancy"
        assert "ask for the original photo" in panel.file_note.text()
        for name, priority, reason in (
            ("Signed provenance (C2PA)", "High provenance alert", "Signed content differs."),
            ("Sharpness", "Photo quality review", "focus on the NIK"),
            ("Contrast", "Photo quality review", "may blend into the card"),
        ):
            [match] = panel.forensics_table.findItems(name, Qt.MatchFlag.MatchExactly)
            assert row_mark(panel.forensics_table, name) == "Risk or discrepancy"
            assert priority == panel.forensics_table.item(match.row(), 3).text()
            assert reason in panel.forensics_table.item(match.row(), 2).text()
        assert panel.actions.findData(APPROVED) >= 0


def test_admin_explains_a_clear_unsigned_photo_using_current_and_saved_results(
    qtbot, saved_case, assets
):
    repo, _, values = saved_case
    photo = io.BytesIO()
    Image.fromarray(assets["front"].bgr[:, :, ::-1]).save(photo, format="PNG")
    image = photo.getvalue()
    repo.submit("clear-photo", values, {}, image, hashlib.sha256(image).hexdigest())
    dialog = CaseReviewDialog(repo, "clear-photo")
    qtbot.addWidget(dialog)
    dialog.resize(900, 650)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    qtbot.mouseClick(dialog.forensics_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 0)
    explanation = dialog.file_note
    qtbot.waitUntil(lambda: explanation.height() >= explanation.heightForWidth(explanation.width()))

    reopened = CaseReviewDialog(repo, "clear-photo")
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: reopened.worker is None and "Saved report" in reopened.file_note.text())
    for panel in (dialog, reopened):
        assert panel.file_summary.text() == "No file alerts · C2PA: Unsigned"
        assert tab_mark(panel, panel.file_tab) == "Local check passed"
        assert row_mark(panel.forensics_table, "Sharpness") == "Local check passed"
        assert row_mark(panel.forensics_table, "EXIF metadata") == "Informational or not checked"
        note = panel.file_note.text()
        assert "The saved photo matches the upload and opens correctly." in note
        assert "Sharpness, lighting, and contrast are within the pilot ranges." in note
        assert "no embedded C2PA signature. This is informational" in note
        assert "Missing metadata is informational." in note
        assert "Document Preview and OCR Comparison" in note
        annotations = {
            panel.forensics_table.item(row, 0).text(): panel.forensics_table.item(row, 3).text()
            for row in range(panel.forensics_table.rowCount())
        }
        assert all(annotations.values())
        assert annotations["Stored file integrity"] == "No alert"
        assert annotations["File structure"] == "No alert"
        assert annotations["Sharpness"] == "No alert"
        assert annotations["EXIF metadata"] == "Informational"
        assert annotations["Signed provenance (C2PA)"] == "Informational"


def test_document_consistency_follows_the_selected_ocr_source(qtbot, saved_case):
    repo, image, values = saved_case
    values.update(
        nik="0000001804200000",
        birth_date="18-04-2020",
        gender="Laki-laki",
        issue_date="19-04-2020",
        province="DKI Jakarta",
        city="Kota Jakarta Pusat",
        district="Gambir",
        village="Kel. Gambir",
    )
    fields = validate_fields(values, {})
    readings = {key: [(value, 99)] for key, value in values.items()}
    comparison = compare_fields(fields, readings)
    repo.submit(
        "synthetic-consistency",
        values,
        {},
        image,
        hashlib.sha256(image).hexdigest(),
        ocr=comparison,
    )
    readings.pop("province")
    readings["name"] = [("SYNTHETIC MISMATCH", 99)]
    case = repo.load_review("synthetic-consistency")
    repo.save_admin_ocr(case, compare_fields(fields, readings))

    dialog = CaseReviewDialog(repo, "synthetic-consistency")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    dialog.tabs.setCurrentWidget(dialog.consistency_tab)
    table = dialog.consistency_table
    [address] = table.findItems("Administrative address", Qt.MatchFlag.MatchExactly)
    address_row = address.row()
    assert table.item(address_row, 1).text() == "Needs manual review"
    assert "Provinsi" in table.item(address_row, 2).text()
    assert dialog.consistency_note.text().startswith("Admin OCR")
    assert tab_mark(dialog, dialog.consistency_tab) == "Needs review"
    assert tab_mark(dialog, dialog.ocr_tab) == "Risk or discrepancy"
    assert row_mark(dialog.form, "Nama lengkap", 3) == "Risk or discrepancy"
    assert row_mark(dialog.evidence_table, "OCR comparison", 2) == "Risk or discrepancy"

    dialog.result_source.setCurrentIndex(dialog.result_source.findData("submission"))
    assert table.item(address_row, 1).text() == "Consistent"
    assert "Jakarta Pusat › Gambir › Gambir" in table.item(address_row, 2).text()
    assert dialog.consistency_note.text().startswith("Submission OCR")
    assert row_mark(table, "Administrative address") == "Local check passed"
    assert row_mark(table, "NIK registry status") == "Informational or not checked"
    assert tab_mark(dialog, dialog.ocr_tab) == "Local check passed"
    assert row_mark(dialog.form, "Gol. Darah", 3) == "Informational or not checked"
    assert tab_mark(dialog, dialog.consistency_tab) == "Local check passed"
    assert repo.load_review(case.case_id).status == case.status


@pytest.mark.parametrize(
    "state, province_score, village, expected, detail",
    [
        (
            "Unreadable",
            99,
            "Hariang",
            "Consistent",
            "Banten › Kabupaten Lebak › Sobang › Hariang",
        ),
        ("Unreadable", 99, "Bejod", "Provisional mismatch", "different parent"),
        ("Unreadable", 50, "Hariang", "Needs manual review", "Provinsi"),
        ("Unreadable", None, "Hariang", "Needs manual review", "Provinsi"),
        ("Not printed", 99, "Hariang", "Needs manual review", "Provinsi"),
    ],
)
def test_address_passes_a_unique_reference_match_with_reliable_ocr_only_province(
    qtbot, saved_case, state, province_score, village, expected, detail
):
    repo, image, values = saved_case
    values.update(province="Banten", city="Lebak", district="Sobang", village=village)
    address_states = {"province": state}
    fields = validate_fields(values, address_states)
    readings = {key: [(value, 99)] for key, value in values.items()}
    readings["province"] = [("BANTEN", province_score)] if province_score is not None else []
    comparison = compare_fields(fields, readings)
    repo.submit(
        "address-review",
        values,
        address_states,
        image,
        hashlib.sha256(image).hexdigest(),
        ocr=comparison,
    )

    dialog = CaseReviewDialog(repo, "address-review")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    dialog.tabs.setCurrentWidget(dialog.consistency_tab)
    table = dialog.consistency_table
    [address] = table.findItems("Administrative address", Qt.MatchFlag.MatchExactly)
    assert table.item(address.row(), 1).text() == expected
    mark = "Local check passed" if expected == "Consistent" else "Needs review"
    assert row_mark(table, "Administrative address") == mark
    evidence = table.item(address.row(), 2).text()
    assert detail in evidence
    assert ("OCR only: Provinsi = BANTEN" in evidence) == (
        expected in {"Consistent", "Provisional mismatch"}
    )
    assert ("Confirm the OCR readings" in evidence) == (expected == "Provisional mismatch")
    case = repo.load_review("address-review")
    assert case.fields["province"] == {"state": state, "value": None}
    assert case.status == "Pending review"


def test_accepted_ocr_marks_survive_rerun_and_reopen(qtbot, saved_case, monkeypatch):
    repo, image, values = saved_case
    readings = {key: [(value, 99)] for key, value in values.items()}
    readings.update(issue_place=[("LEBAK", 98)], issue_date=[("01-01-2020", 98)])

    def run_ocr(photo, fields, **kwargs):
        assert photo == image
        return compare_fields(fields, readings)

    monkeypatch.setattr("euroid_forensics.ui.ktp_admin.assess_saved_card", run_ocr)
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.worker is None)
    dialog.ocr_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)

    reopened = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: reopened.worker is None)
    for panel in (dialog, reopened):
        assert tab_mark(panel, panel.ocr_tab) == "Local check passed"
        for field in ("Tempat terbit", "Tanggal terbit"):
            assert row_mark(panel.form, field, 3) == "Local check passed"
            row = next(
                i for i in range(panel.form.rowCount()) if panel.form.item(i, 0).text() == field
            )
            assert panel.form.item(row, 1).text() == "not supplied"
            assert panel.form.item(row, 3).text() == "Accepted OCR reading"
        assert row_mark(panel.form, "Gol. Darah", 3) == "Informational or not checked"
    assert repo.load_review("legacy-case").status == "Pending review"


def test_evidence_overview_refreshes_and_reopens(qtbot, saved_case):
    repo, _, _ = saved_case

    def open_dialog():
        dialog = CaseReviewDialog(repo, "legacy-case")
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
        return dialog

    def row(dialog, section):
        return next(
            i
            for i in range(dialog.evidence_table.rowCount())
            if dialog.evidence_table.item(i, 0).text() == section
        )

    dialog = open_dialog()
    dialog.tabs.setCurrentWidget(dialog.evidence_tab)
    assert "Revision 1" in dialog.evidence_note.text()
    index = row(dialog, "File and provenance")
    assert dialog.evidence_table.item(index, 2).text() == "Not available"
    dialog._open_evidence_source(index)
    assert dialog.tabs.currentWidget() == dialog.file_tab
    dialog.forensics_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.evidence_table.item(index, 2).text() == "Photo quality review"
    dialog.close()
    reopened = open_dialog()
    assert reopened.evidence_table.item(index, 2).text() == "Photo quality review"
    assert (
        reopened.evidence_table.item(row(reopened, "Official verification"), 2).text()
        == "Not checked"
    )


@pytest.mark.parametrize(
    "level, expected",
    [("Inconclusive", "Completed; limited conclusion"), ("High", "Risk or discrepancy")],
)
def test_ai_mark_follows_calibrated_result_rather_than_raw_score(
    qtbot, saved_case, monkeypatch, level, expected
):
    repo, _, _ = saved_case

    def model_results(_image, source, **_kwargs):
        return [
            {
                "model": name,
                "status": "Experimental result",
                "detail": "Synthetic model result",
                "score": 0.99,
                "source_sha256": source,
                "checkpoint_sha256": digest * 64,
            }
            for name, digest in (("DiffNet", "a"), ("TruFor", "b"))
        ]

    monkeypatch.setattr("euroid_forensics.ui.ktp_admin.run_models", model_results)
    monkeypatch.setattr(
        "euroid_forensics.ui.ktp_admin.assess_local_risk",
        lambda _results, source: {
            "level": level,
            "schema": 1,
            "coverage": 2,
            "source_sha256": source,
            "score": 0.85 if level == "High" else None,
            "profile_id": "c" * 64 if level == "High" else None,
        },
    )
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.worker is None)
    dialog.model_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)

    reopened = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: reopened.worker is None)
    for panel in (dialog, reopened):
        assert tab_mark(panel, panel.model_tab) == expected
        assert tab_mark(panel, panel.evidence_tab) == expected
        assert row_mark(panel.model_table, "DiffNet") == "Completed; limited conclusion"
        assert row_mark(panel.model_table, "TruFor") == "Completed; limited conclusion"
    assert repo.load_review("legacy-case").status == "Pending review"


def test_preview_active_calibration_on_saved_scores(qtbot, saved_case, monkeypatch):
    repo, _, _ = saved_case
    case = repo.load_review("legacy-case")
    results = [
        {
            "model": name,
            "status": "Experimental result",
            "detail": "Synthetic result",
            "score": 0.42,
            "source_sha256": case.image_sha256,
            "checkpoint_sha256": "a" * 64,
        }
        for name in ("DiffNet", "TruFor")
    ]
    repo.save_forensics(case, "models", {"results": results})
    saved = repo.load_review("legacy-case").forensics

    def assess(saved_scores, source):
        assert saved_scores == results and source == case.image_sha256
        return {"level": "Low", "reason": "Synthetic calibration", "score": 0.1}

    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert tab_mark(dialog, dialog.model_tab) == "Completed; limited conclusion"
    assert dialog.calibration_button.isEnabled()
    monkeypatch.setattr("euroid_forensics.ui.ktp_admin.assess_local_risk", assess)
    dialog.calibration_button.click()

    assert tab_mark(dialog, dialog.model_tab) == "Local check passed"
    assert "current profile on saved scores" in dialog.forensics_view.risk_heading.text()
    assert "Risk: Low" in dialog.forensics_view.risk_note.text()
    assert repo.load_review("legacy-case").forensics == saved


def test_visual_geometry_saved_and_reopened(qtbot, saved_case):
    from PIL import ImageDraw

    repo, _, values = saved_case
    image = Image.new("RGB", (640, 480), "white")
    ImageDraw.Draw(image).rectangle((100, 100, 540, 380), fill="black")
    stream = io.BytesIO()
    image.save(stream, format="JPEG")
    data = stream.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    repo.submit("visual-test", values, {}, data, digest)

    def opened():
        dialog = CaseReviewDialog(repo, "visual-test")
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
        return dialog

    dialog = opened()
    dialog.tabs.setCurrentWidget(dialog.visual_tab)
    assert not dialog.visual_preview.isEnabled()
    assert dialog.visual_image.asset.sha256 == digest
    assert dialog.visual_image.isVisible()
    assert dialog.visual_image._boundary is None
    dialog.visual_button.click()
    assert "Running geometry checks" in dialog.visual_activity.text()
    assert dialog.visual_busy.isVisible()
    assert not dialog.visual_button.isEnabled()
    assert dialog.visual_button.text() == "Checking geometry…"
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "Candidate only" in dialog.visual_note.text()
    assert tab_mark(dialog, dialog.visual_tab) == "Needs review"
    assert dialog.visual_preview.isEnabled()
    assert "completed and saved" in dialog.visual_activity.text()
    assert not dialog.visual_busy.isVisible()
    assert dialog.visual_button.text() == "Run visual geometry checks"
    assert dialog.tabs.currentWidget() is dialog.visual_tab
    assert dialog.visual_image._boundary is not None
    assert dialog.card._boundary is None
    dialog.visual_overlay.setChecked(False)
    assert dialog.visual_image._boundary is None
    dialog.visual_overlay.setChecked(True)
    assert dialog.visual_image._boundary is not None
    dialog.visual_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "completed and saved" in dialog.visual_activity.text()
    assert dialog.visual_image._boundary is not None
    dialog.visual_preview.click()
    assert dialog.tabs.currentIndex() == 0
    assert dialog.card._boundary is not None
    case = repo.load_review("visual-test")
    assert case.image == data
    assert case.forensics["visual"]["source_sha256"] == digest
    assert case.status == "Pending review"
    dialog.close()
    reopened = opened()
    assert "Candidate only" in reopened.visual_note.text()
    assert tab_mark(reopened, reopened.visual_tab) == "Needs review"
    assert reopened.visual_preview.isEnabled()
    assert "Saved result loaded" in reopened.visual_activity.text()
    assert reopened.visual_image._boundary is not None
    [row] = reopened.evidence_table.findItems("Visual validation", Qt.MatchFlag.MatchExactly)[:1]
    assert reopened.evidence_table.item(row.row(), 2).text() == "Candidate only"
    reopened._open_evidence_source(row.row())
    assert reopened.tabs.currentWidget() == reopened.visual_tab


def test_unsupported_profile_revision_does_not_run_ktp_review(qtbot, saved_case):
    import json

    from euroid_forensics.document_validation.profiles import KTP_PROFILE

    repo, image, values = saved_case
    case = repo.load_review("legacy-case")
    assert case.profile_revision == KTP_PROFILE.revision
    with closing(sqlite3.connect(repo.path)) as conn, conn:
        raw = conn.execute(
            "SELECT form_json FROM ktp_cases WHERE id = ?", ("legacy-case",)
        ).fetchone()[0]
        form = json.loads(raw)
        form["profile_revision"] = "unsupported test revision"
        conn.execute(
            "UPDATE ktp_cases SET form_json = ? WHERE id = ?", (json.dumps(form), "legacy-case")
        )
    case = repo.load_review("legacy-case")
    assert case.profile_revision == "unsupported test revision"
    with pytest.raises(ValueError, match="Unsupported"):
        repo.submit("legacy-case", values, {}, image, case.image_sha256)
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "Unsupported document rule profile" in dialog.message.text()
    assert not dialog.ocr_button.isEnabled()
    assert not dialog.model_button.isEnabled()
    assert not dialog.save.isEnabled()
    assert repo.load_review("legacy-case").status == case.status


def test_ocr_source_mismatch_blocks_saved_comparison(qtbot, saved_case):
    import json

    repo, image, values = saved_case
    case = repo.load_review("legacy-case")
    comparison = {
        "source_image_sha256": "0" * 64,
        "fields": {"name": {"status": "Match", "value": "TEST"}},
    }
    with pytest.raises(ValueError, match="OCR source"):
        repo.save_admin_ocr(case, comparison)
    with pytest.raises(ValueError, match="OCR source"):
        repo.submit("wrong-source", values, {}, image, case.image_sha256, ocr=comparison)
    with closing(sqlite3.connect(repo.path)) as conn, conn:
        conn.execute(
            "UPDATE ktp_cases SET ocr_json = ? WHERE id = ?",
            (json.dumps(comparison), case.case_id),
        )
    dialog = CaseReviewDialog(repo, case.case_id)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    assert "Source mismatch" in dialog.ocr_details.text()
    assert "Compared inputs: 0" in dialog.consistency_note.text()
    assert "fields" not in dialog.comparison
    assert repo.load_review(case.case_id).status == case.status


def test_dashboard_filters_recent_queue_and_handles_failed_refresh(qtbot, saved_case, monkeypatch):
    repo, image, values = saved_case
    repo.submit("second-case", values, {}, image, hashlib.sha256(image).hexdigest())
    repo.record_decision("second-case", APPROVED, "")
    dialog = KtpIntakeDialog(repo)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.tabs.setCurrentIndex(1)
    assert dialog.queue.rowCount() == 2
    assert "Pending: 1" in dialog.queue_summary.text()
    assert "Approved: 1" in dialog.queue_summary.text()
    dialog.queue_status.setCurrentIndex(dialog.queue_status.findData(APPROVED))
    assert dialog.queue.rowCount() == 1
    assert dialog.queue.item(0, 0).text() == "second-case"
    dialog.queue_search.setText("LEGACY")
    assert dialog.queue.rowCount() == 0
    dialog.queue_status.setCurrentIndex(0)
    assert dialog.queue.item(0, 0).text() == "legacy-case"
    assert "Showing 1 of 2" in dialog.queue_note.text()
    assert "Approved: 1" in dialog.queue_summary.text()

    def fail(*args):
        raise sqlite3.OperationalError("test failure")

    monkeypatch.setattr(repo, "list_cases", fail)
    dialog._refresh()
    dialog.queue_search.clear()
    assert dialog.queue.rowCount() == 0
    assert dialog.queue_summary.text() == "Queue counts unavailable."


def test_dashboard_review_summary_and_navigation(qtbot, saved_case):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    dialog.tabs.setCurrentWidget(dialog.evidence_tab)
    assert "Local sections: 7" in dialog.review_summary.text()
    assert "not an authenticity rating" in dialog.review_summary.text()
    assert dialog.review_next.isEnabled()
    dialog.review_next.click()
    assert dialog.tabs.currentWidget() is not dialog.evidence_tab
    assert dialog.tabs.currentWidget() is not dialog.preview_tab
    dialog.forensics_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert (
        "Discrepancies: 1" in dialog.review_summary.text()
        or "Review: 1" in dialog.review_summary.text()
    )
    assert repo.load_review("legacy-case").status == "Pending review"


def test_investigation_report_updates_after_manual_decision(qtbot, saved_case, monkeypatch):
    from euroid_forensics.ui.investigation_report import InvestigationReportDialog

    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    assert dialog.report_button.isEnabled()
    assert "Workflow status: Pending review" in dialog._investigation_text()
    assert "AI review assessment: Not assessed" in dialog._investigation_text()
    assert "Official verification | Not checked" in dialog._investigation_text()
    dialog.forensics_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "File and provenance | Photo quality review" in dialog._investigation_text()
    dialog.actions.setCurrentIndex(dialog.actions.findData(REJECTED))
    dialog.reason.setText("PRIVATE DECISION REASON")
    dialog.save.click()
    qtbot.waitUntil(lambda: dialog.worker is None and REJECTED in dialog.case_header.text())
    case = repo.load_review("legacy-case")
    report = dialog._investigation_text()
    assert "Workflow status: Rejected" in report
    assert f"Decision recorded (UTC): {case.decided_at}" in report
    assert "PRIVATE DECISION REASON" not in report
    shown = []
    monkeypatch.setattr(InvestigationReportDialog, "exec", lambda self: shown.append(self.report))
    dialog.report_button.click()
    assert len(shown) == 1
    assert "Workflow status: Rejected" in shown[0]
    assert repo.load_review("legacy-case").status == REJECTED


def test_visual_failed_rerun_retains_previous_outline(qtbot, saved_case, monkeypatch):
    from euroid_forensics.document_validation.visual import VISUAL_VERSION

    repo, _, _ = saved_case
    case = repo.load_review("legacy-case")
    report = {
        "version": VISUAL_VERSION,
        "source_sha256": case.image_sha256,
        "width": 180,
        "height": 100,
        "timestamp": "2026-12-08T00:00:00+00:00",
        "boundary": [[20, 20], [150, 20], [150, 90], [20, 90]],
    }
    repo.save_forensics(case, "visual", report)
    dialog = CaseReviewDialog(repo, case.case_id)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None)
    dialog.tabs.setCurrentWidget(dialog.visual_tab)
    assert dialog.visual_image._boundary is not None

    def fail(asset):
        raise ValueError("Synthetic failure")

    monkeypatch.setattr("euroid_forensics.ui.ktp_admin.inspect_geometry", fail)
    dialog.visual_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "Geometry check failed" in dialog.visual_activity.text()
    assert "Previous saved result retained" in dialog.visual_activity.text()
    assert not dialog.visual_busy.isVisible()
    assert dialog.visual_image._boundary is not None
    assert dialog.visual_button.isEnabled()
    assert repo.load_review(case.case_id).forensics["visual"] == report


def test_visual_workspace_empty_result_and_resize(qtbot, saved_case):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None)
    dialog.tabs.setCurrentWidget(dialog.visual_tab)

    dialog.visual_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "No candidate" in dialog.visual_note.text()
    assert "all four corners" in dialog.visual_note.text()
    assert "No candidate" in dialog.message.text()
    assert "completed and saved" in dialog.visual_activity.text()
    assert dialog.visual_image.asset is not None
    assert dialog.visual_image._boundary is None
    assert not dialog.visual_overlay.isEnabled()
    assert not dialog.visual_preview.isEnabled()
    for width, height in ((1535, 840), (980, 680), (500, 380)):
        dialog.resize(width, height)
        qtbot.wait(30)
        assert dialog.visual_image.isVisible()
        assert dialog.visual_image.height() >= 150
        assert dialog.visual_tab.horizontalScrollBar().maximum() == 0
        dialog.visual_tab.ensureWidgetVisible(dialog.visual_button)
        assert dialog.visual_button.isEnabled()
        if width == 1535:
            assert dialog.visual_image.height() >= 400


def test_visual_button_explains_when_another_check_is_running(qtbot, saved_case, monkeypatch):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None)
    resume = Event()
    inspect_file = dialog._inspect_file

    def delayed_check(*args):
        if not resume.wait(5):
            raise ValueError("Test file check did not resume.")
        return inspect_file(*args)

    monkeypatch.setattr(dialog, "_inspect_file", delayed_check)
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    dialog.forensics_button.click()
    try:
        dialog.tabs.setCurrentWidget(dialog.visual_tab)
        assert dialog.visual_button.isVisible()
        assert not dialog.visual_button.isEnabled()
        assert dialog.visual_button.text() == "Another check is running"
    finally:
        resume.set()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.visual_button.isEnabled()
    assert dialog.visual_button.text() == "Run visual geometry checks"


@pytest.mark.parametrize("c2pa", ["Not run", "Not verified"])
def test_completed_file_checks_with_limited_provenance(qtbot, saved_case, c2pa):
    from euroid_forensics.fraud_detection.provenance import FILE_CHECK_VERSION

    repo, _, _ = saved_case
    case = repo.load_review("legacy-case")
    repo.save_forensics(
        case,
        "file",
        {
            "version": FILE_CHECK_VERSION - 1 if c2pa == "Not run" else FILE_CHECK_VERSION,
            "checks": [
                ["Stored file integrity", "Consistent", "hash"],
                ["File structure", "Readable", "decoded"],
                ["Sharpness", "Within pilot range", "pilot"],
                ["Lighting", "Within pilot range", "pilot"],
                ["Contrast", "Within pilot range", "pilot"],
                ["Signed provenance (C2PA)", c2pa, "unavailable"],
            ],
        },
    )
    dialog = CaseReviewDialog(repo, case.case_id)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert tab_mark(dialog, dialog.file_tab) == "Completed; limited conclusion"
    assert "Completed / limited: 1" in dialog.review_summary.text()
    assert "No file alerts" in dialog.file_summary.text()
    assert repo.load_review(case.case_id).status == "Pending review"


def test_partial_model_execution_remains_review(qtbot, saved_case):
    repo, _, _ = saved_case
    case = repo.load_review("legacy-case")
    repo.save_forensics(
        case,
        "models",
        {
            "results": [
                {
                    "model": "DiffNet",
                    "status": "Experimental result",
                    "detail": "Synthetic",
                    "source_sha256": case.image_sha256,
                    "score": 0.4,
                },
                {"model": "TruFor", "status": "Not configured", "detail": "Missing runtime"},
            ]
        },
    )
    dialog = CaseReviewDialog(repo, case.case_id)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert tab_mark(dialog, dialog.model_tab) == "Needs review"
    assert row_mark(dialog.model_table, "DiffNet") == "Completed; limited conclusion"
    assert row_mark(dialog.model_table, "TruFor") == "Informational or not checked"


def test_run_all_checks_in_order_and_preserve_decision(qtbot, saved_case, monkeypatch):
    repo, image, values = saved_case
    stages = []
    monkeypatch.setattr("euroid_forensics.fraud_detection.model_runner._config", lambda _: None)

    def scan(data, fields, *, region, use_rapid, progress):
        assert data == image
        assert region is None
        return compare_fields(
            fields, {key: [(value, 99)] for key, value in values.items()}, engine="Synthetic OCR"
        )

    monkeypatch.setattr("euroid_forensics.ui.ktp_admin.assess_saved_card", scan)
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog._evidence_ready)
    for method in ("_run_ocr", "_inspect_file", "_run_classical", "_run_models", "_run_visual"):
        original = getattr(dialog, method)

        def track(*args, original=original, method=method, **kwargs):
            stages.append(method)
            return original(*args, **kwargs)

        monkeypatch.setattr(dialog, method, track)
    dialog.tabs.setCurrentWidget(dialog.evidence_tab)
    qtbot.mouseClick(dialog.run_all_button, Qt.MouseButton.LeftButton)
    assert dialog._batch_active
    assert not dialog.run_all_button.isEnabled()
    assert not dialog.save.isEnabled()
    qtbot.waitUntil(lambda: not dialog._batch_active and dialog.worker is None, timeout=20000)
    assert stages == ["_run_ocr", "_inspect_file", "_run_classical", "_run_models", "_run_visual"]
    assert dialog.batch_progress.value() == 5
    assert "All available checks attempted" in dialog.batch_status.text()
    assert "not configured" in dialog.batch_status.text()
    assert dialog.tabs.currentWidget() is dialog.evidence_tab
    saved = repo.load_review("legacy-case")
    assert saved.admin_ocr is not None
    assert set(saved.forensics) >= {"file", "models", "visual", "classical"}
    assert len(saved.forensics["classical"]["results"]) == 6
    assert saved.status == "Pending review"
    assert saved.decided_at is None
    assert dialog.run_all_button.isEnabled()


def test_batch_failure_continues_and_stop_prevents_later_stages(qtbot, saved_case, monkeypatch):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog._evidence_ready)
    monkeypatch.setattr("euroid_forensics.fraud_detection.model_runner._config", lambda _: None)

    def fail(*args):
        raise ValueError("Synthetic OCR failure")

    monkeypatch.setattr(dialog, "_run_ocr", fail)
    dialog._run_all_checks()
    qtbot.waitUntil(lambda: not dialog._batch_active, timeout=20000)
    assert "Synthetic OCR failure" in dialog.batch_status.text()
    assert dialog.batch_progress.value() == 5
    assert "visual" in repo.load_review("legacy-case").forensics
    assert tab_mark(dialog, dialog.ocr_tab) == "Needs review"
    dialog._run_all_checks()
    dialog._stop_all_checks()
    qtbot.waitUntil(lambda: not dialog._batch_active, timeout=20000)
    assert dialog.batch_progress.value() == 1
    assert "Stopped after 1 of 5 stages" in dialog.batch_status.text()
    assert dialog.run_all_button.isEnabled()


def test_evidence_last_and_compact_rows(qtbot, saved_case):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog._evidence_ready)
    assert dialog.tabs.indexOf(dialog.evidence_tab) == dialog.tabs.count() - 1
    dialog.tabs.setCurrentWidget(dialog.evidence_tab)
    table = dialog.evidence_table
    for width, height in ((1100, 760), (1450, 900), (980, 680)):
        dialog.resize(width, height)
        qtbot.waitUntil(
            lambda: abs(sum(table.columnWidth(i) for i in range(5)) - table.viewport().width()) <= 2
        )
        assert table.horizontalScrollBar().maximum() <= 2
        assert table.rowHeight(0) < 90
        assert table.rowHeight(1) < 90
        assert table.item(0, 4).toolTip() == table.item(0, 4).text()
    dialog.resize(500, 380)
    qtbot.wait(30)
    assert (
        table.horizontalScrollBar().maximum() > 0
        or dialog.evidence_tab.horizontalScrollBar().maximum() > 0
        or table.viewport().width() >= 740
    )
    assert table.item(0, 4).text()


def test_classical_diagnostic_map_restored(qtbot, saved_case):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog._evidence_ready)
    dialog.tabs.setCurrentWidget(dialog.classical_tab)
    dialog.classical_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.classical_table.rowCount() == 6)
    assert tab_mark(dialog, dialog.classical_tab) == "Needs review"
    assert "Manual review required" in dialog.classical_note.text()
    from euroid_forensics.ui.review_marks import ReviewMark, status_icon

    assert (
        status_icon(dialog, ReviewMark.COMPLETE).cacheKey()
        != status_icon(dialog, ReviewMark.PASS).cacheKey()
    )
    assert any(
        r.section == "Classical image analysis" and r.status == "Review findings"
        for r in dialog._report_rows
    )
    dialog.classical_table.setCurrentCell(2, 0)
    assert dialog.classical_map_button.isEnabled()
    assert dialog._current_classical_grid() is not None
    reopened = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(reopened)
    reopened.show()
    qtbot.waitUntil(lambda: reopened.worker is None and reopened._evidence_ready)
    reopened.classical_table.setCurrentCell(3, 0)
    assert reopened.classical_map_button.isEnabled()
    assert reopened._current_classical_grid() is not None
    reopened.classical_table.setCurrentCell(0, 0)
    assert not reopened.classical_map_button.isEnabled()


def test_each_result_row_has_its_own_help(qtbot, saved_case):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    assert not hasattr(dialog, "status_help")
    table = dialog.consistency_table
    assert table.horizontalHeaderItem(1).icon().isNull()
    assert table.rowCount() == 6
    for row in range(table.rowCount()):
        check, result = table.item(row, 0), table.item(row, 1)
        assert check.icon().isNull()
        assert not result.icon().isNull()
        assert check.text() in check.toolTip()
        assert result.text() + " (current)" in check.toolTip()
        assert check.text() in result.toolTip()
        assert "All possible results" in result.toolTip()
        assert result.toolTip() == check.toolTip()
    [registry] = table.findItems("NIK registry status", Qt.MatchFlag.MatchExactly)
    assert "Not checked (current)" in registry.toolTip()
    assert "Consistent" not in registry.toolTip()
    [nik] = table.findItems("NIK format", Qt.MatchFlag.MatchExactly)
    nik_result = table.item(nik.row(), 1)
    assert "Inconsistent" in nik_result.toolTip()
    assert "Needs manual review" in nik_result.toolTip()
    assert f"Current result: {nik_result.text()}" in nik_result.toolTip()
    assert "All possible results" in dialog.preview_status.toolTip()
    assert "All possible results" in dialog.visual_note.toolTip()
    assert not dialog.preview_help.pixmap().isNull()
    assert not dialog.visual_help.pixmap().isNull()
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    dialog.forensics_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 0)
    [check] = dialog.forensics_table.findItems(
        "Signed provenance (C2PA)", Qt.MatchFlag.MatchExactly
    )
    assert "Unsigned (current)" in check.toolTip()
    assert "Valid signature" in check.toolTip()
    assert "Within pilot range" not in check.toolTip()
    assert "not evidence of forgery" in dialog.forensics_table.item(check.row(), 1).toolTip()
    for table, col in ((dialog.form, 3), (dialog.evidence_table, 2), (dialog.forensics_table, 1)):
        assert table.rowCount() > 0
        for row in range(table.rowCount()):
            assert table.item(row, 0).icon().isNull()
            assert table.item(row, col).toolTip() == table.item(row, 0).toolTip()


def test_row_help_explanations_are_contextual():
    from euroid_forensics.ui.status_help import explanation, row_guide

    assert "birth date" in explanation("Document Consistency", "NIK and birth date", "Consistent")
    assert "recorded sex" in explanation(
        "Document Consistency", "NIK and recorded sex", "Consistent"
    )
    assert explanation("Document Consistency", "NIK format", "Inconsistent") != explanation(
        "Document Consistency", "Administrative address", "Inconsistent"
    )
    assert "Dukcapil" in row_guide("Document Consistency", "NIK registry status", "Not checked")
    assert "Provisional mismatch" not in row_guide(
        "Document Consistency", "NIK format", "Consistent"
    )
    assert "Provisional mismatch" in row_guide(
        "Document Consistency", "Administrative address", "Consistent"
    )
    assert "full name" in row_guide("OCR Comparison", "Nama lengkap", "Match")
    assert "No optional value to compare" not in row_guide(
        "OCR Comparison", "Nama lengkap", "Match"
    )
    assert "No optional value to compare" in row_guide("OCR Comparison", "Agama", "Not checked")
    assert "Not applicable" in row_guide("Image Forensics", "JPEG compression", "Not available")
    assert "Not applicable" not in row_guide(
        "Image Forensics", "Error level analysis", "Not available"
    )
    assert "Not assessed" in row_guide("File checks", "Card region quality", "Descriptive only")
    assert explanation("File checks", "Sharpness", "Consider retake") != explanation(
        "File checks", "Lighting", "Consider retake"
    )
    assert "DiffNet" in explanation("AI model results", "DiffNet", "Scored")
    assert "TruFor" in explanation("AI model results", "TruFor", "Scored")


def test_classical_rows_distinguish_completion_from_missing_evidence(
    qtbot, saved_case, monkeypatch
):
    repo, _, _ = saved_case
    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog._evidence_ready)
    statuses = ("Descriptive only", "Not applicable", "Not available")
    labels = (
        "Measurement completed; no authenticity conclusion",
        "Measurement not applicable",
        "Measurement unavailable; needs review",
    )
    monkeypatch.setattr(
        "euroid_forensics.ui.ktp_admin.validated_rows",
        lambda *_: [
            {
                "tool": f"Test {i}",
                "status": status,
                "observation": "Synthetic test",
                "limitation": "No authenticity verdict",
            }
            for i, status in enumerate(statuses)
        ],
    )
    dialog._show_classical({}, restored=True)
    for row, (status, label) in enumerate(zip(statuses, labels, strict=True)):
        check = dialog.classical_table.item(row, 0)
        result = dialog.classical_table.item(row, 1)
        assert check.icon().isNull()
        assert not result.icon().isNull()
        assert result.text() == status
        assert result.data(Qt.ItemDataRole.AccessibleDescriptionRole) == label
        assert "Current result:" in result.toolTip()
    from euroid_forensics.ui.review_marks import ReviewMark, status_icon

    table = dialog.classical_table
    assert table.horizontalHeaderItem(1).text() == "Measurement status"
    assert table.item(0, 1).icon().cacheKey() != status_icon(table, ReviewMark.PASS).cacheKey()
    assert table.item(2, 1).icon().cacheKey() != status_icon(table, ReviewMark.RISK).cacheKey()
    assert tab_mark(dialog, dialog.classical_tab) == "Needs review"
