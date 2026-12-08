import sqlite3
from contextlib import closing
from datetime import date
from importlib.resources import as_file, files

import pytest

from euroid_forensics.document_validation.indonesia_regions import REFERENCE_FILE
from euroid_forensics.document_validation.ktp_consistency import assess_ktp_consistency


@pytest.mark.parametrize(
    "encoded, birth, sex, format_result, birth_result, sex_result",
    [
        ("180420", "2020-04-18", "laki laki", "Consistent", "Consistent", "Consistent"),
        ("580420", "2020-04-18", "perempuan", "Consistent", "Consistent", "Consistent"),
        ("580420", "2020-05-18", "laki laki", "Consistent", "Inconsistent", "Inconsistent"),
        (
            "310220",
            "2020-02-29",
            "laki laki",
            "Inconsistent",
            "Needs manual review",
            "Needs manual review",
        ),
        ("290200", "29-02-2000", "Laki-laki", "Consistent", "Consistent", "Consistent"),
    ],
)
def test_nik_observations_check_dates_and_recorded_sex_independently(
    encoded, birth, sex, format_result, birth_result, sex_result
):
    findings = {
        name: status
        for name, status, _ in assess_ktp_consistency(
            {"nik": f"000000{encoded}0000", "birth_date": birth, "gender": sex}
        )
    }
    assert findings["NIK format"] == format_result
    assert findings["NIK and birth date"] == birth_result
    assert findings["NIK and recorded sex"] == sex_result
    assert findings["NIK registry status"] == "Not checked"


@pytest.mark.parametrize(
    "issued,status",
    [
        ("2019-12-31", "Inconsistent"),
        ("2020-01-02", "Consistent"),
        ("2026-12-08", "Inconsistent"),
        ("", "Needs manual review"),
    ],
)
def test_issue_date_chronology(issued, status):
    findings = dict(
        (name, result)
        for name, result, _ in assess_ktp_consistency(
            {"birth_date": "2020-01-01", "issue_date": issued}, today=date(2026, 12, 7)
        )
    )
    assert findings["Birth and issue dates"] == status


@pytest.mark.parametrize(
    "province, city, district, village, status, detail",
    [
        (
            "Provinsi Banten",
            "Kab. Lebak",
            "Kec. Sobang",
            "Desa Hariang",
            "Consistent",
            "Sobang › Hariang",
        ),
        ("Banten", "Lebak", "Sobang", "Bejod", "Inconsistent", "different parent"),
        ("Banten", "Lebak", "Wanasalam", "Bejod", "Consistent", "Wanasalam › Bejod"),
        ("Banten", "Lebak", "Sobang", "Sukajaya", "Consistent", "Sobang › Sukajaya"),
        ("Banten", "Lebak", "Sajira", "Sukajaya", "Consistent", "Sajira › Sukajaya"),
        (
            "Banten",
            "Kota Lebak",
            "Sobang",
            "Hariang",
            "Inconsistent",
            "different administrative type",
        ),
        (
            "D.K.I. Jakarta",
            "Kota Jakarta Pusat",
            "Gambir",
            "Kel. Gambir",
            "Consistent",
            "Jakarta Pusat",
        ),
        (
            "D.I. Yogyakarta",
            "Yogyakarta",
            "Tegalrejo",
            "Kricak",
            "Consistent",
            "Tegalrejo › Kricak",
        ),
        ("Jawa Barat", "Bandung", "Cimenyan", "Cimenyan", "Consistent", "Kabupaten Bandung"),
        ("Jawa Barat", "Kota Bandung", "Cimenyan", "Cimenyan", "Inconsistent", "different parent"),
        ("Jawa Barat", "Lebak", "Sobang", "Hariang", "Inconsistent", "Kabupaten / Kota"),
        (
            "Bali",
            "Kota Denpasar",
            "Denpasar Selatan",
            "Sanur",
            "Consistent",
            "Denpasar Selatan › Sanur",
        ),
        (
            "Papua Barat Daya",
            "Kota Sorong",
            "Distrik Sorong",
            "Kel. Remu Utara",
            "Consistent",
            "Sorong › Remu Utara",
        ),
        ("", "Lebak", "Sobang", "Hariang", "Needs manual review", "Provinsi"),
        (
            "Banten",
            "Lebak",
            "Sobang",
            "Synthetic locality",
            "Needs manual review",
            "historical name",
        ),
    ],
)
def test_address_consistency_checks_the_complete_path(
    province, city, district, village, status, detail
):
    findings = assess_ktp_consistency(
        {"province": province, "city": city, "district": district, "village": village}
    )
    assert findings[-1][0:2] == ("Administrative address", status)
    assert detail in findings[-1][2]


@pytest.mark.parametrize("ocr_only_province", [False, True])
@pytest.mark.parametrize(
    "village,status",
    [("Sorkam Kanan", "Needs manual review"), ("Desa Sorkam Kanan", "Consistent")],
)
def test_address_consistency_uses_explicit_type_to_resolve_same_name(
    village, status, ocr_only_province
):
    values = {
        "province": "Sumatera Utara",
        "city": "Tapanuli Tengah",
        "district": "Sorkam Barat",
        "village": village,
    }
    candidates = {"province": values.pop("province")} if ocr_only_province else {}
    findings = assess_ktp_consistency(values, address_candidates=candidates)
    assert findings[-1][1] == status


def test_reference_covers_each_level_and_has_no_orphan_regions():
    reference = files("euroid_forensics").joinpath("assets", "indonesia_regions", REFERENCE_FILE)
    with as_file(reference) as file_path:
        with closing(sqlite3.connect(f"{file_path.as_uri()}?mode=ro", uri=True)) as db:
            assert db.execute("SELECT level, count(*) FROM region GROUP BY level").fetchall() == [
                (1, 38),
                (2, 514),
                (3, 7285),
                (4, 83762),
            ]
            assert db.execute(
                """SELECT count(*) FROM region AS child
                LEFT JOIN region AS parent ON child.parent = parent.code
                WHERE child.level > 1 AND (parent.code IS NULL OR parent.level != child.level - 1)"""
            ).fetchone() == (0,)
