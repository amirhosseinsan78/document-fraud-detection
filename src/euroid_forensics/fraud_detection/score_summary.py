"""Descriptive model-response scale, not a calibrated fraud probability."""

import math

from euroid_forensics.fraud_detection.model_runner import MODELS


def summarize_scores(results, source_sha256):
    """Return valid source-bound model signals and coverage, without decision thresholds."""
    scores = {}
    counts = {name: 0 for name in MODELS}
    for result in results:
        if result.get("model") in counts:
            counts[result["model"]] += 1
    for result in results:
        model = result.get("model")
        score = result.get("score")
        if (
            model in MODELS
            and counts[model] == 1
            and source_sha256
            and result.get("source_sha256") == source_sha256
            and result.get("status") == "Experimental result"
            and isinstance(score, (float, int))
            and not isinstance(score, bool)
            and math.isfinite(score)
            and 0 <= score <= 1
        ):
            scores[model] = float(score) * 100
    return {
        "scores": scores,
        "strongest": max(scores.values()) if scores else None,
        "spread": abs(scores["DiffNet"] - scores["TruFor"]) if len(scores) == 2 else None,
        "coverage": len(scores),
        "expected": len(MODELS),
    }
