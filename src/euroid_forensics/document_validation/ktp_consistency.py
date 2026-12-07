"""Offline consistency observations for the Indonesian KTP-el WNI pilot."""

import re
import unicodedata
from collections.abc import Mapping
from datetime import date, datetime

CONSISTENT = "Consistent"
INCONSISTENT = "Inconsistent"
REVIEW = "Needs manual review"

# Kabupaten Lebak, 2025 Village Index, entries 281–290.
# https://www.dpmd.lebakkab.go.id/public/unduh/bankdata/1762244295_a7827f00d16ddc32365e.pdf
SOBANG_VILLAGES = {
    "ciparasi",
    "sobang",
    "sindanglaya",
    "sukamaju",
    "sukajaya",
    "hariang",
    "majasari",
    "sinar jaya",
    "cirompang",
    "sukaresmi",
}


def assess_ktp_consistency(
    values: Mapping[str, str], *, today: date | None = None
) -> list[tuple[str, str, str]]:
    """Check comparable printed values. These observations do not change case decisions."""
    birth = _read_date(values.get("birth_date", ""))
    findings = _assess_nik(values.get("nik", ""), birth, values.get("gender", ""))
    issue = _read_date(values.get("issue_date", ""))
    if birth is None or issue is None:
        chronology = (REVIEW, "Confirm the birth and issue dates on the original card.")
    elif issue < birth:
        chronology = (INCONSISTENT, "The issue date precedes the printed birth date.")
    elif issue > (today or date.today()):
        chronology = (INCONSISTENT, "The issue date is in the future.")
    else:
        chronology = (CONSISTENT, "The issue date is on or after birth and is not in the future.")
    findings.append(("Birth and issue dates", *chronology))
    findings.append(("Administrative address", *_assess_address(values)))
    return findings


def _read_date(value: str) -> date | None:
    for pattern in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    return None


def _assess_nik(nik: str, birth: date | None, gender: str) -> list[tuple[str, str, str]]:
    # PP 40/2019, Article 31. The year in the NIK has two digits.
    encoded = None
    recorded_sex = ""
    digits = re.sub(r"\s+", "", nik)
    if re.fullmatch(r"[0-9]{16}", digits):
        day, month, year = (int(digits[pos : pos + 2]) for pos in (6, 8, 10))
        recorded_sex = "perempuan" if day > 40 else "laki laki"
        day = day - 40 if recorded_sex == "perempuan" else day
        try:
            encoded = date(2000 + year, month, day)
        except ValueError:
            pass

    if not nik:
        format_status = (REVIEW, "Confirm the 16 printed NIK digits on the original card.")
    elif encoded is None:
        format_status = (INCONSISTENT, "The NIK is not 16 digits or its encoded date is invalid.")
    else:
        format_status = (CONSISTENT, "The NIK has 16 digits and a plausible encoded date.")

    if encoded is None or birth is None:
        birth_status = (REVIEW, "A comparable NIK and printed birth date are required.")
    elif (encoded.day, encoded.month, encoded.year % 100) == (
        birth.day,
        birth.month,
        birth.year % 100,
    ):
        birth_status = (
            CONSISTENT,
            "The encoded date agrees with the printed day, month and year suffix.",
        )
    else:
        birth_status = (
            INCONSISTENT,
            "The date encoded in the NIK differs from the printed birth date.",
        )

    sex = _place_name(gender)
    if sex == "lakilaki":
        sex = "laki laki"
    if encoded is None or sex not in {"laki laki", "perempuan"}:
        sex_status = (REVIEW, "Confirm the NIK and the printed Jenis kelamin field on the card.")
    elif sex == recorded_sex:
        sex_status = (CONSISTENT, "The NIK encoding agrees with the printed Jenis kelamin field.")
    else:
        sex_status = (
            INCONSISTENT,
            "The NIK encoding differs from the printed Jenis kelamin field.",
        )
    return [
        ("NIK format", *format_status),
        ("NIK and birth date", *birth_status),
        ("NIK and recorded sex", *sex_status),
        (
            "NIK registry status",
            "Not checked",
            "Issued status requires authorized Dukcapil verification.",
        ),
    ]


def _place_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"[^\W_]+", value))


def _assess_address(values: Mapping[str, str]) -> tuple[str, str]:
    labels = {
        "province": "Provinsi",
        "city": "Kabupaten / Kota",
        "district": "Kecamatan",
        "village": "Kelurahan / Desa",
    }
    parts = {key: _place_name(values.get(key, "")) for key in labels}
    missing = [label for key, label in labels.items() if not parts[key]]
    if missing:
        return (REVIEW, f"Confirm the following on the original card: {', '.join(missing)}.")
    province, city, district, village = parts.values()
    province = province.removeprefix("provinsi ")
    city = city.removeprefix("kabupaten ").removeprefix("kab ")
    district = district.removeprefix("kecamatan ").removeprefix("kec ")
    if (province, city, district) != ("banten", "lebak", "sobang"):
        return (REVIEW, "This location is outside the Banten › Lebak › Sobang pilot reference.")
    village = village.removeprefix("desa ")
    if village in SOBANG_VILLAGES:
        return (
            CONSISTENT,
            "The village is listed under Sobang, Lebak, Banten (2025 Lebak Village Index).",
        )
    return (
        INCONSISTENT,
        "The village name was not found under Sobang in the 2025 Lebak Village Index. Verify its spelling and the district.",
    )
