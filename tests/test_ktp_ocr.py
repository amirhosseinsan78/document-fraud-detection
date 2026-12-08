import hashlib
import importlib.util
import io
import os
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import Qt

from euroid_forensics.domain.ktp_intake import validate_fields
from euroid_forensics.ocr.ktp import (
    FORMAT_MATCH,
    MATCH,
    MISMATCH,
    NO_VALUE,
    OCR_ONLY,
    UNCERTAIN,
    _crop_line_reading,
    _refine_word_spacing,
    assess_card,
    compare_fields,
    read_fields,
    read_rapid_fields,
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

    monkeypatch.setattr(
        "euroid_forensics.ui.ktp_intake.assess_saved_card",
        lambda data, fields, **kwargs: compare_fields(fields, readings),
    )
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
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.pages.currentIndex() == 2)
    dialog.inputs["nik"].setText(corrected)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    dialog.confirm_fields.setChecked(True)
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
    assert "admin review" in admin.ocr_details.text()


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
        lambda: admin.worker is None and admin.message.text() == "OCR comparison saved.",
        timeout=90000,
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


def test_rapidocr_joins_separate_label_and_value_boxes_without_form_guidance():
    def box(x, y, text, confidence=98):
        return {
            "box": [[x, y], [x + 80, y], [x + 80, y + 18], [x, y + 18]],
            "text": text,
            "confidence": confidence,
        }

    boxes = [
        box(20, 20, "NIK", 89),
        box(240, 22, "0000000000000001", 99),
        box(20, 60, "Nama"),
        box(240, 61, "TEST"),
        box(20, 100, "TempaU/TglLahir"),
        box(240, 101, "Test City.01-01-2000"),
        box(20, 140, "Jenis kelamin"),
        box(240, 142, "LAKILAKI"),
        box(450, 142, "Gol. Daran"),
        box(20, 180, "Kecamalan"),
        box(240, 180, "Test District"),
        box(20, 220, "PROVINSITest Province"),
        box(20, 260, "KABUPATENTest City"),
    ]
    readings = read_rapid_fields(boxes)
    result = compare_fields(validate_fields(VALUES, {}), readings)["fields"]
    assert result["nik"]["status"] == MISMATCH
    assert result["name"]["status"] == MATCH
    assert result["birth_place"]["status"] == MATCH
    assert result["birth_date"]["status"] == MATCH
    assert result["gender"]["status"] == MISMATCH
    assert result["district"]["status"] == MATCH
    assert result["province"]["status"] == MATCH
    assert result["city"]["status"] == MATCH

    # Changing a submitted value changes comparison, never the independently read text.
    changed = compare_fields(validate_fields(VALUES | {"name": "OTHER"}, {}), readings)["fields"]
    assert changed["name"]["value"] == result["name"]["value"]
    assert changed["name"]["status"] == MISMATCH


def test_optional_fields_are_read_without_overwriting_submitted_values():
    readings = {
        "nik": [(VALUES["nik"], 99)],
        "name": [(VALUES["name"], 99)],
        "city": [(VALUES["city"], 99)],
        "occupation": [("SYNTHETIC WORKER", 99)],
        "marital_status": [("TEST STATUS", 99)],
        "issue_place": [("TEST CITY", 84)],
    }
    form = validate_fields(VALUES, {})
    result = compare_fields(form, readings)["fields"]
    assert result["occupation"]["status"] == OCR_ONLY
    assert result["occupation"]["value"] == "SYNTHETIC WORKER"
    assert result["marital_status"]["status"] == OCR_ONLY
    assert result["issue_place"]["status"] == UNCERTAIN
    assert result["issue_date"]["status"] == NO_VALUE
    assert form["occupation"]["value"] is None
    supplied = validate_fields(VALUES | {"occupation": "OTHER JOB"}, {})
    assert compare_fields(supplied, readings)["fields"]["occupation"]["status"] == MISMATCH


@pytest.mark.parametrize(
    ("submitted", "read", "status"),
    [
        ("KP SAMPLE ROAD", "KP.SAMPLEROAD", FORMAT_MATCH),
        ("KP. SAMPLE ROAD", "KP. SAMPLE ROAD", MATCH),
        ("KP SAMPLE ROAD", "KP OTHER ROAD", MISMATCH),
        ("ROAD 12", "ROAD 13", MISMATCH),
        ("ROAD 1 2", "ROAD 12", MISMATCH),
        ("ROAD 1/2", "ROAD 12", MISMATCH),
    ],
)
def test_address_format_does_not_hide_changed_letters_or_numbers(submitted, read, status):
    readings = {
        "nik": [(VALUES["nik"], 99)],
        "name": [(VALUES["name"], 99)],
        "address": [(read, 99)],
    }
    form = validate_fields(VALUES | {"address": submitted}, {})
    result = compare_fields(form, readings)["fields"]["address"]
    assert result["status"] == status
    assert result["value"] == read
    assert form["address"]["value"] == submitted


@pytest.mark.parametrize(
    "place, issued, score, expected",
    [
        ("LEBAK", "01-01-2020", 98, OCR_ONLY),
        ("SAMPLE CITY", "01-01-2020", 98, UNCERTAIN),
        ("LEBAK", "01-01-1999", 98, UNCERTAIN),
        ("LEBAK", "01-01-2999", 98, UNCERTAIN),
        ("LEBAK", "01-01-2020", 84, UNCERTAIN),
    ],
)
def test_unlabelled_issue_pair_requires_corroboration(place, issued, score, expected):
    def box(x, y, text, confidence=98):
        return {
            "box": [[x, y], [x + 80, y], [x + 80, y + 18], [x, y + 18]],
            "text": text,
            "confidence": confidence,
        }

    evidence = defaultdict(list)
    readings = read_rapid_fields(
        [
            box(20, 20, "NIK"),
            box(240, 20, VALUES["nik"]),
            box(20, 60, "Nama"),
            box(240, 60, "TEST"),
            box(20, 100, "Tempat/Tgl Lahir"),
            box(240, 100, "Test City, 01-01-2000"),
            box(20, 180, "Pekerjaan"),
            box(240, 180, "TEST WORK"),
            box(600, 200, place),
            box(600, 230, issued, score),
        ],
        evidence=evidence,
    )
    form = validate_fields(VALUES, {})
    result = compare_fields(form, readings, evidence=evidence)["fields"]
    assert result["issue_place"]["value"] == place
    assert result["issue_date"]["value"] == issued
    assert result["issue_place"]["status"] == expected
    assert result["issue_date"]["status"] == expected
    assert result["issue_date"]["ocr_confidence"] == score
    assert form["issue_date"]["value"] is None
    if expected == OCR_ONLY:
        assert "date chronology" in result["issue_date"]["evidence"][0]["assignment"]
        supplied = validate_fields(VALUES | {"issue_date": "02-01-2020"}, {})
        assert compare_fields(supplied, readings)["fields"]["issue_date"]["status"] == MISMATCH


def test_optional_labels_spacing_and_evidence_coordinates():
    def box(x, y, text, score=98):
        return {
            "box": [[x, y], [x + 90, y], [x + 90, y + 18], [x, y + 18]],
            "text": text,
            "confidence": score,
        }

    data = [
        box(20, 20, "NIK"),
        box(240, 20, VALUES["nik"]),
        box(20, 60, "Nama"),
        box(240, 60, "TEST"),
        box(20, 100, "Tempat/Tgl Lahir"),
        box(240, 100, "Test City, 01-01-2000"),
        box(20, 140, "Jenis kelamin"),
        box(240, 140, "Perempuan"),
        box(400, 140, "Gol. Darah"),
        box(540, 140, "AB"),
        box(20, 180, "Agama"),
        box(240, 180, "TEST VALUE"),
        box(20, 220, "Pekerjaan"),
        box(240, 220, "SYNTHETICWORKER"),
        box(20, 260, "Kewarganegaraan"),
        box(240, 260, "WNI"),
        box(20, 300, "Berlaku Hingga"),
        box(240, 300, "SEUMUR HIDUP"),
        box(600, 280, "SAMPLE CITY"),
        box(600, 312, "01012020"),
    ]
    evidence = defaultdict(list)
    readings = read_rapid_fields(data, evidence=evidence, offset=(10, 20))
    readings["occupation"].append(("SYNTHETIC WORKER", 97))
    fields = validate_fields(VALUES, {})
    result = compare_fields(fields, readings, evidence=evidence)["fields"]
    for key in ("blood_type", "religion", "nationality", "valid_until", "occupation"):
        assert result[key]["status"] == OCR_ONLY
        assert result[key]["evidence"][0]["engine"] == "RapidOCR"
    assert result["gender"]["status"] == MATCH
    assert result["blood_type"]["evidence"][0]["box"] == [550.0, 160.0, 640.0, 178.0]
    assert result["issue_date"]["normalized"] == "2020-01-01"
    assert result["issue_date"]["status"] == UNCERTAIN
    assert result["issue_date"]["evidence"][0]["confidence"] == 98
    assert "Unlabelled" in result["issue_date"]["evidence"][0]["assignment"]
    assert result["issue_date"]["reason"]
    assert result["occupation"]["normalized"] == "syntheticworker"
    # Old submissions do not contain the four newly introduced keys.
    for key in ("blood_type", "religion", "nationality", "valid_until"):
        fields.pop(key)
    assert compare_fields(fields, readings)["fields"]["nationality"]["status"] == OCR_ONLY


def test_manual_review_exposes_conflict_and_no_value_reasons():
    readings = {
        "nik": [(VALUES["nik"], 99)],
        "name": [(VALUES["name"], 99)],
        "city": [(VALUES["city"], 99)],
        "occupation": [("TEST WORK", 99), ("OTHER WORK", 98)],
    }
    result = compare_fields(validate_fields(VALUES, {}), readings)["fields"]
    assert result["occupation"]["reason"] == "Conflicting OCR readings"
    assert len(result["occupation"]["candidates"]) == 2
    assert result["issue_place"]["status"] == NO_VALUE


def test_separate_recognition_and_decision_scores_and_date_display():
    readings = {
        "nik": [(VALUES["nik"], 99)],
        "name": [(VALUES["name"], 98)],
        "city": [(VALUES["city"], 99)],
        "issue_date": [("01012020", 84)],
    }
    evidence = {
        "issue_date": [
            {
                "value": "01012020",
                "confidence": 98.75,
                "decision_score": 84,
                "engine": "RapidOCR",
                "assignment": "Unlabelled layout candidate",
            }
        ]
    }
    result = compare_fields(validate_fields(VALUES, {}), readings, evidence=evidence)["fields"]
    date = result["issue_date"]
    assert date["ocr_confidence"] == 98.75
    assert date["decision_score"] == 84
    assert date["display_value"] == "01-01-2020"
    assert date["value"] == "01012020"
    assert date["status"] == UNCERTAIN


def test_empty_label_and_offset_validity_value():
    def box(x, y, text, score=98):
        return {
            "box": [[x, y], [x + 80, y], [x + 80, y + 18], [x, y + 18]],
            "text": text,
            "confidence": score,
        }

    boxes = [
        box(20, 20, "NIK"),
        box(240, 20, VALUES["nik"]),
        box(20, 60, "Nama"),
        box(240, 60, "TEST"),
        box(20, 100, "Kota"),
        box(240, 100, VALUES["city"]),
        box(20, 140, "Jenis kelamin"),
        box(240, 140, "Perempuan"),
        box(400, 140, "Gol. Darah"),
        box(20, 300, "Berlaku Hingga"),
        box(240, 313, "SEUMURHIDUP"),
    ]
    evidence = defaultdict(list)
    readings = read_rapid_fields(boxes, evidence=evidence)
    form = validate_fields(VALUES, {})
    result = compare_fields(form, readings, evidence=evidence)["fields"]
    assert result["blood_type"]["status"] == NO_VALUE
    assert result["blood_type"]["value"] is None
    assert result["blood_type"]["ocr_confidence"] is None
    assert result["valid_until"]["status"] == OCR_ONLY
    assert result["valid_until"]["display_value"] == "SEUMUR HIDUP"
    assert result["valid_until"]["value"] == "SEUMURHIDUP"
    assert result["valid_until"]["ocr_confidence"] == 98
    assert (
        compare_fields(
            validate_fields(VALUES | {"blood_type": "A"}, {}), readings, evidence=evidence
        )["fields"]["blood_type"]["status"]
        == UNCERTAIN
    )

    # If two independent candidate values are adjacent, do not choose one.
    evidence = defaultdict(list)
    readings = read_rapid_fields(boxes + [box(350, 313, "02022030")], evidence=evidence)
    assert not readings.get("valid_until")
    result = compare_fields(form, readings, evidence=evidence)["fields"]["valid_until"]
    assert result["status"] == UNCERTAIN
    assert result["reason"] == "Conflicting OCR readings"


def test_layout_reserves_issue_pair_without_merging_into_left_fields():
    def box(x, y, w, text, confidence=99):
        return {
            "box": [[x, y], [x + w, y], [x + w, y + 18], [x, y + 18]],
            "text": text,
            "confidence": confidence,
        }

    boxes = [
        box(20, 20, 80, "NIK"),
        box(240, 20, 200, VALUES["nik"]),
        box(20, 60, 80, "Nama"),
        box(240, 60, 80, "TEST"),
        box(330, 60, 80, "PERSON"),
        box(20, 100, 200, "Tempat/Tgl Lahir"),
        box(240, 100, 230, "Test City, 01-01-2000"),
        box(20, 180, 100, "Pekerjaan"),
        box(240, 180, 330, "TEST WORK"),
        box(600, 180, 80, "SAMPLE CITY"),
        box(20, 212, 200, "Kewarganegaraan"),
        box(240, 212, 45, "WNI"),
        box(590, 212, 110, "01-01-2020"),
        box(20, 250, 160, "Berlaku Hingga"),
        box(240, 250, 150, "SEUMUR HIDUP"),
    ]
    evidence = defaultdict(list)
    readings = read_rapid_fields(boxes, evidence=evidence)
    result = compare_fields(validate_fields(VALUES, {}), readings, evidence=evidence)["fields"]
    assert result["name"]["value"] == "TEST PERSON"
    assert result["occupation"]["value"] == "TEST WORK"
    assert result["nationality"]["value"] == "WNI"
    assert result["issue_place"]["value"] == "SAMPLE CITY"
    assert result["issue_date"]["value"] == "01-01-2020"
    assert result["issue_date"]["status"] == UNCERTAIN
    assert result["occupation"]["evidence"][0]["box"][2] == 570
    assert result["nationality"]["evidence"][0]["box"][2] == 285
    assert result["issue_date"]["evidence"][0]["box"][0] == 590
    assert result["valid_until"]["value"] == "SEUMUR HIDUP"


def test_large_horizontal_gap_does_not_join_unrelated_text_without_issue_pair():
    def box(x, y, w, text):
        return {
            "box": [[x, y], [x + w, y], [x + w, y + 18], [x, y + 18]],
            "text": text,
            "confidence": 99,
        }

    readings = read_rapid_fields(
        [
            box(20, 20, 100, "Pekerjaan"),
            box(240, 20, 100, "TEST WORK"),
            box(600, 20, 80, "OTHER TEXT"),
            box(20, 60, 150, "Kewarganegaraan"),
            box(240, 60, 40, "WNI"),
            box(600, 60, 100, "OTHER TEXT"),
        ]
    )
    assert readings["occupation"] == [("TEST WORK", 99)]
    assert readings["nationality"] == [("WNI", 99)]


def test_rejects_unseparable_invalid_field_content():
    data = words_tsv(
        [
            ("Kewarganegaraan WNI 01-01-2020", 99),
            ("Pekerjaan TEST WORK 01-01-2020", 99),
        ]
    )
    evidence = defaultdict(list)
    readings = read_fields(data, evidence=evidence)
    assert not readings.get("nationality")
    assert not readings.get("occupation")
    result = compare_fields(validate_fields(VALUES, {}), readings, evidence=evidence)["fields"]
    assert result["nationality"]["status"] == UNCERTAIN
    assert result["nationality"]["reason"] == "Invalid field format; inspect OCR evidence"
    assert result["nationality"]["evidence"][0]["value"] == "WNI 01-01-2020"
    assert "box" not in result["nationality"]["evidence"][0]


def test_name_spacing_requires_an_independent_reading():
    form = validate_fields(VALUES | {"name": "TEST PERSON"}, {})
    readings = {
        "nik": [(VALUES["nik"], 99)],
        "city": [(VALUES["city"], 99)],
        "name": [("TESTPERSON", 99)],
    }
    assert compare_fields(form, readings)["fields"]["name"]["value"] == "TESTPERSON"
    readings["name"].append(("TEST PERSON", 98))
    name = compare_fields(form, readings)["fields"]["name"]
    assert name["value"] == "TEST PERSON"
    assert name["status"] == UNCERTAIN
    assert "spacing" in name["reason"]
    readings["name"].append(("TES TPERSON", 96))
    assert compare_fields(form, readings)["fields"]["name"]["value"] is None


def test_local_word_segmentation_requires_same_letters_and_observed_spaces():
    # Word order comes from coordinates, not the order of TSV rows.
    tsv = "5\t1\t1\t1\t1\t2\t110\t5\t80\t30\t98\tPERSON\n5\t1\t1\t1\t1\t1\t10\t5\t80\t30\t97\tTEST"
    assert _crop_line_reading(tsv, "name", "TESTPERSON") == ("TEST PERSON", 97)
    assert _crop_line_reading(tsv, "name", "TESTPERS0N") is None
    assert _crop_line_reading(tsv, "name", "TES TPERSON") is None
    assert _crop_line_reading(tsv.replace("\t97\tTEST", "\t60\tTEST"), "name", "TESTPERSON") is None


def test_refine_spacing_uses_only_original_region(monkeypatch):
    readings = defaultdict(list, {"name": [("TESTPERSON", 99)], "occupation": [("TESTWORK", 99)]})
    evidence = defaultdict(
        list,
        {
            "name": [
                {
                    "value": "TESTPERSON",
                    "confidence": 99,
                    "engine": "RapidOCR",
                    "box": [30, 40, 180, 60],
                }
            ],
            "occupation": [
                {
                    "value": "TESTWORK",
                    "confidence": 99,
                    "engine": "RapidOCR",
                    "box": [30, 100, 180, 120],
                }
            ],
        },
    )
    calls = []

    def scan(png, model_dir, *, timeout, psm):
        assert png.startswith(b"\x89PNG")
        assert psm == 7
        calls.append(png)
        value = "PERSON" if len(calls) <= 2 else "WORK"
        return "Synthetic Tesseract", (
            "5\t1\t1\t1\t1\t1\t10\t5\t80\t30\t97\tTEST\n"
            f"5\t1\t1\t1\t1\t2\t110\t5\t80\t30\t98\t{value}"
        )

    monkeypatch.setattr("euroid_forensics.ocr.ktp._engine_tsv", scan)
    _refine_word_spacing(np.full((300, 400, 3), 255, dtype=np.uint8), readings, evidence, Path("."))
    assert len(calls) == 4
    readings["nik"] = [(VALUES["nik"], 99)]
    readings["city"] = [(VALUES["city"], 99)]
    result = compare_fields(validate_fields(VALUES, {}), readings, evidence=evidence)["fields"]
    assert result["name"]["value"] == "TEST PERSON"
    assert result["name"]["status"] == UNCERTAIN
    assert result["occupation"]["value"] == "TEST WORK"
    assert result["occupation"]["ocr_confidence"] == 97
    assert any(e.get("assignment") == "Localized word segmentation" for e in evidence["name"])
    assert evidence["name"][0]["value"] == "TESTPERSON"
    assert result["occupation"]["status"] == OCR_ONLY


def test_conflicting_occupation_boundaries_do_not_create_new_spelling():
    readings = {
        "nik": [(VALUES["nik"], 99)],
        "city": [(VALUES["city"], 99)],
        "occupation": [("TESTWORK", 99), ("TEST WORK", 98), ("TES TWORK", 97)],
    }
    result = compare_fields(validate_fields(VALUES, {}), readings)["fields"]
    assert result["occupation"]["value"] is None
    assert result["occupation"]["status"] == UNCERTAIN


def test_real_local_word_segmentation_on_synthetic_text(indonesian_ocr_photo):
    model_dir = Path(os.environ.get("EUROID_TESSDATA") or Path(sys.prefix) / "tessdata")
    image = Image.new("RGB", (600, 240), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=34)
    draw.text((30, 60), "TEST PERSON", font=font, fill="black")
    box = draw.textbbox((30, 60), "TEST PERSON", font=font)
    readings = defaultdict(list, {"name": [("TESTPERSON", 99)]})
    evidence = defaultdict(
        list,
        {
            "name": [
                {
                    "value": "TESTPERSON",
                    "confidence": 99,
                    "engine": "Synthetic initial OCR",
                    "box": list(box),
                }
            ]
        },
    )
    _refine_word_spacing(np.asarray(image).copy(), readings, evidence, model_dir)
    assert any(value == "TEST PERSON" for value, _ in readings["name"])


@pytest.mark.parametrize("background", ["plain", "pattern", "low_contrast"])
def test_word_spacing_varied_synthetic_images(indonesian_ocr_photo, background):
    model_dir = Path(os.environ.get("EUROID_TESSDATA") or Path(sys.prefix) / "tessdata")
    image = Image.new("RGB", (640, 300), (220, 230, 240))
    draw = ImageDraw.Draw(image)
    if background == "pattern":
        for y in range(0, 300, 8):
            draw.line((0, y, 640, y + 3), fill=(196, 213, 230), width=1)
    font = ImageFont.load_default(size=42)
    ink = (80, 88, 95) if background == "low_contrast" else (18, 25, 30)
    draw.text((40, 90), "TEST PERSON", font=font, fill=ink)
    box = draw.textbbox((40, 90), "TEST PERSON", font=font)
    readings = defaultdict(list, {"name": [("TESTPERSON", 99)]})
    evidence = defaultdict(
        list,
        {
            "name": [
                {
                    "value": "TESTPERSON",
                    "confidence": 99,
                    "engine": "Synthetic initial OCR",
                    "box": list(box),
                }
            ]
        },
    )
    _refine_word_spacing(np.asarray(image).copy(), readings, evidence, model_dir)
    # Never introduce an unobserved spelling or alter the original reading.
    assert readings["name"][0] == ("TESTPERSON", 99)
    assert all(value in {"TESTPERSON", "TEST PERSON"} for value, _ in readings["name"])
    recovered = any(value == "TEST PERSON" for value, _ in readings["name"])
    print(f"{background}: spacing recovered={recovered}")
    if background == "plain":
        assert recovered
