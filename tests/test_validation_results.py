import json
from copy import deepcopy

import pytest

from euroid_forensics.fraud_detection.validation_results import load_report, parse_report
from euroid_forensics.ui.dataset_lab import DatasetLab


def report():
    metric = {
        "roc_auc": 0.75,
        "balanced_accuracy": 0.75,
        "false_alert": {"errors": 5, "total": 20, "rate": 0.25, "wilson_95": [0.1, 0.5]},
        "missed_alteration": {"errors": 5, "total": 20, "rate": 0.25, "wilson_95": [0.1, 0.5]},
    }
    return {
        "scope": "FantasyID research only",
        "analysis_version": 3,
        "excluded_prior_test": 40,
        "partitions": [
            {
                "format": "JPEG",
                "attempted": [40, 40, 42],
                "complete": [40, 40, 40],
                "class_counts": [{"unaltered": 20, "altered": 20} for _ in range(3)],
                "baseline": metric,
                "validation_selected": deepcopy(metric),
                "status": "Research only",
            }
        ],
    }


def test_read_aggregate_report(tmp_path):
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report()), encoding="utf-8")
    data = load_report(path)
    assert "Test 40/42" in data["coverage"][0]
    assert len(data["rows"]) == 2
    assert data["rows"][0][4] == "75.0%"
    assert "5/20 (25.0%)" in data["rows"][0][5]


def test_reject_inconsistent_counts_and_nonfinite_metrics():
    raw = report()
    raw["partitions"][0]["baseline"]["false_alert"]["rate"] = 0.0
    with pytest.raises(ValueError):
        parse_report(raw)
    raw = report()
    raw["partitions"][0]["baseline"]["roc_auc"] = float("nan")
    with pytest.raises(ValueError):
        parse_report(raw)


def test_unavailable_errors_never_shown_as_zero():
    raw = report()
    raw.pop("excluded_prior_test")
    raw["partitions"] = [
        {
            "format": "PNG",
            "development_total": 40,
            "test_total": 40,
            "development_complete": 40,
            "test_complete": 40,
            "test_unaltered": 20,
            "test_altered": 20,
            "status": "Research only",
            "methods": {
                name: {"roc_auc": 0.5, "balanced_accuracy": 0.5}
                for name in ("ELA", "Noise", "Copy-move", "Resampling", "Combined")
            },
        }
    ]
    result = parse_report(raw)
    assert len(result["rows"]) == 5
    assert result["rows"][0][-2:] == ("Not recorded", "Not recorded")


def test_validation_tab_read_only_and_clears_on_invalid(qtbot, tmp_path):
    dialog = DatasetLab()
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.tabs.tabText(1) == "Validation Results"
    dialog.tabs.setCurrentIndex(1)
    viewer = dialog.validation_results
    path = tmp_path / "report.json"
    original = json.dumps(report())
    path.write_text(original, encoding="utf-8")
    assert viewer.open_report(path)
    assert viewer.table.rowCount() == 2
    assert viewer.table.item(0, 3).text() == "0.750"
    assert path.read_text(encoding="utf-8") == original
    assert not viewer.open_report(tmp_path / "missing.json")
    assert viewer.table.rowCount() == 0
    dialog.tabs.setCurrentIndex(0)
    assert dialog.run_button.isVisible()
