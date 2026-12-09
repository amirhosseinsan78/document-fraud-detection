"""Local, labelled research benchmark. Never installs an operational risk profile."""

import csv
import hashlib
import io
import math
import os
import re
from pathlib import Path

from PIL import Image

from euroid_forensics.fraud_detection.classical import (
    TOOLS,
    VERSION,
    inspect_classical,
    validated_rows,
)
from euroid_forensics.fraud_detection.model_runner import MODELS, run_models
from euroid_forensics.image_processing.loading import decode_image, read_image_bytes
from euroid_forensics.services import check_cancelled

MAX_SAMPLES = 200
MAX_BYTES = 30_000_000
SCOPE = "FantasyID research"
MANIFEST_FIELDS = ("path", "group", "label")
SCORE_FIELDS = (
    "group_sha256",
    "source_sha256",
    "scope",
    "label",
    "status",
    *MODELS,
    *(name + "_sha256" for name in MODELS),
    *(name + "_status" for name in MODELS),
    *(name + "_seconds" for name in MODELS),
)


def read_manifest(root, manifest):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Select an extracted dataset directory.")
    manifest = Path(manifest)
    if manifest.stat().st_size > 1_000_000:
        raise ValueError("Manifest too large.")
    with manifest.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames or []
        if not set(MANIFEST_FIELDS) <= set(columns):
            raise ValueError("Manifest must contain path, group, label columns.")
        if len(columns) != len(set(columns)):
            raise ValueError("Manifest column names must be unique.")
        rows = []
        for row in reader:
            if None in row or any(row[column] is None for column in columns):
                raise ValueError(
                    f"Manifest row ending at line {reader.line_num} must match the header columns."
                )
            rows.append(row)
            if len(rows) > MAX_SAMPLES:
                raise ValueError("Use 2 to 200 independently labelled samples per pilot.")
    if not 2 <= len(rows) <= MAX_SAMPLES:
        raise ValueError("Use 2 to 200 independently labelled samples per pilot.")
    records, groups, paths = [], set(), set()
    for row in rows:
        relative = Path(row["path"])
        group = row["group"].strip()
        if relative.is_absolute() or relative.drive or ".." in relative.parts or not group:
            raise ValueError("Manifest requires safe relative paths and nonempty groups.")
        path = (root / relative).resolve(strict=True)
        if (
            not path.is_relative_to(root)
            or not path.is_file()
            or path.suffix.lower() not in {".png", ".jpg", ".jpeg"}
        ):
            raise ValueError("Manifest image must be inside the selected dataset.")
        if group in groups or path in paths:
            raise ValueError("Use only one image per independent group and path.")
        if row["label"] not in {"0", "1"}:
            raise ValueError("Ground truth label must be 0 (unaltered) or 1 (altered).")
        records.append((path, hashlib.sha256(group.encode()).hexdigest(), int(row["label"])))
        groups.add(group)
        paths.add(path)
    if {row[2] for row in records} != {0, 1}:
        raise ValueError("Both ground truth classes are required.")
    return records


def _valid_result(result, source):
    score = result.get("score")
    digest = result.get("checkpoint_sha256")
    return (
        result.get("status") == "Experimental result"
        and result.get("source_sha256") == source
        and isinstance(score, (int, float))
        and not isinstance(score, bool)
        and math.isfinite(score)
        and 0 <= score <= 1
        and isinstance(digest, str)
        and re.fullmatch("[0-9a-f]{64}", digest)
    )


def require_benchmark_auc():
    """Load the optional ROC-AUC implementation before starting a benchmark."""
    try:
        from sklearn.metrics import roc_auc_score
    except (ImportError, OSError) as exc:
        raise ValueError(
            "Dataset Lab requires the calibration extra (scikit-learn). "
            "From the project folder, install it in the app environment with "
            'uv pip install --python .venv/Scripts/python.exe -e ".[calibration]" '
            "and restart the app."
        ) from exc
    return roc_auc_score


def benchmark(records, output, cancel, progress, pause, *, runner=run_models):
    """Append completed score rows to a new local CSV; cancellation retains completed rows."""
    roc_auc_score = require_benchmark_auc()
    seen = set()
    with Path(output).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=SCORE_FIELDS)
        writer.writeheader()
        stream.flush()
        rows = []
        for i, (path, group, label) in enumerate(records):
            check_cancelled(cancel)
            while pause.is_set():
                check_cancelled(cancel)
                progress(int(i * 100 / len(records)), "Paused between images")
                cancel.wait(0.2)
            with path.open("rb") as source_file:
                data = source_file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("Dataset image exceeds file size limit.")
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen:
                raise ValueError("Duplicate image bytes; revise the independent sample manifest.")
            seen.add(digest)
            row = {
                "group_sha256": group,
                "source_sha256": digest,
                "scope": SCOPE,
                "label": label,
                "status": "Incomplete",
            }
            try:
                with Image.open(io.BytesIO(data)) as image:
                    if image.format not in {"JPEG", "PNG"}:
                        raise ValueError("Unsupported benchmark image.")
                results = runner(
                    data,
                    digest,
                    cancel=cancel,
                    pause=pause,
                    active_timeout=1200,
                    cpu_threads=max(1, (os.cpu_count() or 1) * 2 // 3),
                    progress=lambda _p, stage: progress(
                        int(i * 100 / len(records)), f"{i + 1}/{len(records)} · {stage}"
                    ),
                )
                check_cancelled(cancel)
                for name in MODELS:
                    matching = [r for r in results if r.get("model") == name]
                    if len(matching) == 1:
                        result = matching[0]
                        row[name + "_status"] = result.get("status", "Unknown")
                        elapsed = result.get("elapsed_seconds")
                        if (
                            isinstance(elapsed, (int, float))
                            and math.isfinite(elapsed)
                            and elapsed >= 0
                        ):
                            row[name + "_seconds"] = elapsed
                        if not _valid_result(result, digest):
                            detail = result.get("detail", "")
                            if isinstance(detail, str) and detail.startswith("Model exceeded "):
                                row[name + "_status"] = "Timeout"
                            elif isinstance(detail, str) and re.fullmatch(
                                r"Model process failed \(exit code -?\d+\)\.", detail
                            ):
                                row[name + "_status"] = detail
                            progress(
                                int(i * 100 / len(records)),
                                f"{i + 1}/{len(records)} · {name}: {row[name + '_status']}",
                            )
                    if len(matching) == 1 and _valid_result(matching[0], digest):
                        row[name] = matching[0]["score"]
                        row[name + "_sha256"] = matching[0]["checkpoint_sha256"]
                if all(name in row for name in MODELS):
                    row["status"] = "Complete"
            except (ValueError, OSError):
                check_cancelled(cancel)
            writer.writerow(row)
            stream.flush()
            rows.append(row)
            progress(int((i + 1) * 100 / len(records)), f"Completed {i + 1}/{len(records)} images")
    return summarize_benchmark(rows, roc_auc_score=roc_auc_score)


def summarize_benchmark(rows, *, roc_auc_score=None):
    if roc_auc_score is None:
        roc_auc_score = require_benchmark_auc()
    report = {
        "attempted": len(rows),
        "complete": sum(r["status"] == "Complete" for r in rows),
        "models": {},
    }
    for name in MODELS:
        valid = [r for r in rows if name in r and r[name] != ""]
        labels = [int(r["label"]) for r in valid]
        checkpoints = {r[name + "_sha256"] for r in valid}
        auc = None
        if len(checkpoints) == 1 and set(labels) == {0, 1}:
            auc = float(roc_auc_score(labels, [float(r[name]) for r in valid]))
        report["models"][name] = {
            "coverage": len(valid),
            "unscored": report["attempted"] - len(valid),
            "unaltered": labels.count(0),
            "altered": labels.count(1),
            "auc": auc,
        }
    return report


def benchmark_classical(records, output, cancel, progress, pause):
    """Coverage benchmark only, kept separate from AI score and calibration CSVs."""
    fields = ("group_sha256", "source_sha256", "label", "analysis_version", "tool", "status")
    counts = {name: {0: {}, 1: {}} for name in TOOLS}
    seen = set()
    with Path(output).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for i, (path, group, label) in enumerate(records):
            check_cancelled(cancel)
            while pause.is_set():
                check_cancelled(cancel)
                progress(int(i * 100 / len(records)), "Paused between images")
                cancel.wait(0.2)
            data = read_image_bytes(path)
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen:
                raise ValueError("Duplicate image bytes; revise the independent sample manifest.")
            seen.add(digest)
            try:
                asset = decode_image(data, path.name)
                results = validated_rows(inspect_classical(data, asset, cancel), digest)
            except (ValueError, OSError):
                check_cancelled(cancel)
                results = []
            check_cancelled(cancel)
            statuses = {r["tool"]: r["status"] for r in results}
            for name in TOOLS:
                status = statuses.get(name, "Not available")
                bucket = counts[name][label]
                bucket[status] = bucket.get(status, 0) + 1
                writer.writerow(
                    dict(
                        group_sha256=group,
                        source_sha256=digest,
                        label=label,
                        analysis_version=VERSION,
                        tool=name,
                        status=status,
                    )
                )
            stream.flush()
            progress(int((i + 1) * 100 / len(records)), f"Completed {i + 1}/{len(records)} images")
    return {"kind": "classical_coverage", "attempted": len(records), "tools": counts}
