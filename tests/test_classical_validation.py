import numpy as np
import pytest

from euroid_forensics.fraud_detection.classical_evaluation import FAMILIES
from euroid_forensics.fraud_detection.classical_validation import (
    error_summary,
    evaluate,
    metrics,
    split_records,
)


def manifest(prefix):
    return [
        (f"{prefix}-{label}-{i}.jpg", f"{prefix}-{label}-{i}", label)
        for label in (0, 1)
        for i in range(50)
    ]


def features(n):
    return [
        {
            "format": "JPEG",
            "label": label,
            "features": {f: [float(label * 10 + i % 3)] for f in FAMILIES},
        }
        for label in (0, 1)
        for i in range(n)
    ]


def test_three_way_split_excludes_previous_test():
    train, val, test, excluded = split_records(manifest("dev"), manifest("test"))
    assert list(map(len, (train, val, test, excluded))) == [40, 40, 60, 40]
    assert len({r[1] for r in train + val + test + excluded}) == 180
    assert {r[1] for r in excluded} == {f"test-{label}-{i}" for label in (0, 1) for i in range(20)}
    with pytest.raises(ValueError, match="overlap"):
        split_records(manifest("dev"), manifest("dev"))


def test_error_metrics_and_uncertainty():
    pytest.importorskip("sklearn")
    m = metrics([0, 0, 1, 1], [0.1, 0.8, 0.3, 0.9], [0, 1, 0, 1])
    assert m["false_alert"]["errors"] == m["missed_alteration"]["errors"] == 1
    assert m["balanced_accuracy"] == 0.5
    assert error_summary(0, 30)["wilson_95"][1] > 0


def test_evaluate_research_only_and_abstains_small_cohort():
    pytest.importorskip("sklearn")
    (result,) = evaluate(features(12), features(12), features(12))
    assert result["validation_selected"]["balanced_accuracy"] == 1
    assert result["status"] == "Research only"
    assert "threshold" not in result
    (small,) = evaluate(features(12), features(9), features(12))
    assert small["status"].startswith("Insufficient")
    assert "validation_selected" not in small


def test_validation_does_not_use_retained_labels():
    pytest.importorskip("sklearn")
    train, val, test = features(12), features(12), features(12)
    (a,) = evaluate(train, val, test)
    inverted = [{**r, "label": 1 - r["label"]} for r in test]
    (b,) = evaluate(train, val, inverted)
    assert np.isclose(
        a["validation_selected"]["balanced_accuracy"]
        + b["validation_selected"]["balanced_accuracy"],
        1,
    )
