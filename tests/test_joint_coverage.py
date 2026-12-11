import json
from copy import deepcopy

import pytest
from PIL import Image

from euroid_forensics.fraud_detection import joint_coverage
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
    assert "Class breakdown not recorded" in data["note"]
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


def test_version_two_distinguishes_full_manifest_from_core():
    raw = sample()
    raw["analysis_version"] = 2
    raw["partitions"]["unused_development"] = deepcopy(raw["partitions"]["train"])
    raw["partitions"]["unused_retained"] = {
        "attempted": 0,
        "paired": 0,
        "engines": {
            e: dict.fromkeys(("valid", "missing", "invalid", "unscored"), 0)
            for e in ("DiffNet", "TruFor")
        },
    }
    data = parse_report(raw)
    assert data["coverage"][0] == "Research cohort: 0/60 paired; 60 unresolved."
    assert data["coverage"][1] == "Full manifest: 0/100 paired."
    assert len(data["rows"]) == 12
    assert "Class breakdown not recorded" in data["note"]
    assert "blocked" in data["note"]
    assert "Audited partitions (legacy report)" in parse_report(sample())["coverage"][1]


def test_version_two_rejects_incomplete_partition_list():
    raw = sample()
    raw["analysis_version"] = 2
    with pytest.raises(ValueError):
        parse_report(raw)


@pytest.mark.parametrize("covered_label", [0, 1])
def test_version_three_preserves_class_coverage_in_export_and_view(
    qtbot, tmp_path, monkeypatch, covered_label
):
    dev = tmp_path / "development.csv"
    held = tmp_path / "heldout.csv"
    dev.write_text("synthetic development", encoding="utf-8")
    held.write_text("synthetic heldout", encoding="utf-8")
    manifests = {
        "development": joint_coverage.digest(dev.read_bytes()),
        "heldout": joint_coverage.digest(held.read_bytes()),
    }
    records = []
    for index, label in enumerate((0, 1, 0, 0, 1, 1, 0)):
        photo = tmp_path / f"fixture-{index}.png"
        Image.new("RGB", (40, 40), (index * 30, 50, 100)).save(photo)
        records.append((photo, f"{index + 1:064x}", label))
    monkeypatch.setattr(
        joint_coverage,
        "read_manifest",
        lambda _root, path: records[:2] if path == dev else records[2:],
    )
    monkeypatch.setattr(joint_coverage, "split_records", lambda d, h: (d[:1], d[1:], h[:4], h[4:]))

    paths = [tmp_path / engine for engine in joint_coverage.ENGINES]
    for engine, cache in zip(joint_coverage.ENGINES, paths, strict=True):
        cache.mkdir()
        meta = {
            "scope": "FantasyID research",
            "engine": engine,
            "checkpoint_sha256": "f" * 64,
            "manifests": manifests,
        }
        (cache / "run.json").write_text(json.dumps(meta), encoding="utf-8")
        without_coverage = 0
        for index, (photo, group, label) in enumerate(records):
            row = {
                "group_sha256": group,
                "source_sha256": joint_coverage.digest(photo.read_bytes()),
                "model": engine,
                "checkpoint_sha256": meta["checkpoint_sha256"],
                "scope": meta["scope"],
                "label": label,
                "split": "development" if index < 2 else "heldout",
                "status": "Experimental result",
                "score": 0.2,
            }
            if engine == "TruFor" and 2 <= index < 6 and label != covered_label:
                without_coverage += 1
                if without_coverage == 1:
                    continue
                row["label"] = covered_label
            if engine == "TruFor" and index == 6:
                row["score"] = None
            (cache / f"{group}.json").write_text(json.dumps(row), encoding="utf-8")

    report = joint_coverage.audit(tmp_path, dev, held, *paths)
    assert report["analysis_version"] == 3
    retained = report["partitions"]["retained"]
    assert (
        report["partitions"]["excluded"]["classes"]["unaltered"]["engines"]["TruFor"]["unscored"]
        == 1
    )
    assert retained["selected"] == 4 and retained["paired"] == 2
    assert "attempted" not in retained
    with_pair = joint_coverage.CLASSES[covered_label]
    without_pair = joint_coverage.CLASSES[1 - covered_label]
    assert retained["classes"][with_pair]["paired"] == 2
    excluded = retained["classes"][without_pair]
    assert excluded["selected"] == 2 and excluded["paired"] == 0
    assert excluded["engines"]["TruFor"] == {"valid": 0, "missing": 1, "invalid": 1, "unscored": 0}
    serialized = json.dumps(report)
    assert all(
        photo.name not in serialized and group not in serialized for photo, group, _ in records
    )
    assert "score" not in set(retained["engines"]["TruFor"])
    saved = tmp_path / "review.json"
    saved.write_text(serialized, encoding="utf-8")
    widget = ValidationResults()
    qtbot.addWidget(widget)
    assert widget.open_report(saved)
    assert widget.table.horizontalHeaderItem(2).text() == "Selected"
    assert f"{with_pair} 2/2" in widget.summary.text()
    assert f"{without_pair} 0/2" in widget.summary.text()
    assert any(
        widget.table.item(row, 0).text() == f"Retained / {without_pair}"
        and widget.table.item(row, 1).text() == "TruFor"
        and [widget.table.item(row, col).text() for col in range(2, 7)] == ["2", "0", "1", "1", "0"]
        for row in range(widget.table.rowCount())
    )

    bad = deepcopy(report)
    changed = bad["partitions"]["retained"]["classes"][with_pair]
    changed["paired"] = 1  # Both engines had all valid results here, so overlap must be two.
    with pytest.raises(ValueError):
        parse_report(bad)
    bad = deepcopy(report)
    changed = bad["partitions"]["retained"]["classes"][without_pair]["engines"]["TruFor"]
    changed["missing"], changed["invalid"] = (
        2,
        0,
    )  # Class size valid; partition sums no longer match.
    with pytest.raises(ValueError):
        parse_report(bad)
