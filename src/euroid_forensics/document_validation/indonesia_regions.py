"""Resolve Indonesian administrative addresses against a bundled read-only reference."""

import re
import sqlite3
import unicodedata
from collections.abc import Mapping
from contextlib import closing
from importlib.resources import as_file, files

REFERENCE_VERSION = "Kemendagri 2025 · wilayah d68e8d5"
REFERENCE_FILE = "indonesia-admin-2025.sqlite3"
ADDRESS_LEVELS = (
    ("province", "Provinsi"),
    ("city", "Kabupaten / Kota"),
    ("district", "Kecamatan"),
    ("village", "Kelurahan / Desa"),
)
PROVINCE_ALIASES = {
    "dki jakarta": "daerah khusus ibukota jakarta",
    "d k i jakarta": "daerah khusus ibukota jakarta",
    "di yogyakarta": "daerah istimewa yogyakarta",
    "d i yogyakarta": "daerah istimewa yogyakarta",
    "diy": "daerah istimewa yogyakarta",
    "kep riau": "kepulauan riau",
    "kep bangka belitung": "kepulauan bangka belitung",
}
LEVEL_PREFIXES = {
    1: (("provinsi", ""), ("propinsi", ""), ("prov", "")),
    2: (
        ("kabupaten administrasi", "kabupaten"),
        ("kabupaten administratif", "kabupaten"),
        ("kab adm", "kabupaten"),
        ("kabupaten", "kabupaten"),
        ("kab", "kabupaten"),
        ("kota administrasi", "kota"),
        ("kota administratif", "kota"),
        ("kota adm", "kota"),
        ("kotamadya", "kota"),
        ("kota", "kota"),
    ),
    3: (("kecamatan", ""), ("kec", ""), ("distrik", "")),
    4: (("kelurahan", "kelurahan"), ("kel", "kelurahan"), ("desa adat", "desa"), ("desa", "desa")),
}


def region_label(level: int, value: str) -> tuple[str, str]:
    """Normalize spelling presentation and preserve any explicit administrative type."""
    name = " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))
    kind = ""
    for prefix, category in LEVEL_PREFIXES[level]:
        if name.startswith(prefix + " "):
            name, kind = name[len(prefix) + 1 :], category
            break
    if level == 1:
        name = PROVINCE_ALIASES.get(name, name)
    return name, kind


def assess_administrative_address(values: Mapping[str, str]) -> tuple[str, str]:
    parts = [
        region_label(level, values.get(key, "")) for level, (key, _) in enumerate(ADDRESS_LEVELS, 1)
    ]
    missing = [
        label for (name, _), (_, label) in zip(parts, ADDRESS_LEVELS, strict=True) if not name
    ]
    if missing:
        return (
            "Needs manual review",
            f"Confirm the following on the original card: {', '.join(missing)}.",
        )

    reference = files("euroid_forensics").joinpath("assets", "indonesia_regions", REFERENCE_FILE)
    try:
        with as_file(reference) as file_path:
            with closing(
                sqlite3.connect(f"{file_path.as_uri()}?mode=ro&immutable=1", uri=True)
            ) as db:
                return _resolve_path(db, parts)
    except (OSError, sqlite3.Error):
        return (
            "Needs manual review",
            "The bundled Indonesian administrative reference could not be opened.",
        )


def _resolve_path(db: sqlite3.Connection, parts: list[tuple[str, str]]) -> tuple[str, str]:
    paths: dict[str, tuple[str, ...]] = {"": ()}
    for level, ((key, kind), (_, label)) in enumerate(zip(parts, ADDRESS_LEVELS, strict=True), 1):
        entries = db.execute(
            "SELECT code, parent, name, kind FROM region WHERE level = ? AND name_key = ?",
            (level, key),
        ).fetchall()
        if not entries:
            return (
                "Needs manual review",
                f"{label} was not found in the {REFERENCE_VERSION} reference. Verify spelling or a historical name.",
            )
        local = [entry for entry in entries if entry[1] in paths]
        if not local:
            return (
                "Inconsistent",
                f"{label} is listed under a different parent than the preceding address levels ({REFERENCE_VERSION}).",
            )
        paths = {
            code: (*paths[parent], name)
            for code, parent, name, category in local
            if not kind or kind == category
        }
        if not paths:
            return (
                "Inconsistent",
                f"{label} is listed under a different administrative type ({REFERENCE_VERSION}).",
            )
    if len(paths) > 1:
        return (
            "Needs manual review",
            f"Multiple address paths match in the {REFERENCE_VERSION} reference.",
        )
    path = " › ".join(next(iter(paths.values())))
    return "Consistent", f"{path} · {REFERENCE_VERSION}."
