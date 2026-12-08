"""Experimental image-tampering decision support; never an authenticity verdict."""

import hashlib
import json
import math
import os
import re
from pathlib import Path

from euroid_forensics.fraud_detection.model_runner import MODELS
from euroid_forensics.fraud_detection.score_summary import summarize_scores

SCHEMA = 1
SCOPE = "IDN/KTP-el WNI"
LEVELS = ("Low", "Medium", "High", "Critical")
ACTIONS = {
    "Low": "Routine manual review; not proof of authenticity.",
    "Medium": "Additional manual review.",
    "High": "Prioritize specialist review.",
    "Critical": "Urgent specialist review; seek independent evidence.",
    "Inconclusive": "Manual review; no validated risk category.",
}


def profile_path():
    base = os.environ.get("LOCALAPPDATA")
    folder = (
        Path(base) / "EuroID Forensics" if base else Path.home() / ".config" / "euroid-forensics"
    )
    return folder / "risk-profile.json"


def load_profile():
    path = profile_path()
    if not path.is_file():
        return None
    if path.stat().st_size > 65536:
        raise ValueError("Risk profile exceeds size limit.")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def upper_error(errors, n):
    if not 0 <= errors <= n or n <= 0:
        raise ValueError("Invalid error count.")
    z = 1.644853626951
    p = errors / n
    return min(
        1.0,
        (
            p
            + z * z / (2 * n)
            + z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
        ),
    )


def validate_profile(profile):
    if (
        not isinstance(profile, dict)
        or profile.get("schema") != SCHEMA
        or profile.get("scope") != SCOPE
    ):
        raise ValueError("Unsupported risk profile schema or scope.")
    if profile.get("method") != "logistic-score-v1":
        raise ValueError("Unsupported fusion method.")
    checkpoints = profile["checkpoints"]
    if set(checkpoints) != set(MODELS) or not all(_digest(v) for v in checkpoints.values()):
        raise ValueError("Invalid checkpoint identifiers.")
    weights = profile["weights"]
    intercept = profile["intercept"]
    thresholds = profile["thresholds"]
    if set(weights) != set(MODELS) or not all(
        _number(v) and 0 <= v <= 100 for v in weights.values()
    ):
        raise ValueError("Invalid or nonmonotonic fusion coefficients.")
    if not _number(intercept) or abs(intercept) > 100:
        raise ValueError("Invalid fusion intercept.")
    cuts = [thresholds[k] for k in ("low", "high", "critical")]
    if not all(_number(v) for v in cuts) or not 0 < cuts[0] < cuts[1] < cuts[2] < 1:
        raise ValueError("Invalid risk cutoffs.")
    if not _digest(profile.get("dataset_sha256")):
        raise ValueError("Missing evaluation dataset digest.")
    for key in ("low", "high", "critical"):
        metric = profile["test"][key]
        target = profile["targets"][key]
        if not _number(target) or not 0 < target < 1:
            raise ValueError("Invalid evaluation target.")
        if not _number(metric["upper_error"]) or not 0 <= metric["upper_error"] <= target:
            raise ValueError("Independent test did not meet the specified error target.")
        n, errors = metric["n"], metric["errors"]
        if type(n) is not int or type(errors) is not int or not 0 <= errors <= n or n <= 0:
            raise ValueError("Invalid independent test population.")
        if not math.isclose(metric["upper_error"], upper_error(errors, n), abs_tol=1e-10):
            raise ValueError("Independent test metrics inconsistent.")
    if profile["targets"]["critical"] >= profile["targets"]["high"]:
        raise ValueError("Critical false-alert target must be stricter.")
    if not all(
        _number(v) and 0 < v <= 1
        for v in (
            profile["test_detection"]["high"],
            profile["test_detection"]["critical"],
            profile["test_low_clean_coverage"],
        )
    ):
        raise ValueError("Missing useful independent test bands.")
    return hashlib.sha256(json.dumps(profile, sort_keys=True, allow_nan=False).encode()).hexdigest()


def fused_score(scores, profile):
    z = profile["intercept"] + sum(profile["weights"][name] * scores[name] for name in MODELS)
    return 1 / (1 + math.exp(-max(-700, min(700, z))))


def assess_risk(results, source_sha256, profile=None):
    """Return source-bound research-only support, fail closed without a validated profile."""
    summary = summarize_scores(results, source_sha256)
    assessment = {
        "level": "Inconclusive",
        "source_sha256": source_sha256,
        "schema": SCHEMA,
        "score": None,
        "profile_id": None,
        "coverage": summary["coverage"],
        "reason": "Risk uncalibrated: no independently evaluated profile.",
        "action": ACTIONS["Inconclusive"],
    }
    if summary["coverage"] != len(MODELS):
        assessment["reason"] = "Incomplete valid model evidence."
        return assessment
    if profile is None:
        return assessment
    try:
        profile_id = validate_profile(profile)
        for name in MODELS:
            matching = [r for r in results if r.get("model") == name]
            if (
                len(matching) != 1
                or matching[0].get("checkpoint_sha256") != profile["checkpoints"][name]
            ):
                assessment["reason"] = "Checkpoint mismatch or ambiguous model evidence."
                return assessment
        score = fused_score({k: v / 100 for k, v in summary["scores"].items()}, profile)
        cuts = profile["thresholds"]
        level = (
            "Low"
            if score <= cuts["low"]
            else "Critical"
            if score >= cuts["critical"]
            else "High"
            if score >= cuts["high"]
            else "Medium"
        )
        assessment.update(
            level=level,
            score=score,
            profile_id=profile_id,
            reason="Research profile; independent evaluation targets recorded.",
            action=ACTIONS[level],
        )
    except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
        assessment["reason"] = "Risk profile invalid or evaluation criteria unmet."
    return assessment


def stored_assessment(results, source_sha256, saved):
    """Display a historical assessment only when it belongs to the current evidence."""
    fallback = assess_risk(results, source_sha256)
    if (
        not isinstance(saved, dict)
        or saved.get("schema") != SCHEMA
        or saved.get("source_sha256") != source_sha256
    ):
        return fallback
    if saved.get("level") == "Inconclusive":
        return fallback
    score = saved.get("score")
    if (
        saved.get("level") not in LEVELS
        or not _number(score)
        or not 0 <= score <= 1
        or not _digest(saved.get("profile_id"))
        or fallback["coverage"] != len(MODELS)
        or saved.get("coverage") != len(MODELS)
    ):
        return fallback
    return {
        **saved,
        "reason": "Historical research assessment; rerun to use the current profile.",
        "action": ACTIONS[saved["level"]],
    }


def assess_local_risk(results, source_sha256):
    try:
        profile = load_profile()
        result = assess_risk(results, source_sha256, profile)
        if profile is None and result["coverage"] == len(MODELS):
            result["reason"] = "Risk uncalibrated: no active KTP-el profile was found."
        return result
    except (OSError, ValueError, TypeError):
        result = assess_risk(results, source_sha256)
        result["reason"] = "Risk profile could not be read."
        return result
