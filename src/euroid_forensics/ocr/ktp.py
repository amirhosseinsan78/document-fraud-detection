"""Read labelled KTP-el fields and compare them without guessing missing values."""

import csv
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import cv2
import numpy as np

from euroid_forensics.document_validation.indonesia_regions import is_known_regency_or_city
from euroid_forensics.domain.ktp_intake import FIELDS, validate_fields
from euroid_forensics.image_processing.loading import decode_image
from euroid_forensics.image_processing.quality import assess_quality

MATCH = "Match"
MISMATCH = "Mismatch"
UNCERTAIN = "Needs manual review"
NOT_CHECKED = "Not checked"
OCR_ONLY = "Read by OCR only"
NO_COMPARABLE_SUBMITTED = "No comparable submitted value"
FORMAT_MATCH = "Match (format only)"
NO_VALUE = "No value detected"
MIN_FIELD_SCORE = 85
AMBIGUOUS_ADJACENT_VALUE = "Ambiguous adjacent value"

LABELS = (
    (r"NIK", "nik"),
    (r"Nama(?:\s+Lengkap)?", "name"),
    (r"Tempa[tu]\s*[/,]?\s*(?:Tgl\.?|Tanggal)\s*Lahir", "birth"),
    (r"Tempat\s+Lahir", "birth_place"),
    (r"(?:Tgl\.?|Tanggal)\s*Lahir", "birth_date"),
    (r"Jenis\s*Kelamin", "gender"),
    (r"Alamat", "address"),
    (r"Provinsi", "province"),
    (r"(?:Kabupaten\s*/\s*Kota|Kabupaten|Kota)", "city"),
    (r"Kecama[tl]an", "district"),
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
    (r"Status\s*Perkawinan", "marital_status"),
    (r"Gol\.?\s*Dara[hn]", "blood_type"),
    (r"Agama", "religion"),
    (r"Kewarganegaraan", "nationality"),
    (r"Berlaku\s*Hingga", "valid_until"),
)
LINE_LABEL = re.compile(
    r"^(?:"
    + "|".join(f"(?P<{key}>{pattern})" for pattern, key in LABELS)
    + r")(?:(?:\b)|(?<=PROVINSI)|(?<=KABUPATEN))[\s:;=.-]*(.+)$",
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
    if key == "valid_until" and re.sub(r"\s+", "", value).casefold() == "seumurhidup":
        return "seumur hidup"
    if key in {"birth_date", "issue_date", "valid_until"}:
        date = re.sub(r"\s", "", value).replace("/", "-").replace(".", "-")
        if key in {"issue_date", "valid_until"} and re.fullmatch(r"[0-9]{8}", date):
            date = f"{date[:2]}-{date[2:4]}-{date[4:]}"
        try:
            return datetime.strptime(date, "%d-%m-%Y").date().isoformat()
        except ValueError:
            return None
    if key in {"rt", "rw"}:
        if re.fullmatch(r"[0-9]+", value):
            return value.lstrip("0") or "0"
        return "-" if value == "-" else None
    value = unicodedata.normalize("NFKC", value).casefold()
    normalized = " ".join(re.findall(r"\w+", value))
    if key == "address":
        # Join letters separated by spaces/dots; preserve digits and other
        # punctuation so house numbers and numeric ranges cannot be conflated.
        return _address_format(value)
    if key == "nationality":
        return (
            normalized
            if normalized in {"wni", "wna", "warga negara indonesia", "warga negara asing"}
            else None
        )
    if key == "occupation":
        # A date appended by an adjacent column is not part of an occupation.
        if re.search(r"(?:" + DATE + r"|\b[0-9]{8}\b)", value):
            return None
        return re.sub(r"(?<=[^\W\d_])\s+(?=[^\W\d_])", "", value) or None
    if key == "blood_type":
        blood = re.sub(r"\s+", "", value).upper()
        return (
            blood
            if blood in {"A", "B", "AB", "O", "A+", "B+", "AB+", "O+", "A-", "B-", "AB-", "O-", "-"}
            else None
        )
    if key == "gender" and normalized == "lakilaki":
        return "laki laki"
    return normalized or ("-" if value.strip() == "-" else None)


def _address_format(value):
    value = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"(?<=[^\W\d_])[ .]+(?=[^\W\d_])", "", value) or None


def _split_value(key, value):
    if key == "birth":
        match = re.fullmatch(r"(.+?)[ ,.;]+(" + DATE + r")\s*", value)
        return dict(zip(("birth_place", "birth_date"), match.groups())) if match else {}
    if key == "district_codes":
        match = re.fullmatch(r"([0-9]+|-)\s*/\s*([0-9]+|-)", value)
        return dict(zip(("rt", "rw"), match.groups())) if match else {}
    if key == "rt" and (
        match := re.fullmatch(r"([0-9]+|-)\s+RW\s*[:;.]?\s*([0-9]+|-)", value, re.I)
    ):
        return dict(zip(("rt", "rw"), match.groups()))
    if key == "gender":
        value = re.split(r"\bGol\.?\s*Dara[hn]\b", value, maxsplit=1, flags=re.I)[0]
        value = value.rstrip(" :;.-")
        if _canonical(key, value) not in {"laki laki", "perempuan"}:
            return {}
    return {key: value}


def read_fields(tsv, *, evidence=None, engine="Tesseract", transform=None):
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
        box = None
        try:
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            sx, sy, ox, oy = transform or (1, 1, 0, 0)
            if w > 0 and h > 0:
                box = [x / sx + ox, y / sy + oy, (x + w) / sx + ox, (y + h) / sy + oy]
        except (ValueError, TypeError, KeyError):
            pass
        lines[line_id].append((word, conf, box))
    # Even without an original-image transform, local boxes can separate columns.
    # Never expose local coordinates as if they referred to the original photo.
    local_evidence = defaultdict(list) if evidence is not None and transform is None else evidence
    readings = _read_labelled_lines(lines.values(), evidence=local_evidence, engine=engine)
    if local_evidence is not evidence:
        for key, records in local_evidence.items():
            for record in records:
                record.pop("box", None)
                if record not in evidence[key]:
                    evidence[key].append(record)
    return readings


def _add_evidence(
    evidence, field, value, conf, engine, boxes=(), *, raw_confidence=None, assignment="Labelled"
):
    if evidence is None:
        return
    record = {
        "value": value,
        "confidence": conf if raw_confidence is None else raw_confidence,
        "engine": engine,
        "assignment": assignment,
        "decision_score": conf,
    }
    valid = [b for b in boxes if b is not None]
    if valid:
        record["box"] = [
            float(min(b[0] for b in valid)),
            float(min(b[1] for b in valid)),
            float(max(b[2] for b in valid)),
            float(max(b[3] for b in valid)),
        ]
    if record not in evidence[field]:
        evidence[field].append(record)


def _read_labelled_lines(lines, *, evidence=None, engine="OCR"):
    readings = defaultdict(list)
    for words in lines:
        for segment in _split_horizontal_line(words):
            _read_line(segment, readings, evidence, engine)
    return readings


def _split_horizontal_line(words):
    """Do not merge a completed labelled value with a distant text column.

    The first label-to-value gap is allowed. Once a value exists, a large
    horizontal gap starts a new independent segment. Coordinates are optional.
    """
    if not words or any(len(w) < 3 or w[2] is None for w in words):
        return [words]
    words = sorted(words, key=lambda w: w[2][0])
    heights = [w[2][3] - w[2][1] for w in words if w[2][3] > w[2][1]]
    if not heights:
        return [words]
    height = float(np.median(heights))
    groups, group = [], []
    for word in words:
        if group:
            previous_right = max(w[2][2] for w in group)
            gap = word[2][0] - previous_right
            prefix = " ".join(w[0] for w in group).strip(" |:;")
            match = LINE_LABEL.fullmatch(prefix)
            if match and match.group(match.re.groups).strip(" :;=.-") and gap > 3.5 * height:
                groups.append(group)
                group = []
        group.append(word)
    if group:
        groups.append(group)
    return groups


def _read_line(words, readings, evidence, engine):
    # Keep original tokens and source coordinates for evidence.
    if words:
        line = " ".join(word[0] for word in words)
        # A secondary blood-type label can share the gender row.
        blood = re.search(r"\bGol\.?\s*Dara[hn]\b", line, re.I)
        segments = [(0, len(line))]
        if blood and blood.start() > 0:
            segments = [(0, blood.start()), (blood.start(), len(line))]
        for begin, end in segments:
            segment = line[begin:end]
            if re.fullmatch(r"\s*Gol\.?\s*Dara[hn]\s*[:;.]?\s*", segment, re.I):
                label_boxes = []
                offset = 0
                for item in words:
                    if offset < end and offset + len(item[0]) > begin and len(item) > 2:
                        label_boxes.append(item[2])
                    offset += len(item[0]) + 1
                _add_evidence(
                    evidence,
                    "blood_type",
                    None,
                    None,
                    engine,
                    label_boxes,
                    assignment="Label detected; no value read",
                )
                continue
            match = LINE_LABEL.fullmatch(segment.strip(" |:;"))
            if not match:
                continue
            key = next(name for name, value in match.groupdict().items() if value)
            value_start = (
                begin + match.start(match.re.groups) + len(segment) - len(segment.lstrip(" |:;"))
            )
            offset = 0
            scores, boxes = [], []
            for item in words:
                word, score = item[:2]
                if (
                    offset < end
                    and offset + len(word) > value_start
                    and any(char.isalnum() for char in word)
                ):
                    scores.append(score)
                    if len(item) > 2 and item[2] is not None:
                        boxes.append(item[2])
                offset += len(word) + 1
            if not scores:
                continue
            conf = min(scores)
            for field, value in _split_value(key, match.group(match.re.groups).strip()).items():
                if len(value) <= 200 and _canonical(field, value) is not None:
                    readings[field].append((value, conf))
                    _add_evidence(evidence, field, value, conf, engine, boxes)
                elif len(value) <= 200:
                    _add_evidence(
                        evidence,
                        field,
                        value,
                        None,
                        engine,
                        boxes,
                        raw_confidence=conf,
                        assignment="Rejected candidate: invalid field format",
                    )


def _name_letters(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold())


def _space_boundaries(value):
    boundaries = set()
    count = 0
    for word in value.split()[:-1]:
        count += len(unicodedata.normalize("NFKC", word).casefold())
        boundaries.add(count)
    return boundaries


def _supported_spacing(values):
    """Choose only an observed spelling with all independently observed boundaries."""
    if not values or len({_name_letters(value) for value, _ in values}) != 1:
        return None
    boundaries = set().union(*(_space_boundaries(value) for value, _ in values))
    supported = [
        (value, score) for value, score in values if _space_boundaries(value) == boundaries
    ]
    return max(supported, key=lambda item: item[1], default=None)


def _spaced_name_candidate(values):
    """A spacing-only alternative is useful for review, never an exact match."""
    if len({_name_letters(value) for value, _ in values}) != 1:
        return None
    spaced = [(value, score) for value, score in values if len(value.split()) > 1]
    if len({_canonical("name", value) for value, _ in spaced}) != 1:
        return None
    if not any(len(value.split()) == 1 for value, _ in values):
        return None
    value, score = max(spaced, key=lambda item: item[1])
    return value, min(score, 84)


def compare_fields(fields, readings, *, engine=None, note=None, evidence=None):
    results = {}
    readable = {}
    spacing_review = set()
    for field in FIELDS:
        values = [(value, conf) for value, conf in readings.get(field.key, ()) if 0 <= conf <= 100]
        distinct = {_canonical(field.key, value) for value, _ in values}
        if len(distinct) == 1 and values:
            spaced = _supported_spacing(values) if field.key == "occupation" else None
            if (
                field.key == "occupation"
                and len({_name_letters(v) for v, _ in values}) == 1
                and spaced is None
            ):
                continue
            readable[field.key] = spaced or max(values, key=lambda item: item[1])
        elif field.key == "name" and values:
            candidate = _spaced_name_candidate(values)
            if candidate is not None:
                readable[field.key] = candidate
                spacing_review.add(field.key)
    recognizable = "nik" in readable and len(readable) >= 3
    for field in FIELDS:
        key = field.key
        entry = fields.get(key)
        if not isinstance(entry, dict):
            entry = {}
        expected_value = entry.get("value")
        candidate, conf = readable.get(key, (None, None))
        minimum_score = 90 if key == "nik" else MIN_FIELD_SCORE
        reliable = recognizable and conf is not None and conf >= minimum_score
        records = evidence.get(key, []) if evidence else []
        absent = entry.get("state") == "not supplied" or (not field.required and key not in fields)
        label_only = any(e.get("assignment") == "Label detected; no value read" for e in records)
        no_candidate = not readings.get(key) and all(
            e.get("assignment") == "Label detected; no value read" for e in records
        )
        if absent:
            status = OCR_ONLY if reliable else UNCERTAIN
            if recognizable and not field.required and no_candidate:
                status = NO_VALUE
        elif not reliable or not isinstance(expected_value, str):
            status = UNCERTAIN
        else:
            inferred = _canonical(key, candidate)
            expected = _canonical(key, expected_value)
            status = MATCH if expected is not None and expected == inferred else MISMATCH
            if key in {"address", "occupation"} and status == MATCH:
                left = unicodedata.normalize("NFKC", expected_value).casefold().strip()
                right = unicodedata.normalize("NFKC", candidate).casefold().strip()
                if left != right:
                    status = FORMAT_MATCH
        reason = None
        if status == UNCERTAIN:
            if candidate is None:
                reason = (
                    "Conflicting OCR readings"
                    if readings.get(key)
                    or any(e.get("assignment") == AMBIGUOUS_ADJACENT_VALUE for e in records)
                    else (
                        "Invalid field format; inspect OCR evidence"
                        if any(
                            e.get("assignment") == "Rejected candidate: invalid field format"
                            for e in records
                        )
                        else "No reliable value extracted"
                    )
                )
            elif not recognizable:
                reason = "Document structure could not be established"
            elif key in spacing_review:
                reason = "OCR readings disagree on name spacing; verify the original spelling"
            elif not reliable:
                reason = "Low recognition or field-assignment confidence"
            else:
                reason = NO_COMPARABLE_SUBMITTED
        elif status == NO_VALUE:
            reason = (
                "Optional field label found; no value read."
                if label_only
                else "No optional value to compare."
            )
        elif status == OCR_ONLY:
            reason = "Read independently; no submitted value to compare"
        elif status == FORMAT_MATCH:
            reason = "Formatting differs; normalized letters agree"
        elif status == MISMATCH:
            reason = "Normalized values differ"
        results[key] = {
            "status": status,
            "value": candidate,
            "confidence": conf,
            "reason": reason,
            "normalized": _canonical(key, candidate) if candidate is not None else None,
        }
        result = results[key]
        canonical = result["normalized"]
        supporting = [
            e
            for e in records
            if candidate is not None
            and isinstance(e.get("value"), str)
            and _canonical(key, e["value"]) == canonical
            and (
                key != "occupation" or _space_boundaries(e["value"]) == _space_boundaries(candidate)
            )
        ]
        scores = [
            e["confidence"] for e in supporting if isinstance(e.get("confidence"), (int, float))
        ]
        result["ocr_confidence"] = max(scores) if scores else None
        result["decision_score"] = conf
        if (
            candidate is not None
            and key in {"issue_date", "birth_date", "valid_until"}
            and canonical
        ):
            if canonical == "seumur hidup":
                result["display_value"] = "SEUMUR HIDUP"
            else:
                result["display_value"] = datetime.fromisoformat(canonical).strftime("%d-%m-%Y")
        if records:
            result["evidence"] = sorted(
                records,
                key=lambda e: (
                    e["confidence"] if isinstance(e.get("confidence"), (int, float)) else -1
                ),
                reverse=True,
            )[:8]
        if candidate is None:
            alternatives = sorted(readings.get(key, ()), key=lambda item: item[1], reverse=True)
            if alternatives:
                results[key]["candidates"] = [
                    {"value": value, "confidence": score}
                    for value, score in alternatives[:4]
                    if 0 <= score <= 100
                ]
    return {"engine": engine, "note": note, "fields": results}


def _engine_tsv(png, model_dir, *, timeout=15, psm=6):
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    result = subprocess.run(
        [str(executable), "-m", "euroid_forensics.ocr.tesseract_child", str(model_dir), str(psm)],
        input=png,
        capture_output=True,
        timeout=timeout,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.stdout.decode("utf-8").split("\n", 1)


def read_rapid_fields(boxes, *, evidence=None, offset=(0, 0)):
    """Join independent OCR boxes on the same visual row, never using form values."""
    items = []
    for entry in boxes:
        try:
            points = np.asarray(entry["box"], dtype=float)
            value, score = entry["text"].strip(), float(entry["confidence"])
            if points.shape != (4, 2) or not np.isfinite(points).all():
                continue
            if not value or not 0 <= score <= 100:
                continue
            left, top = points.min(axis=0)
            right, bottom = points.max(axis=0)
            if right <= left or bottom <= top:
                continue
            ox, oy = offset
            rect = [left + ox, top + oy, right + ox, bottom + oy]
            items.append((left, (top + bottom) / 2, bottom - top, value, score, rect))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    rows = []
    for item in sorted(items, key=lambda i: i[1]):
        _, y, height, _, _, _ = item
        row = next(
            (
                r
                for r in rows
                if abs(y - np.median([i[1] for i in r]))
                <= 0.55 * min(height, np.median([i[2] for i in r]))
            ),
            None,
        )
        if row is None:
            rows.append([item])
        else:
            row.append(item)

    def parse_rows(reserved=()):
        return [
            [
                (i[3], i[4], i[5])
                for i in sorted(row, key=lambda i: i[0])
                if tuple(i[5]) not in reserved
            ]
            for row in rows
        ]

    # First identify a distinct unlabelled place/date pair independently.
    # The selected source boxes are reserved before assigning labelled values.
    preliminary = _read_labelled_lines(parse_rows(), engine="RapidOCR")
    reserved = set()
    pair_evidence = defaultdict(list)
    pair = _unlabelled_issue_pair(items, preliminary, evidence=pair_evidence, reserved=reserved)
    readings = _read_labelled_lines(parse_rows(reserved), evidence=evidence, engine="RapidOCR")
    _read_validity_boxes([i for i in items if tuple(i[5]) not in reserved], readings, evidence)
    for key, candidates in pair.items():
        if not readings.get(key):
            readings[key].extend(candidates)
            if evidence is not None:
                evidence[key].extend(pair_evidence[key])
    return readings


def _read_validity_boxes(items, readings, evidence):
    """Associate a unique valid value with a visible validity label on the same row."""
    label_pattern = re.compile(r"Berlaku\s*Hingga\s*[:;.]?", re.I)
    for label in items:
        if not label_pattern.fullmatch(label[3]):
            continue
        x, y, h, _, _, bounds = label
        candidates = []
        for item in items:
            ix, iy, ih, value, score, rect = item
            if item is label or ix < x or abs(iy - y) > 0.85 * max(h, ih):
                continue
            gap = rect[0] - bounds[2]
            if gap < -0.3 * h or gap > 16 * h:
                continue
            canonical = _canonical("valid_until", value)
            if canonical is not None:
                candidates.append(item)
        # Prefer no reading to ambiguous associations. Do not use submitted values.
        if len(candidates) == 1:
            _, _, _, value, score, rect = candidates[0]
            if (value, score) not in readings["valid_until"]:
                readings["valid_until"].append((value, score))
            _add_evidence(
                evidence,
                "valid_until",
                value,
                score,
                "RapidOCR",
                [rect],
                assignment="Adjacent labelled value",
            )
        elif len(candidates) > 1 and not readings.get("valid_until"):
            for _, _, _, value, score, rect in candidates:
                _add_evidence(
                    evidence,
                    "valid_until",
                    value,
                    None,
                    "RapidOCR",
                    [rect],
                    raw_confidence=score,
                    assignment=AMBIGUOUS_ADJACENT_VALUE,
                )


def _unlabelled_issue_pair(items, readings, *, evidence=None, reserved=None):
    """Read a distinct lower-right place/date pair and corroborate its assignment.

    No submitted value or inferred location is used. Ambiguous layouts are ignored.
    """
    if not items or not all(readings.get(key) for key in ("nik", "name", "birth_date")):
        return {}
    anchors = [i for i in items if re.match(r"^(Pekerjaan|Status\s*Perkawinan)", i[3], re.I)]
    if not anchors:
        return {}
    x_min, x_max = min(i[0] for i in items), max(i[0] for i in items)
    if x_max <= x_min:
        return {}
    bottom = min(i[1] for i in anchors)
    right = x_min + 0.72 * (x_max - x_min)
    pairs = []
    for x, y, h, text, score, rect in items:
        if x < right or y <= bottom or not re.fullmatch(r"(?:" + DATE + r"|[0-9]{8})", text):
            continue
        if _canonical("issue_date", text) is None:
            continue
        places = [
            i
            for i in items
            if i[0] >= right
            and abs((i[5][0] + i[5][2] - rect[0] - rect[2]) / 2) <= 3 * max(h, i[2])
            and 0.4 * h <= y - i[1] <= 5 * max(h, i[2])
            and re.fullmatch(r"[^\W\d_]+(?:[ .'-][^\W\d_]+)*", i[3])
        ]
        if len(places) == 1:
            place = places[0]
            pairs.append((place, (text, score, rect)))
    if len(pairs) != 1:
        return {}
    place, (date_text, date_score, date_rect) = pairs[0]
    if reserved is not None:
        reserved.update((tuple(place[5]), tuple(date_rect)))
    confidence = min(place[4], date_score)
    birth_readings = readings["birth_date"]
    birth_dates = {_canonical("birth_date", value) for value, _ in birth_readings}
    birth_date = next(iter(birth_dates)) if len(birth_dates) == 1 else None
    issue_date = _canonical("issue_date", date_text)
    issue_fields = (
        ("issue_place", place[3], place[4], place[5]),
        ("issue_date", date_text, date_score, date_rect),
    )
    agrees_with_labels = all(
        _canonical(key, labelled) == _canonical(key, value)
        for key, value, _, _ in issue_fields
        for labelled, _ in readings.get(key, ())
    )
    validity_dates = {
        _canonical("valid_until", value) for value, _ in readings.get("valid_until", ())
    }
    assignment = "Unlabelled layout candidate"
    if (
        confidence >= MIN_FIELD_SCORE
        and agrees_with_labels
        and max(score for _, score in birth_readings) >= MIN_FIELD_SCORE
        and birth_date is not None
        and issue_date is not None
        and issue_date not in validity_dates
        and birth_date <= issue_date <= date.today().isoformat()
        and is_known_regency_or_city(place[3])
    ):
        assignment = "Issue pair supported by the place reference and date chronology"
    else:
        confidence = min(confidence, MIN_FIELD_SCORE - 1)
    for key, value, raw_score, rect in issue_fields:
        _add_evidence(
            evidence,
            key,
            value,
            confidence,
            "RapidOCR",
            [rect],
            raw_confidence=raw_score,
            assignment=assignment,
        )
    return {"issue_place": [(place[3], confidence)], "issue_date": [(date_text, confidence)]}


def _rapid_python():
    override = os.environ.get("EUROID_RAPIDOCR_PYTHON")
    if override:
        return Path(override)
    return (
        Path(sys.prefix) / "rapidocr" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )


def _rapid_fields(source, *, evidence=None, offset=(0, 0)):
    executable = _rapid_python()
    if not executable.is_file():
        return {}
    ok, png = cv2.imencode(".png", source)
    if not ok:
        return {}
    result = subprocess.run(
        [str(executable), str(Path(__file__).with_name("rapidocr_child.py"))],
        input=png.tobytes(),
        capture_output=True,
        timeout=25,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    readings = defaultdict(list)
    for boxes in json.loads(result.stdout.decode("utf-8")):
        for key, candidates in read_rapid_fields(boxes, evidence=evidence, offset=offset).items():
            readings[key].extend(candidates)
    return readings


def assess_card(data, values, address_states):
    return assess_saved_card(data, validate_fields(values, address_states))


def _crop_line_reading(tsv, key, reference):
    """Use actual word boxes; never manufacture a spelling or word boundary."""
    lines = defaultdict(list)
    for row in csv.DictReader(
        io.StringIO(tsv), fieldnames=TSV_COLUMNS, delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        if row.get("level") != "5":
            continue
        try:
            word = (row.get("text") or "").strip()
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            score = float(row["conf"])
        except (KeyError, TypeError, ValueError):
            continue
        if word and w > 0 and h > 0 and 0 <= score <= 100:
            line = tuple(row.get(k) for k in ("block_num", "par_num", "line_num"))
            lines[line].append((word, score, [x, y, x + w, y + h]))
    candidates = []
    for words in lines.values():
        words.sort(key=lambda item: item[2][0])
        text = " ".join(item[0] for item in words)
        match = LINE_LABEL.fullmatch(text.strip(" |:;"))
        if match:
            label_key = next(name for name, value in match.groupdict().items() if value)
            if label_key != key:
                continue
            text = match.group(match.re.groups).strip()
        # All non-space characters must match the original independent OCR.
        if _name_letters(text) != _name_letters(reference) or not _space_boundaries(text):
            continue
        if not _space_boundaries(reference) <= _space_boundaries(text):
            continue
        score = min(item[1] for item in words)
        # A lower-confidence spacing suggestion is allowed only when every
        # non-space character agrees. Normal comparison thresholds still apply.
        if score >= 70:
            candidates.append((text, score))
    if len(candidates) != 1:
        return None
    return candidates[0]


def _refine_word_spacing(image, readings, evidence, model_dir):
    """Reread bounded original-image text crops at higher resolution."""
    height, width = image.shape[:2]
    for key in ("name", "occupation"):
        existing = readings.get(key, ())
        if not existing or len({_name_letters(value) for value, _ in existing}) != 1:
            continue
        reference = max(existing, key=lambda item: item[1])[0]
        records = [
            record
            for record in evidence.get(key, ())
            if isinstance(record.get("value"), str)
            and _name_letters(record["value"]) == _name_letters(reference)
            and isinstance(record.get("box"), list)
            and len(record["box"]) == 4
            and isinstance(record.get("confidence"), (int, float))
        ]
        if not records:
            continue
        record = max(records, key=lambda item: item["confidence"])
        x0, y0, x1, y1 = record["box"]
        if not np.isfinite([x0, y0, x1, y1]).all():
            continue
        line_height = y1 - y0
        if line_height < 5 or x1 - x0 < line_height or line_height > 0.15 * height:
            continue
        pad = max(2, line_height * 0.16)
        left, top = max(0, int(np.floor(x0 - pad))), max(0, int(np.floor(y0 - pad)))
        right, bottom = min(width, int(np.ceil(x1 + pad))), min(height, int(np.ceil(y1 + pad)))
        if right <= left or bottom <= top:
            continue
        crop = image[top:bottom, left:right]
        native_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        gray = native_gray
        scale = min(5.0, 1800 / max(gray.shape), max(1.0, 70 / gray.shape[0]))
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        # Keep two independent image preparations; neither is corrected by a dictionary.
        contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(gray)
        # For patterned backgrounds, retry a color-channel / illumination
        # normalized crop only if neither initial pass adds a word boundary.
        blue = cv2.resize(
            crop[:, :, 0], (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_CUBIC
        )
        sigma = max(3.0, gray.shape[0] / 5)
        background = cv2.GaussianBlur(blue, (0, 0), sigma)
        normalized = cv2.divide(blue, np.maximum(background, 1), scale=230)
        threshold = cv2.threshold(normalized, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
        found_boundary = False
        for index, variant in enumerate((gray, contrast, native_gray, normalized, threshold)):
            if index >= 2 and (found_boundary or key != "name"):
                break
            padded = cv2.copyMakeBorder(variant, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
            ok, png = cv2.imencode(".png", padded)
            if not ok:
                continue
            try:
                engine, tsv = _engine_tsv(png.tobytes(), model_dir, timeout=6, psm=7)
                candidate = _crop_line_reading(tsv, key, reference)
            except (subprocess.SubprocessError, OSError, ValueError, csv.Error):
                continue
            if candidate is None:
                continue
            value, score = candidate
            found_boundary |= _space_boundaries(value) > _space_boundaries(reference)
            if candidate not in readings[key]:
                readings[key].append(candidate)
            _add_evidence(
                evidence,
                key,
                value,
                score,
                engine,
                [[left, top, right, bottom]],
                assignment="Localized word segmentation",
            )


def assess_saved_card(data, fields, *, region=None, use_rapid=False, progress=None):
    """Compare a saved photo; progress reports completed stages, not elapsed time."""
    report = progress if progress is not None else lambda percent, stage: None
    report(5, "Checking OCR engines…")
    model_dir = Path(os.environ.get("EUROID_TESSDATA") or Path(sys.prefix) / "tessdata")
    tesseract_ready = (
        importlib.util.find_spec("tesserocr") is not None
        and (model_dir / "ind.traineddata").is_file()
    )
    rapid_ready = use_rapid and _rapid_python().is_file()
    if not tesseract_ready and not rapid_ready:
        return compare_fields(
            fields, {}, note="Indonesian OCR is unavailable. Review the photo manually."
        )
    try:
        report(10, "Loading and preparing document image…")
        asset = decode_image(data, "ktp.jpg")
        offset = (0, 0)
        boundary = ()
        if region is not None:
            region.validate(asset.width, asset.height)
            source = asset.bgr[
                region.y : region.y + region.height, region.x : region.x + region.width
            ]
            preparation = "Selected area"
            offset = (region.x, region.y)
        else:
            boundary = assess_quality(asset)[1]
            source = _rectify_card(asset.bgr, boundary) if boundary else asset.bgr
            preparation = "Automatic card crop" if boundary else "Full photo"
        readings = defaultdict(list)
        evidence = defaultdict(list)
        engine = None
        # RapidOCR detects separate text boxes on patterned or cluttered photos.
        # Prefer it in admin review; fall back to Tesseract when coverage is weak.
        report(20, "Image prepared · locating and reading text…")
        if rapid_ready:
            try:
                for key, candidates in _rapid_fields(
                    asset.bgr if boundary else source, evidence=evidence, offset=offset
                ).items():
                    readings[key].extend(candidates)
                if readings:
                    engine = "RapidOCR PP-OCRv6 · ONNX"
            except (subprocess.SubprocessError, OSError, ValueError):
                pass
        report(55, "Primary OCR stage finished · checking field coverage…")
        rapid_coverage = _strong_readings(readings)
        missing_optional = {
            field.key for field in FIELDS if not field.required and not readings.get(field.key)
        }
        single_token_names = [
            value for value, _ in readings.get("name", ()) if len(value.split()) == 1
        ]
        name_spacing_check = bool(single_token_names) and not any(
            len(value.split()) > 1 for value, _ in readings.get("name", ())
        )
        if tesseract_ready and (rapid_coverage < 8 or missing_optional or name_spacing_check):
            images = _ocr_images(source)
        else:
            images = ()
        for index, (image, psm) in enumerate(images):
            report(55 + min(index, 3) * 8, f"Secondary OCR · pass {index + 1} of up to 4…")
            ok, png = cv2.imencode(".png", image)
            if not ok:
                continue
            try:
                tess_engine, tsv = _engine_tsv(png.tobytes(), model_dir.resolve(), psm=psm)
                if not engine:
                    engine = f"{tess_engine} · ind"
                elif engine.startswith("RapidOCR") and "tesseract" not in engine.lower():
                    engine += f" + {tess_engine} · ind"
                transform = (
                    None
                    if boundary
                    else (
                        image.shape[1] / source.shape[1],
                        image.shape[0] / source.shape[0],
                        *offset,
                    )
                )
                tess_evidence = defaultdict(list)
                tess_readings = read_fields(tsv, evidence=tess_evidence, transform=transform)
                for key in tess_readings.keys() | tess_evidence.keys():
                    if rapid_coverage < 8 or key in missing_optional:
                        readings[key].extend(tess_readings.get(key, ()))
                        evidence[key].extend(tess_evidence[key])
                    elif key == "name" and name_spacing_check:
                        spaced = [
                            (value, score)
                            for value, score in tess_readings.get(key, ())
                            if len(value.split()) > 1
                            and any(
                                _name_letters(value) == _name_letters(raw)
                                for raw in single_token_names
                            )
                        ]
                        readings[key].extend(spaced)
                        evidence[key].extend(
                            e
                            for e in tess_evidence[key]
                            if any(e.get("value") == value for value, _ in spaced)
                        )
                if name_spacing_check and any(
                    len(value.split()) > 1 for value, _ in readings.get("name", ())
                ):
                    name_spacing_check = False
                if (
                    rapid_coverage >= 8
                    and not name_spacing_check
                    and all(readings.get(key) for key in missing_optional)
                ):
                    break
            except (subprocess.TimeoutExpired, subprocess.SubprocessError, OSError, ValueError):
                continue
            # A complete, confidently readable document needs no additional passes.
            # Do not use submitted values to choose an OCR pass.
            if _strong_readings(readings) >= len(FIELDS):
                break
        report(87, "Checking word boundaries in text regions…")
        if engine is not None and tesseract_ready and use_rapid:
            _refine_word_spacing(asset.bgr, readings, evidence, model_dir.resolve())
        report(92, "OCR passes finished · assembling field results…")
        if engine is None:
            return compare_fields(fields, {}, note="OCR failed or timed out. Review manually.")
        # If OCR passes disagree, compare_fields leaves the field for human review.
        result = compare_fields(fields, readings, engine=engine, evidence=evidence)
        checks = result["fields"].values()
        counts = [
            sum(c["status"] == status for c in checks)
            for status in (
                MATCH,
                FORMAT_MATCH,
                MISMATCH,
                UNCERTAIN,
                OCR_ONLY,
                NOT_CHECKED,
                NO_VALUE,
            )
        ]
        result["note"] = (
            f"{preparation} · {counts[0]} matched · {counts[1]} format only · "
            f"{counts[2]} different · {counts[3]} for manual review · "
            f"{counts[4]} OCR only · {counts[5]} not checked · {counts[6]} no value detected"
        )
        if not readings:
            result["note"] += (
                " · No labelled text recognized; select the card area or request a clearer photo."
            )
        report(95, "Field results ready…")
        return result
    except (OSError, ValueError, cv2.error, csv.Error):
        return compare_fields(fields, {}, note="OCR could not read this photo. Review it manually.")


def _strong_readings(readings):
    return sum(
        len({_canonical(key, value) for value, _ in candidates}) == 1
        and max(conf for _, conf in candidates) >= (90 if key == "nik" else 85)
        for key, candidates in readings.items()
        if candidates
    )


def _rectify_card(image, boundary):
    points = np.asarray(boundary, dtype=np.float32)
    # Sort cyclically, then rotate to top-left; preserve original pixels outside OCR.
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    points = points[np.argsort(angles)]
    points = np.roll(points, -int(np.argmin(points.sum(axis=1))), axis=0)
    tl, tr, br, bl = points
    width = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
    height = int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
    if min(width, height) < 32:
        return image
    target = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
    matrix = cv2.getPerspectiveTransform(points, target)
    result = cv2.warpPerspective(image, matrix, (width, height))
    return cv2.rotate(result, cv2.ROTATE_90_CLOCKWISE) if height > width else result


def _ocr_images(source):
    # Retain fine print; cap the longest side rather than downscaling every image to 1800.
    ratio = min(2.5, 2400 / max(source.shape[:2]))
    resized = cv2.resize(
        source,
        None,
        fx=ratio,
        fy=ratio,
        interpolation=cv2.INTER_CUBIC if ratio > 1 else cv2.INTER_AREA,
    )
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    yield gray, 6
    # A blue channel can suppress blue security backgrounds without altering stored evidence.
