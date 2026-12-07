import hashlib
import io
import sqlite3
from contextlib import closing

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
        "AI model results",
    ]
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
    assert "0 of 2 models executed" in dialog.model_note.text()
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
        assert "ask for the original photo" in panel.file_note.text()
        for name, priority, reason in (
            ("Signed provenance (C2PA)", "High provenance alert", "Signed content differs."),
            ("Sharpness", "Photo quality review", "focus on the NIK"),
            ("Contrast", "Photo quality review", "may blend into the card"),
        ):
            [match] = panel.forensics_table.findItems(name, Qt.MatchFlag.MatchExactly)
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

    dialog.result_source.setCurrentIndex(dialog.result_source.findData("submission"))
    assert table.item(address_row, 1).text() == "Consistent"
    assert "Jakarta Pusat › Gambir › Gambir" in table.item(address_row, 2).text()
    assert dialog.consistency_note.text().startswith("Submission OCR")
    assert repo.load_review(case.case_id).status == case.status


@pytest.mark.parametrize(
    "state, province_score, village, expected, detail",
    [
        (
            "Unreadable",
            99,
            "Hariang",
            "Provisional match",
            "Banten › Kabupaten Lebak › Sobang › Hariang",
        ),
        ("Unreadable", 99, "Bejod", "Provisional mismatch", "different parent"),
        ("Unreadable", 50, "Hariang", "Needs manual review", "Provinsi"),
        ("Not printed", 99, "Hariang", "Needs manual review", "Provinsi"),
    ],
)
def test_address_checks_reliable_ocr_only_province_without_confirming_it(
    qtbot, saved_case, state, province_score, village, expected, detail
):
    repo, image, values = saved_case
    values.update(province="Banten", city="Lebak", district="Sobang", village=village)
    address_states = {"province": state}
    fields = validate_fields(values, address_states)
    readings = {key: [(value, 99)] for key, value in values.items()}
    readings["province"] = [("BANTEN", province_score)]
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
    evidence = table.item(address.row(), 2).text()
    assert detail in evidence
    assert ("OCR only: Provinsi = BANTEN" in evidence) == expected.startswith("Provisional")
    case = repo.load_review("address-review")
    assert case.fields["province"] == {"state": state, "value": None}
    assert case.status == "Pending review"
