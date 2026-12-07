"""Descriptive model-response scale, not a calibrated fraud probability."""

import math

from euroid_forensics.fraud_detection.model_runner import MODELS


def summarize_scores(results, source_sha256):
    """Return valid source-bound model signals and coverage, without decision thresholds."""
    scores = {}
    for result in results:
        model = result.get("model")
        score = result.get("score")
        if (
            model in MODELS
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
        "coverage": len(scores),
        "expected": len(MODELS),
    }
