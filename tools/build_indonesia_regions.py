"""Build the bundled lookup from the pinned cahyadsn/wilayah SQL text."""

import argparse
import hashlib
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from euroid_forensics.document_validation.indonesia_regions import REFERENCE_FILE, region_label

SOURCE_SHA256 = "c4c3396d9380d4edee072af1d9dff83573b574d7cd00a6562cf82e200e954031"
EXPECTED_COUNTS = {1: 38, 2: 514, 3: 7285, 4: 83762}
ROW = re.compile(r"^\('([0-9]{2}(?:\.[0-9]{2}){0,2}(?:\.[0-9]{4})?)','((?:[^']|'')*)'\)[,;]$")
DESTINATION = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "euroid_forensics"
    / "assets"
    / "indonesia_regions"
    / REFERENCE_FILE
)


def read_rows(source: Path):
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError("The source does not match the pinned wilayah.sql SHA-256.")
    records = []
    for line in raw.decode("utf-8-sig").splitlines():
        if not line.startswith("('"):
            continue
        match = ROW.fullmatch(line)
        if match is None:
            raise ValueError("An administrative row could not be parsed.")
        code, name = match.groups()
        name = name.replace("''", "'")
        level = code.count(".") + 1
        parent, _, local_code = code.rpartition(".")
        name_key, kind = region_label(level, name)
        if level == 4:
            kind = "kelurahan" if local_code.startswith("1") else "desa"
        records.append((code, parent, level, name, name_key, kind))

    codes = {code for code, *_ in records}
    if len(codes) != len(records) or any(
        (parent and parent not in codes) or not name_key for _, parent, _, _, name_key, _ in records
    ):
        raise ValueError("Duplicate codes, missing parents, or empty region names found.")
    if Counter(row[2] for row in records) != EXPECTED_COUNTS:
        raise ValueError("The snapshot does not have the expected coverage at all four levels.")
    return records


def build(source: Path, destination: Path) -> None:
    rows = read_rows(source)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            """CREATE TABLE region (
                code TEXT PRIMARY KEY, parent TEXT NOT NULL, level INTEGER NOT NULL,
                name TEXT NOT NULL, name_key TEXT NOT NULL, kind TEXT NOT NULL
            ) WITHOUT ROWID"""
        )
        with db:
            db.executemany("INSERT INTO region VALUES (?, ?, ?, ?, ?, ?)", rows)
            db.execute("CREATE INDEX region_lookup ON region(level, name_key)")
            db.execute("PRAGMA user_version = 1")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(db.serialize())
    print(f"{len(rows):,} administrative regions written to {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, default=DESTINATION)
    arguments = parser.parse_args()
    build(arguments.source, arguments.output)
