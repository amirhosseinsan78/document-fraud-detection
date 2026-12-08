"""Manual entry rules for the Indonesian KTP-el WNI pilot profile."""

import re
from dataclasses import dataclass
from datetime import date, datetime

PROFILE = "IDN/KTP-el WNI"
PROFILE_REVISION = "Permendagri 72/2022 • pilot v1"
OPTIONS = ("Laki-laki", "Perempuan")
ADDRESS_STATES = ("Not printed", "Unreadable")


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    required: bool = True
    address_status: bool = False


FIELDS = (
    Field("nik", "NIK"),
    Field("name", "Nama lengkap"),
    Field("birth_place", "Tempat lahir"),
    Field("birth_date", "Tanggal lahir"),
    Field("gender", "Jenis kelamin"),
    Field("address", "Alamat"),
    Field("province", "Provinsi", address_status=True),
    Field("city", "Kabupaten / Kota", address_status=True),
    Field("district", "Kecamatan", address_status=True),
    Field("village", "Kelurahan / Desa", address_status=True),
    Field("rt", "RT", address_status=True),
    Field("rw", "RW", address_status=True),
    Field("issue_place", "Tempat terbit", required=False),
    Field("issue_date", "Tanggal terbit", required=False),
    Field("occupation", "Pekerjaan", required=False),
    Field("marital_status", "Status perkawinan", required=False),
    Field("blood_type", "Gol. Darah", required=False),
    Field("religion", "Agama", required=False),
    Field("nationality", "Kewarganegaraan", required=False),
    Field("valid_until", "Berlaku Hingga", required=False),
)


class FieldError(ValueError):
    def __init__(self, field: Field, message: str):
        super().__init__(f"{field.label}: {message}")
        self.key = field.key


def validate_fields(values: dict[str, str], address_states: dict[str, str]) -> dict[str, dict]:
    fields = {}
    for field in FIELDS:
        state = address_states.get(field.key, "")
        if state:
            if state not in ADDRESS_STATES:
                raise FieldError(field, "Select a valid field status.")
            fields[field.key] = {"state": state, "value": None}
            continue
        value = values.get(field.key, "").strip()
        if not value:
            if field.required:
                raise FieldError(field, "Enter the value printed on the card.")
            fields[field.key] = {"state": "not supplied", "value": None}
            continue
        if len(value) > 200 or any(ord(char) < 32 for char in value):
            raise FieldError(field, "Enter up to 200 characters on one line.")
        if field.key == "nik" and not re.fullmatch(r"[0-9]{16}", value):
            raise FieldError(field, "Enter the 16 printed digits.")
        if field.key == "gender" and value not in OPTIONS:
            raise FieldError(field, "Choose the value printed on the card.")
        if field.key in {"birth_date", "issue_date"}:
            try:
                parsed = datetime.strptime(value, "%d-%m-%Y").date()
            except ValueError as exc:
                raise FieldError(field, "Use a valid date in DD-MM-YYYY format.") from exc
            if parsed > date.today():
                raise FieldError(field, "The date cannot be in the future.")
        fields[field.key] = {"state": "entered", "value": value}
    return fields
