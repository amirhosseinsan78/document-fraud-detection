"""Aggregate-only, held-out research evaluation of classical diagnostics.

No operational classifier, per-image prediction, threshold or model export.
"""

import argparse
import hashlib
import json
from collections import Counter
from io import BytesIO
from pathlib import Path
from threading import Event

import numpy as np
from PIL import Image

from euroid_forensics.fraud_detection.classical import (
    VERSION,
    diagnostic_details,
    diagnostic_grid,
    inspect_classical,
)
from euroid_forensics.fraud_detection.dataset_lab import read_manifest
from euroid_forensics.image_processing.loading import decode_image, read_image_bytes
from euroid_forensics.services import check_cancelled

FAMILIES = ("ELA", "Noise", "Copy-move", "Resampling")
MIN_PER_CLASS = 10


def extract(data, asset, cancel):
    report = inspect_classical(data, asset, cancel)
    args = (report, asset.sha256)
    dims = (asset.width, asset.height)
    features = {}
    for name, index in zip(FAMILIES[:2], (2, 3), strict=True):
        grid = diagnostic_grid(*args, index, *dims)
        if grid is not None:
            values = grid[1]
            features[name] = np.percentile(values, [10, 50, 90]).tolist()
    matches = diagnostic_details(*args, 4, *dims)
    if matches is not None:
        features["Copy-move"] = [float(len(matches["pairs"]))]
    spectrum = diagnostic_details(*args, 5, *dims)
    if spectrum is not None and len(spectrum["spectra"]) == 2:
        by_axis = {s["axis"]: s["values"] for s in spectrum["spectra"]}
        features["Resampling"] = [
            float(np.max(by_axis[axis])) for axis in ("Vertical", "Horizontal")
        ]
    return features


def evaluate_partition(development, retained):
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import balanced_accuracy_score, roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    results = []
    for fmt in ("JPEG", "PNG"):
        train = [r for r in development if r["format"] == fmt]
        test = [r for r in retained if r["format"] == fmt]
        if not train and not test:
            continue

        # Common complete-case cohort for fair family comparisons.
        def complete(rows):
            return [r for r in rows if all(f in r["features"] for f in FAMILIES)]

        tr, te = complete(train), complete(test)
        counts = [Counter(r["label"] for r in rows) for rows in (tr, te)]
        base = {
            "format": fmt,
            "development_total": len(train),
            "test_total": len(test),
            "development_complete": len(tr),
            "test_complete": len(te),
            "test_unaltered": counts[1][0],
            "test_altered": counts[1][1],
            "methods": {},
        }
        if min(c[label] for c in counts for label in (0, 1)) < MIN_PER_CLASS:
            base["status"] = "Insufficient independent complete cases"
            results.append(base)
            continue
        y_train = [r["label"] for r in tr]
        y_test = [r["label"] for r in te]
        for method, families in [(f, (f,)) for f in FAMILIES] + [("Combined", FAMILIES)]:

            def matrix(rows):
                return np.asarray(
                    [sum((r["features"][f] for f in families), []) for r in rows], dtype=float
                )

            model = make_pipeline(
                StandardScaler(), LogisticRegression(max_iter=1000, random_state=0)
            )
            model.fit(matrix(tr), y_train)
            score = model.predict_proba(matrix(te))[:, 1]
            prediction = model.predict(matrix(te))
            base["methods"][method] = {
                "roc_auc": float(roc_auc_score(y_test, score)),
                "balanced_accuracy": float(balanced_accuracy_score(y_test, prediction)),
            }
        base["status"] = "Research only"
        results.append(base)
    return results


def benchmark(
    root, train_manifest, test_manifest, output, *, per_class=20, cancel=None, progress=print
):
    if not MIN_PER_CLASS <= per_class <= 100:
        raise ValueError("Use 10 to 100 samples per class per split.")
    cancel = cancel or Event()
    splits = [read_manifest(root, p) for p in (train_manifest, test_manifest)]
    if {r[1] for r in splits[0]} & {r[1] for r in splits[1]}:
        raise ValueError("Development and retained groups overlap.")
    selected = []
    for rows in splits:
        subset = []
        for label in (0, 1):
            items = [r for r in rows if r[2] == label]
            if len(items) < per_class:
                raise ValueError("Insufficient manifest samples per class.")
            subset.extend(items[:per_class])
        selected.append(subset)
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    seen = set()
    evaluated = []
    for split, rows in zip(("development", "retained"), selected, strict=True):
        records = []
        for index, (path, _, label) in enumerate(rows):
            check_cancelled(cancel)
            data = read_image_bytes(path)
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen:
                raise ValueError("Duplicate image bytes across research samples.")
            seen.add(digest)
            with Image.open(BytesIO(data)) as source:
                fmt = source.format
            asset = decode_image(data, path.name)
            records.append(
                {"format": fmt, "label": label, "features": extract(data, asset, cancel)}
            )
            if (index + 1) % 10 == 0:
                progress(f"{split}: {index + 1}/{len(rows)}")
        evaluated.append(records)
    check_cancelled(cancel)
    report = {
        "scope": "FantasyID research only",
        "analysis_version": VERSION,
        "per_class_per_split": per_class,
        "partitions": evaluate_partition(*evaluated),
        "limitations": "Fixed exploratory baseline; complete-case cohort, no operational profile, no KTP validation.",
    }
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("development_manifest")
    parser.add_argument("retained_manifest")
    parser.add_argument("output")
    parser.add_argument("--per-class", type=int, default=20)
    args = parser.parse_args()
    report = benchmark(
        args.root,
        args.development_manifest,
        args.retained_manifest,
        args.output,
        per_class=args.per_class,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
