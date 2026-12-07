import hashlib
import importlib.util
import io
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import Qt

from euroid_forensics.domain.ktp_intake import validate_fields
from euroid_forensics.ocr.ktp import (
    MATCH,
    MISMATCH,
    UNCERTAIN,
    assess_card,
    compare_fields,
    read_fields,
)
from euroid_forensics.storage.case_repository import APPROVED, PENDING, RETURNED, CaseRepository
from euroid_forensics.ui.ktp_admin import CaseReviewDialog
from euroid_forensics.ui.ktp_intake import KtpIntakeDialog

VALUES = {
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


def words_tsv(lines):
    return "\n".join(
        f"5\t1\t1\t1\t{i}\t{j}\t0\t0\t10\t10\t{confidence}\t{word}"
        for i, (line, confidence) in enumerate(lines, 1)
        for j, word in enumerate(line.split(), 1)
    )


def image_bytes(lines=()):
    width = 880
    image = Image.new("RGB", (width, max(100, 55 * (len(lines) + 1))), "white")
    font = ImageFont.load_default(size=34)
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(lines):
        draw.text((30, 20 + i * 55), line, fill="black", font=font)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_ocr_normalizes_labels_and_refers_ambiguous_text_to_manual_review():
    values = validate_fields(VALUES, {})
    data = words_tsv(
        [
            ("NIK : 0000000000000001", 95),
            ("Nama : Test", 95),
            ("Tempat/Tgl Lahir : Test City, 1-1-2000", 96),
            ("Alamat : Other Lane", 61),
            ("Kabupaten / Kota : Test City", 96),
            ("Kelurahan / Desa : Test Village", 96),
            ("RT/RW : 1 / 002", 94),
            ("Kecamatan : First District", 95),
            ("Kecamatan : Second District", 95),
        ]
    )
    result = compare_fields(values, read_fields(data))["fields"]
    assert result["nik"]["status"] == MISMATCH
    assert result["address"]["status"] == UNCERTAIN
    assert result["district"]["status"] == UNCERTAIN
    for field in ("name", "birth_place", "birth_date", "city", "village", "rt", "rw"):
        assert result[field]["status"] == MATCH


def test_ocr_returns_case_can_resume_and_resubmit_to_same_admin_queue(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "cases.sqlite3"
    repo = CaseRepository(path)
    image = image_bytes()
    sha = hashlib.sha256(image).hexdigest()
    corrected = "0000000000000001"
    readings = {"nik": [(corrected, 99)], "name": [("TEST", 99)], "city": [("Test City", 99)]}

    def mock_assessment(data, values, states):
        return compare_fields(validate_fields(values, states), readings)

    monkeypatch.setattr("euroid_forensics.ui.ktp_intake.assess_card", mock_assessment)
    repo.submit("returned-case", VALUES, {}, image, sha, ocr=mock_assessment(image, VALUES, {}))
    original = repo.load_review("returned-case")
    assert repo.receipt("returned-case").status == RETURNED
    assert not repo.list_pending()

    dialog = KtpIntakeDialog(repo)
    qtbot.addWidget(dialog)
    dialog.show()
    monkeypatch.setattr(
        "euroid_forensics.ui.ktp_intake.QInputDialog.getText", lambda *args: ("returned-case", True)
    )
    dialog._find_returned()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.pages.currentIndex() == 4)
    assert corrected in dialog.receipt.text()
    qtbot.mouseClick(dialog.edit_returned, Qt.MouseButton.LeftButton)
    dialog.inputs["nik"].setText(corrected)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.pages.currentIndex() == 4)
    assert "Pending review" in dialog.receipt.text()
    receipt = repo.receipt("returned-case")
    assert (receipt.status, receipt.revision) == (PENDING, 2)
    updated = VALUES | {"nik": corrected}
    repo.submit("returned-case", updated, {}, image, sha, expected_revision=1)
    assert len(repo.list_cases()) == 1
    with closing(sqlite3.connect(path)) as conn:
        archived = conn.execute("SELECT revision FROM ktp_revisions").fetchall()
    assert archived == [(1,)]
    assert receipt.ocr["fields"]["address"]["status"] == UNCERTAIN
    with pytest.raises(ValueError, match="has changed"):
        repo.save_admin_ocr(original, mock_assessment(image, VALUES, {}))

    admin = CaseReviewDialog(repo, "returned-case")
    qtbot.addWidget(admin)
    admin.show()
    qtbot.waitUntil(lambda: admin.worker is None and admin.form.rowCount() > 0)
    assert admin.form.item(0, 1).text() == corrected
    assert admin.form.item(0, 2).text() == corrected
    assert admin.form.item(0, 3).text() == MATCH
    assert "manual review" in admin.ocr_details.text()


@pytest.fixture
def indonesian_ocr_photo():
    model_dir = Path(os.environ.get("EUROID_TESSDATA") or Path(sys.prefix) / "tessdata")
    if (
        importlib.util.find_spec("tesserocr") is None
        or not (model_dir / "ind.traineddata").is_file()
    ):
        pytest.skip("Optional offline OCR engine and model are not installed")
    return image_bytes(
        [
            "SYNTHETIC OCR TEST IMAGE",
            "NIK: 0000000000000000",
            "Nama: TEST",
            "Tempat/Tgl Lahir: Test City, 01-01-2000",
            "Jenis Kelamin: Perempuan",
            "Alamat: Synthetic Lane",
            "Kota Test City",
        ]
    )


def test_indonesian_tesseract_reads_clear_synthetic_photo(indonesian_ocr_photo):
    result = assess_card(indonesian_ocr_photo, VALUES, {})
    assert result["engine"].startswith("tesseract")
    assert result["fields"]["nik"]["value"] == VALUES["nik"]
    assert result["fields"]["nik"]["status"] == MATCH
    assert result["fields"]["name"]["status"] == MATCH
    assert result["fields"]["address"]["status"] == MATCH


@pytest.mark.parametrize("status", [PENDING, APPROVED])
def test_admin_runs_real_ocr_on_existing_saved_photo(qtbot, tmp_path, status, indonesian_ocr_photo):
    path = tmp_path / "cases.sqlite3"
    repo = CaseRepository(path)
    image = indonesian_ocr_photo
    values = VALUES | {"nik": "0000000000000001"}
    sha = hashlib.sha256(image).hexdigest()
    repo.submit("legacy-case", values, {}, image, sha)
    if status == APPROVED:
        repo.record_decision("legacy-case", APPROVED, "Already reviewed")
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE ktp_admin_ocr")
        conn.execute("PRAGMA user_version = 3")

    admin = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(admin)
    admin.show()
    qtbot.waitUntil(admin.ocr_button.isEnabled)
    assert admin.form.item(0, 2).text() == "—"
    qtbot.mouseClick(admin.ocr_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: admin.worker is None and admin.message.text() == "OCR comparison saved."
    )
    assert admin.form.item(0, 1).text() == values["nik"]
    assert admin.form.item(0, 2).text() == VALUES["nik"]
    assert admin.form.item(0, 3).text() == MISMATCH

    saved = CaseRepository(path).load_review("legacy-case")
    assert saved.status == status
    assert saved.image == image and saved.revision == 1
    assert not repo.receipt("legacy-case").ocr
    assert saved.admin_ocr["fields"]["nik"]["status"] == MISMATCH
    if status == APPROVED:
        assert saved.reason == "Already reviewed"

    reopened = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(reopened)
    reopened.show()
    qtbot.waitUntil(reopened.ocr_button.isEnabled)
    assert reopened.form.item(0, 3).text() == MISMATCH
    assert "Admin OCR" in reopened.ocr_details.text()
