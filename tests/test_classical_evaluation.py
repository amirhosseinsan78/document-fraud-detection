import pytest

from euroid_forensics.fraud_detection.classical_evaluation import (
    FAMILIES,
    benchmark,
    evaluate_partition,
)


def records(count, offset=0):
    return [
        {
            "format": "JPEG",
            "label": label,
            "features": {family: [float(label * 10 + (i + offset) % 3)] for family in FAMILIES},
        }
        for label in (0, 1)
        for i in range(count)
    ]


def test_aggregate_only_heldout_evaluation():
    pytest.importorskip("sklearn")
    train, test = records(12), records(12, 1)
    (result,) = evaluate_partition(train, test)
    assert result["test_complete"] == 24
    assert result["methods"]["Combined"]["roc_auc"] == 1.0
    assert result["methods"]["Combined"]["balanced_accuracy"] == 1.0
    assert all(set(m) == {"roc_auc", "balanced_accuracy"} for m in result["methods"].values())


def test_incomplete_and_small_cohort_abstains():
    pytest.importorskip("sklearn")
    train, test = records(12), records(12)
    for row in test[:5]:
        row["features"].pop("ELA")
    (result,) = evaluate_partition(train, test)
    assert result["test_total"] == 24
    assert result["test_complete"] == 19
    assert not result["methods"]
    assert result["status"].startswith("Insufficient")


def test_reject_overlapping_groups_before_reading_images(tmp_path, monkeypatch):
    groups = [(tmp_path / "a.jpg", "group", 0), (tmp_path / "b.jpg", "other", 1)]
    monkeypatch.setattr(
        "euroid_forensics.fraud_detection.classical_evaluation.read_manifest",
        lambda *_: groups,
    )
    output = tmp_path / "result.json"
    with pytest.raises(ValueError, match="overlap"):
        benchmark(tmp_path, "train", "test", output)
    assert not output.exists()
