"""Second-stage, aggregate-only evaluation; no operational threshold export."""

import argparse
import hashlib
import json
import math
from collections import Counter
from io import BytesIO
from pathlib import Path
from threading import Event

import numpy as np
from PIL import Image

from euroid_forensics.fraud_detection.classical import VERSION
from euroid_forensics.fraud_detection.classical_evaluation import FAMILIES, MIN_PER_CLASS, extract
from euroid_forensics.fraud_detection.dataset_lab import read_manifest
from euroid_forensics.image_processing.loading import decode_image, read_image_bytes
from euroid_forensics.services import check_cancelled


def error_summary(errors, total):
    """Wilson 95% interval, conditional on the measured class."""
    if not total:
        raise ValueError("Empty class")
    p = errors / total
    z = 1.959963984540054
    d = 1 + z * z / total
    center = (p + z * z / (2 * total)) / d
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / d
    return {
        "errors": int(errors),
        "total": int(total),
        "rate": p,
        "wilson_95": [max(0.0, center - half), min(1.0, center + half)],
    }


def metrics(labels, scores, predictions):
    from sklearn.metrics import balanced_accuracy_score, roc_auc_score

    y, p = np.asarray(labels), np.asarray(predictions)
    return {
        "roc_auc": float(roc_auc_score(y, scores)),
        "balanced_accuracy": float(balanced_accuracy_score(y, p)),
        "false_alert": error_summary(np.sum((y == 0) & (p == 1)), np.sum(y == 0)),
        "missed_alteration": error_summary(np.sum((y == 1) & (p == 0)), np.sum(y == 1)),
    }


def evaluate(train, validation, test):
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import balanced_accuracy_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    out = []
    for fmt in ("JPEG", "PNG"):
        populations = [
            [r for r in rows if r["format"] == fmt] for rows in (train, validation, test)
        ]
        if not any(populations):
            continue
        complete = [
            [r for r in rows if all(f in r["features"] for f in FAMILIES)] for rows in populations
        ]
        counts = [Counter(r["label"] for r in rows) for rows in complete]
        result = {
            "format": fmt,
            "attempted": [len(r) for r in populations],
            "complete": [len(r) for r in complete],
            "class_counts": [{"unaltered": c[0], "altered": c[1]} for c in counts],
        }
        if min(c[y] for c in counts for y in (0, 1)) < MIN_PER_CLASS:
            result["status"] = "Insufficient independent complete cases"
            out.append(result)
            continue

        def matrix(rows):
            return np.asarray(
                [sum((r["features"][f] for f in FAMILIES), []) for r in rows], dtype=float
            )

        train_rows, val_rows, test_rows = complete
        y_train, y_val, y_test = ([r["label"] for r in rows] for rows in complete)
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000, random_state=0))
        model.fit(matrix(train_rows), y_train)
        val_scores = model.predict_proba(matrix(val_rows))[:, 1]
        # Select only on validation; the retained set cannot influence the choice.
        unique = np.unique(val_scores)
        candidates = [0.5, *((unique[:-1] + unique[1:]) / 2).tolist()]
        threshold = max(
            candidates,
            key=lambda t: (balanced_accuracy_score(y_val, val_scores >= t), -abs(t - 0.5)),
        )
        score = model.predict_proba(matrix(test_rows))[:, 1]
        result["baseline"] = metrics(y_test, score, score >= 0.5)
        result["validation_selected"] = metrics(y_test, score, score >= threshold)
        result["status"] = "Research only"
        out.append(result)
    return out


def split_records(development, retained):
    if {r[1] for r in development} & {r[1] for r in retained}:
        raise ValueError("Development and retained groups overlap.")
    train, val, test, excluded = [], [], [], []
    for label in (0, 1):
        a = [r for r in development if r[2] == label]
        b = [r for r in retained if r[2] == label]
        if len(a) < 40 or len(b) < 50:
            raise ValueError(
                "Need 40 development and 50 retained groups per class for this protocol."
            )
        train.extend(a[:20])
        val.extend(a[20:40])
        excluded.extend(b[:20])  # previous study
        test.extend(b[20:50])
    groups = [r[1] for r in train + val + test + excluded]
    if len(groups) != len(set(groups)):
        raise ValueError("Overlapping source groups.")
    return train, val, test, excluded


def benchmark(
    root, development_manifest, retained_manifest, output, *, progress=print, cancel=None
):
    cancel = cancel or Event()
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    train, val, test, excluded = split_records(
        read_manifest(root, development_manifest), read_manifest(root, retained_manifest)
    )
    seen = set()
    for path, _, _ in excluded:
        check_cancelled(cancel)
        digest = hashlib.sha256(read_image_bytes(path)).hexdigest()
        if digest in seen:
            raise ValueError("Duplicate prior-test source bytes.")
        seen.add(digest)
    partitions = []
    for name, rows in zip(("train", "validation", "fresh test"), (train, val, test), strict=True):
        records = []
        for i, (path, _, label) in enumerate(rows):
            check_cancelled(cancel)
            data = read_image_bytes(path)
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen:
                raise ValueError("Duplicate source bytes across partitions or prior test.")
            seen.add(digest)
            with Image.open(BytesIO(data)) as source:
                fmt = source.format
            asset = decode_image(data, path.name)
            records.append(
                {"format": fmt, "label": label, "features": extract(data, asset, cancel)}
            )
            if (i + 1) % 10 == 0:
                progress(f"{name}: {i + 1}/{len(rows)}")
        partitions.append(records)
    check_cancelled(cancel)
    report = {
        "scope": "FantasyID research only",
        "analysis_version": VERSION,
        "protocol": "Fixed development/validation/fresh-test partitions; excludes first 20 prior test groups per class.",
        "excluded_prior_test": len(excluded),
        "partitions": evaluate(*partitions),
        "limitations": "Aggregate complete-case results; not KTP validation. No threshold, model or per-image scores exported.",
    }
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "development_manifest", "retained_manifest", "output"):
        parser.add_argument(name)
    a = parser.parse_args()
    print(
        json.dumps(
            benchmark(a.root, a.development_manifest, a.retained_manifest, a.output), indent=2
        )
    )


if __name__ == "__main__":
    main()
