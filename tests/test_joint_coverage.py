import json
from copy import deepcopy

import pytest

from euroid_forensics.fraud_detection.joint_coverage import check_metadata, record_status
from euroid_forensics.fraud_detection.validation_results import parse_report
from euroid_forensics.ui.validation_results import ValidationResults


def test_cache_record_source_and_checkpoint_bound(tmp_path):
    meta = {"checkpoint_sha256": "c" * 64}
    args = dict(
        engine="DiffNet", meta=meta, group="a" * 64, source="b" * 64, label=0, split="development"
    )
    path = tmp_path / "record.json"
    assert record_status(path, **args) == "missing"
    row = {
        "model": "DiffNet",
        "scope": "FantasyID research",
        "group_sha256": args["group"],
        "source_sha256": args["source"],
        "checkpoint_sha256": meta["checkpoint_sha256"],
        "label": 0,
        "split": "development",
        "status": "Experimental result",
        "score": 0.1,
    }
    path.write_text(json.dumps(row))
    assert record_status(path, **args) == "valid"
    row["source_sha256"] = "d" * 64
    path.write_text(json.dumps(row))
    assert record_status(path, **args) == "invalid"
    row["source_sha256"] = args["source"]
    row["score"] = float("nan")
    path.write_text(json.dumps(row))
    assert record_status(path, **args) == "unscored"


def test_metadata_rejects_wrong_manifest():
    with pytest.raises(ValueError):
        check_metadata(
            {
                "scope": "FantasyID research",
                "engine": "DiffNet",
                "checkpoint_sha256": "a" * 64,
                "manifests": {},
            },
            "DiffNet",
            {"development": "b" * 64},
        )


def sample():
    part = {
        "attempted": 20,
        "paired": 0,
        "engines": {
            "DiffNet": {"valid": 0, "missing": 20, "invalid": 0, "unscored": 0},
            "TruFor": {"valid": 20, "missing": 0, "invalid": 0, "unscored": 0},
        },
    }
    return {
        "scope": "FantasyID research only",
        "kind": "joint_cache_coverage",
        "analysis_version": 1,
        "partitions": {s: deepcopy(part) for s in ("train", "validation", "retained", "excluded")},
        "ai_cache_complete": False,
    }


def test_coverage_does_not_claim_accuracy():
    data = parse_report(sample())
    assert "blocked" in data["note"]
    assert data["headers"][-1] == "Unscored"
    assert len(data["rows"]) == 8
    bad = sample()
    bad["ai_cache_complete"] = True
    with pytest.raises(ValueError):
        parse_report(bad)
    bad = sample()
    bad["partitions"]["retained"]["paired"] = 1
    with pytest.raises(ValueError):
        parse_report(bad)


def test_viewer_coverage_and_reset(qtbot, tmp_path):
    widget = ValidationResults()
    qtbot.addWidget(widget)
    p = tmp_path / "coverage.json"
    p.write_text(json.dumps(sample()))
    assert widget.open_report(p)
    assert widget.table.horizontalHeaderItem(3).text() == "Valid"
    assert "not accuracy" in widget.limitation.text()
    assert not widget.open_report(tmp_path / "missing.json")
    assert widget.table.rowCount() == 0
    assert widget.table.horizontalHeaderItem(3).text() == "ROC-AUC"
