import csv
import hashlib
import io
import json

import pytest

from euroid_forensics.fraud_detection.calibration import calibrate, read_records
from euroid_forensics.fraud_detection.risk_engine import (
    assess_local_risk,
    assess_risk,
    upper_error,
    validate_profile,
)


def observations(a=0.6666, b=0.9219):
    return [
        {
            "model": name,
            "score": score,
            "status": "Experimental result",
            "source_sha256": "s",
            "checkpoint_sha256": digest * 64,
        }
        for name, score, digest in (("DiffNet", a, "a"), ("TruFor", b, "b"))
    ]


def profile():
    return {
        "schema": 1,
        "scope": "IDN/KTP-el WNI",
        "method": "logistic-score-v1",
        "checkpoints": {"DiffNet": "a" * 64, "TruFor": "b" * 64},
        "weights": {"DiffNet": 5.0, "TruFor": 5.0},
        "intercept": -5.0,
        "thresholds": {"low": 0.2, "high": 0.7, "critical": 0.9},
        "dataset_sha256": "c" * 64,
        "targets": {"low": 0.1, "high": 0.1, "critical": 0.05},
        "test": {
            k: {"n": 100, "errors": 0, "upper_error": upper_error(0, 100)}
            for k in ("low", "high", "critical")
        },
        "test_detection": {"high": 0.9, "critical": 0.8},
        "test_low_clean_coverage": 0.9,
    }


def test_no_profile_and_missing_evidence_remain_inconclusive():
    assert assess_risk(observations(), "s")["level"] == "Inconclusive"
    assert assess_risk(observations()[:1], "s", profile())["level"] == "Inconclusive"
    assert assess_risk(observations(), "wrong", profile())["level"] == "Inconclusive"


@pytest.mark.parametrize(
    ("a", "b", "level"),
    [(0.0, 0.0, "Low"), (0.5, 0.5, "Medium"), (0.65, 0.65, "High"), (0.95, 0.95, "Critical")],
)
def test_profile_bands_are_review_priority_only(a, b, level):
    assessment = assess_risk(observations(a, b), "s", profile())
    assert assessment["level"] == level
    assert "review" in assessment["action"]
    assert len(assessment["profile_id"]) == 64


def test_profile_checkpoint_and_metric_mismatch_fail_closed():
    p = profile()
    p["checkpoints"]["DiffNet"] = "d" * 64
    assert assess_risk(observations(), "s", p)["level"] == "Inconclusive"
    p = profile()
    p["test"]["critical"]["upper_error"] = 0
    with pytest.raises(ValueError):
        validate_profile(p)
    assert assess_risk(observations(), "s", p)["level"] == "Inconclusive"


def test_local_assessment_requires_an_active_profile_for_these_checkpoints(tmp_path, monkeypatch):
    path = tmp_path / "risk-profile.json"
    monkeypatch.setattr("euroid_forensics.fraud_detection.risk_engine.profile_path", lambda: path)
    results = observations(0.0, 0.0)
    absent = assess_local_risk(results, "s")
    assert absent["level"] == "Inconclusive"
    assert "no active KTP-el profile" in absent["reason"]

    path.write_text(json.dumps(profile()), encoding="utf-8")
    assert assess_local_risk(results, "s")["level"] == "Low"
    results[0]["checkpoint_sha256"] = "d" * 64
    mismatch = assess_local_risk(results, "s")
    assert mismatch["level"] == "Inconclusive"
    assert "Checkpoint mismatch" in mismatch["reason"]


def synthetic_csv():
    stream = io.StringIO()
    fields = [
        "group",
        "source_sha256",
        "scope",
        "split",
        "label",
        "DiffNet",
        "TruFor",
        "DiffNet_sha256",
        "TruFor_sha256",
    ]
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    for split in ("train", "validation", "test"):
        for label in (0, 1):
            for i in range(100):
                group = f"{split}-{label}-{i}"
                score = 0.05 + i * 0.002 if label == 0 else 0.65 + i * 0.003
                writer.writerow(
                    dict(
                        group=group,
                        source_sha256=hashlib.sha256(group.encode()).hexdigest(),
                        scope="IDN/KTP-el WNI",
                        split=split,
                        label=label,
                        DiffNet=score,
                        TruFor=score,
                        DiffNet_sha256="a" * 64,
                        TruFor_sha256="b" * 64,
                    )
                )
    return stream.getvalue().encode()


def test_calibration_heldout_synthetic_and_group_leakage():
    pytest.importorskip("sklearn")
    raw = synthetic_csv()
    p = calibrate(raw, {"low": 0.12, "high": 0.10, "critical": 0.05})
    assert validate_profile(p)
    assert p["counts"] == {"train": 200, "validation": 200, "test": 200}
    assert all(p["test"][k]["upper_error"] <= p["targets"][k] for k in p["targets"])
    assert assess_risk(observations(0.95, 0.95), "s", p)["level"] in {"High", "Critical"}
    with pytest.raises(ValueError):
        read_records(raw + raw.splitlines()[1] + b"\n")
    with pytest.raises(ValueError):
        calibrate(raw, {"low": 0.001, "high": 0.001, "critical": 0.0001})
