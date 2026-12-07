from datetime import date

import pytest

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
    "province, district, village, status",
    [
        ("Provinsi Banten", "Kec. Sobang", "Desa Hariang", "Consistent"),
        ("Banten", "Sobang", "Bejod", "Inconsistent"),
        ("Banten", "Wanasalam", "Bejod", "Needs manual review"),
        ("", "Sobang", "Hariang", "Needs manual review"),
    ],
)
def test_address_consistency_distinguishes_missing_and_out_of_scope(
    province, district, village, status
):
    findings = assess_ktp_consistency(
        {"province": province, "city": "Kabupaten Lebak", "district": district, "village": village}
    )
    assert findings[-1][0:2] == ("Administrative address", status)
