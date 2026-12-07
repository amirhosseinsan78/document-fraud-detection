"""Offline research calibration from independently labelled, non-identity score records."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path

from euroid_forensics.fraud_detection.model_runner import MODELS
from euroid_forensics.fraud_detection.risk_engine import (
    SCHEMA,
    SCOPE,
    fused_score,
    upper_error,
    validate_profile,
)


def metric(scores, labels, threshold, low):
    population = [score for score, label in zip(scores, labels) if label == int(low)]
    n = len(population)
    errors = sum(score <= threshold if low else score >= threshold for score in population)
    return {"errors": errors, "n": n, "upper_error": upper_error(errors, n)}


def read_records(raw):
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    partitions = {key: [] for key in ("train", "validation", "test")}
    groups, sources = set(), set()
    checkpoints = None
    for row in rows:
        group, source = row["group"], row["source_sha256"]
        if not group or group in groups or source in sources or len(source) != 64:
            raise ValueError("Require one independent sample per group and unique source digest.")
        int(source, 16)
        groups.add(group)
        sources.add(source)
        current = {name: row[name + "_sha256"] for name in MODELS}
        if checkpoints is None:
            checkpoints = current
        if current != checkpoints or row["scope"] != SCOPE:
            raise ValueError("Mixed checkpoints or document scope.")
        label = int(row["label"])
        scores = [float(row[name]) for name in MODELS]
        if label not in (0, 1) or not all(math.isfinite(x) and 0 <= x <= 1 for x in scores):
            raise ValueError("Invalid ground truth or model score.")
        partitions[row["split"]].append((scores, label))
    for rows in partitions.values():
        if {label for _, label in rows} != {0, 1}:
            raise ValueError("Each independent partition must contain both classes.")
    return partitions, checkpoints


def choose_thresholds(scores, labels, targets):
    points = sorted(set([0.0, *scores, 1.0]))
    candidates = [(a + b) / 2 for a, b in zip(points, points[1:]) if 0 < (a + b) / 2 < 1]
    low_candidates = [
        t
        for t in candidates
        if metric(scores, labels, t, True)["upper_error"] <= targets["low"]
        and any(s <= t and y == 0 for s, y in zip(scores, labels))
    ]
    if not low_candidates:
        raise ValueError("Validation cannot support a useful low-risk band.")
    low = max(low_candidates)
    cuts = {"low": low}
    previous = low
    for key in ("high", "critical"):
        available = [
            t
            for t in candidates
            if t > previous
            and metric(scores, labels, t, False)["upper_error"] <= targets[key]
            and any(s >= t and y == 1 for s, y in zip(scores, labels))
        ]
        if not available:
            raise ValueError("Validation cannot support distinct useful alert bands.")
        previous = min(available)
        cuts[key] = previous
    return cuts


def calibrate(raw, targets):
    from sklearn.linear_model import LogisticRegression

    if set(targets) != {"low", "high", "critical"} or not all(0 < t < 1 for t in targets.values()):
        raise ValueError("Explicit error targets required.")
    if targets["critical"] >= targets["high"]:
        raise ValueError("Critical false-alert target must be stricter than high.")
    parts, checkpoints = read_records(raw)
    train_x, train_y = zip(*parts["train"])
    model = LogisticRegression(max_iter=1000).fit(train_x, train_y)
    if any(v < 0 for v in model.coef_[0]):
        raise ValueError("Nonmonotonic fusion; investigate data and model compatibility.")
    profile = {
        "schema": SCHEMA,
        "scope": SCOPE,
        "method": "logistic-score-v1",
        "checkpoints": checkpoints,
        "weights": dict(zip(MODELS, map(float, model.coef_[0]))),
        "intercept": float(model.intercept_[0]),
        "dataset_sha256": hashlib.sha256(raw).hexdigest(),
        "targets": targets,
        "counts": {k: len(v) for k, v in parts.items()},
    }

    def predict(part):
        return (
            [fused_score(dict(zip(MODELS, x)), profile) for x, _ in parts[part]],
            [label for _, label in parts[part]],
        )

    scores, labels = predict("validation")
    cuts = choose_thresholds(scores, labels, targets)
    profile["thresholds"] = cuts
    profile["validation"] = {k: metric(scores, labels, t, k == "low") for k, t in cuts.items()}
    scores, labels = predict("test")
    profile["test"] = {k: metric(scores, labels, t, k == "low") for k, t in cuts.items()}
    profile["test_detection"] = {
        k: sum(s >= cuts[k] and y == 1 for s, y in zip(scores, labels)) / sum(labels)
        for k in ("high", "critical")
    }
    profile["test_low_clean_coverage"] = sum(
        s <= cuts["low"] and y == 0 for s, y in zip(scores, labels)
    ) / labels.count(0)
    if not all(
        v > 0 for v in (*profile["test_detection"].values(), profile["test_low_clean_coverage"])
    ):
        raise ValueError("Independent test has an empty useful decision band.")
    validate_profile(profile)
    return profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--low-miss-target", type=float, required=True)
    parser.add_argument("--high-false-alert-target", type=float, required=True)
    parser.add_argument("--critical-false-alert-target", type=float, required=True)
    args = parser.parse_args()
    profile = calibrate(
        args.csv.read_bytes(),
        {
            "low": args.low_miss_target,
            "high": args.high_false_alert_target,
            "critical": args.critical_false_alert_target,
        },
    )
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(profile, file, indent=2, allow_nan=False)
    print("Research candidate generated; independent review required before local activation.")


if __name__ == "__main__":
    main()
