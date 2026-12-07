"""Read labelled KTP-el fields and compare them without guessing missing values."""

import csv
import importlib.util
import io
import os
import re
import subprocess
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import cv2

from euroid_forensics.domain.ktp_intake import FIELDS, validate_fields
from euroid_forensics.image_processing.loading import decode_image

MATCH = "Match"
MISMATCH = "Mismatch"
UNCERTAIN = "Needs manual review"
NOT_CHECKED = "Not checked"

LABELS = (
    (r"NIK", "nik"),
    (r"Nama(?:\s+Lengkap)?", "name"),
    (r"Tempat\s*[/,]?\s*(?:Tgl\.?|Tanggal)\s+Lahir", "birth"),
    (r"Tempat\s+Lahir", "birth_place"),
    (r"(?:Tgl\.?|Tanggal)\s+Lahir", "birth_date"),
    (r"Jenis\s+Kelamin", "gender"),
    (r"Alamat", "address"),
    (r"Provinsi", "province"),
    (r"(?:Kabupaten\s*/\s*Kota|Kabupaten|Kota)", "city"),
    (r"Kecamatan", "district"),
    (
        r"(?:(?:Kelurahan|Kel\.?)\s*/\s*Desa|Desa\s*/\s*(?:Kelurahan|Kel\.?)|Kelurahan|Desa)",
        "village",
    ),
    (r"RT\s*/\s*RW", "district_codes"),
    (r"RT", "rt"),
    (r"RW", "rw"),
    (r"Tempat\s+Terbit", "issue_place"),
    (r"Tanggal\s+Terbit", "issue_date"),
    (r"Pekerjaan", "occupation"),
    (r"Status\s+Perkawinan", "marital_status"),
)
LINE_LABEL = re.compile(
    r"^(?:" + "|".join(f"(?P<{key}>{pattern})" for pattern, key in LABELS) + r")\b[\s:;=.-]*(.+)$",
    re.IGNORECASE,
)
DATE = r"[0-9]{1,2}\s*[-/.]\s*[0-9]{1,2}\s*[-/.]\s*[0-9]{4}"
TSV_COLUMNS = (
    "level",
    "page_num",
    "block_num",
    "par_num",
    "line_num",
    "word_num",
    "left",
    "top",
    "width",
    "height",
    "conf",
    "text",
)


def _canonical(key, value):
    if key == "nik":
        digits = re.sub(r"\s", "", value)
        return digits if re.fullmatch(r"[0-9]{16}", digits) else None
    if key in {"birth_date", "issue_date"}:
        date = re.sub(r"\s", "", value).replace("/", "-").replace(".", "-")
        try:
            return datetime.strptime(date, "%d-%m-%Y").date().isoformat()
        except ValueError:
            return None
    if key in {"rt", "rw"}:
        if re.fullmatch(r"[0-9]+", value):
            return value.lstrip("0") or "0"
        return "-" if value == "-" else None
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"\w+", value)) or ("-" if value.strip() == "-" else None)


def _split_value(key, value):
    if key == "birth":
        match = re.fullmatch(r"(.+?)[ ,]+(" + DATE + r")\s*", value)
        return dict(zip(("birth_place", "birth_date"), match.groups())) if match else {}
    if key == "district_codes":
        match = re.fullmatch(r"([0-9]+|-)\s*/\s*([0-9]+|-)", value)
        return dict(zip(("rt", "rw"), match.groups())) if match else {}
    if key == "rt" and (
        match := re.fullmatch(r"([0-9]+|-)\s+RW\s*[:;.]?\s*([0-9]+|-)", value, re.I)
    ):
        return dict(zip(("rt", "rw"), match.groups()))
    if key == "gender":
        value = re.split(r"\bGol\.?\s*Darah\b", value, maxsplit=1, flags=re.I)[0]
        value = value.rstrip(" :;.-")
        if _canonical(key, value) not in {"laki laki", "perempuan"}:
            return {}
    return {key: value}


def read_fields(tsv):
    lines = defaultdict(list)
    for row in csv.DictReader(
        io.StringIO(tsv), fieldnames=TSV_COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        word = (row.get("text") or "").strip()
        if row.get("level") != "5" or not word:
            continue
        try:
            conf = float(row["conf"])
        except (ValueError, TypeError, KeyError):
            continue
        line_id = tuple(row.get(key) for key in ("page_num", "block_num", "par_num", "line_num"))
        lines[line_id].append((word, conf))
    readings = defaultdict(list)
    for words in lines.values():
        line = " ".join(word for word, _ in words)
        match = LINE_LABEL.fullmatch(line)
        if not match:
            continue
        key = next(name for name, value in match.groupdict().items() if value)
        conf = min(score for word, score in words if any(char.isalnum() for char in word))
        for field, value in _split_value(key, match.group(match.re.groups).strip()).items():
            if len(value) <= 200 and _canonical(field, value) is not None:
                readings[field].append((value, conf))
    return readings


def compare_fields(fields, readings, *, engine=None, note=None):
    results = {}
    readable = {}
    for field in FIELDS:
        values = [(value, conf) for value, conf in readings.get(field.key, ()) if 0 <= conf <= 100]
        distinct = {_canonical(field.key, value) for value, _ in values}
        if len(distinct) == 1 and values:
            readable[field.key] = max(values, key=lambda item: item[1])
    recognizable = "nik" in readable and len(readable) >= 3
    for field in FIELDS:
        key = field.key
        entry = fields.get(key)
        if not isinstance(entry, dict):
            entry = {}
        expected_value = entry.get("value")
        candidate, conf = readable.get(key, (None, None))
        if entry.get("state") == "not supplied":
            status = NOT_CHECKED
        elif (
            not recognizable
            or conf is None
            or conf < (90 if key == "nik" else 85)
            or not isinstance(expected_value, str)
        ):
            status = UNCERTAIN
        else:
            inferred = _canonical(key, candidate)
            expected = _canonical(key, expected_value)
            status = MATCH if expected == inferred else MISMATCH
        results[key] = {"status": status, "value": candidate, "confidence": conf}
    return {"engine": engine, "note": note, "fields": results}


def _engine_tsv(png, model_dir, *, timeout=15):
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    result = subprocess.run(
        [str(executable), "-m", "euroid_forensics.ocr.tesseract_child", str(model_dir)],
        input=png,
        capture_output=True,
        timeout=timeout,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.stdout.decode("utf-8").split("\n", 1)


def assess_card(data, values, address_states):
    return assess_saved_card(data, validate_fields(values, address_states))


def assess_saved_card(data, fields):
    """Compare a saved photo with the submitted snapshot, including older forms."""
    model_dir = Path(os.environ.get("EUROID_TESSDATA") or Path(sys.prefix) / "tessdata")
    if (
        importlib.util.find_spec("tesserocr") is None
        or not (model_dir / "ind.traineddata").is_file()
    ):
        return compare_fields(
            fields, {}, note="Indonesian OCR is unavailable. Review the photo manually."
        )
    try:
        asset = decode_image(data, "ktp.jpg")
        gray = cv2.cvtColor(asset.bgr, cv2.COLOR_BGR2GRAY)
        ratio = 1800 / max(gray.shape)
        gray = cv2.resize(
            gray,
            None,
            fx=ratio,
            fy=ratio,
            interpolation=cv2.INTER_CUBIC if ratio > 1 else cv2.INTER_AREA,
        )
        ok, png = cv2.imencode(".png", gray)
        if not ok:
            raise ValueError
        engine, tsv = _engine_tsv(png.tobytes(), model_dir.resolve())
        return compare_fields(fields, read_fields(tsv), engine=f"{engine} · ind")
    except subprocess.TimeoutExpired:
        return compare_fields(fields, {}, note="OCR timed out. Review the photo manually.")
    except (subprocess.SubprocessError, OSError, ValueError, cv2.error, csv.Error):
        return compare_fields(fields, {}, note="OCR could not read this photo. Review it manually.")
