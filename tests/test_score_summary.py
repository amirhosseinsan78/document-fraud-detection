import pytest

from euroid_forensics.fraud_detection.score_summary import summarize_scores


def result(model, score, **overrides):
    return {
        "model": model,
        "score": score,
        "status": "Experimental result",
        "source_sha256": "source",
        **overrides,
    }


def test_display_scale_reports_max_not_probability():
    summary = summarize_scores([result("DiffNet", 0.6666), result("TruFor", 0.9219)], "source")
    assert summary["strongest"] == pytest.approx(92.19)
    assert summary["scores"]["DiffNet"] == pytest.approx(66.66)
    assert summary["coverage"] == 2


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, 1.1, True, "0.4"])
def test_invalid_scores_not_counted(value):
    summary = summarize_scores(
        [result("DiffNet", value), result("TruFor", 0.8, source_sha256="wrong")], "source"
    )
    assert summary["strongest"] is None
    assert summary["coverage"] == 0


def test_incomplete_and_zero_score_are_distinct():
    summary = summarize_scores(
        [result("DiffNet", 0), result("TruFor", 0.8, status="Not completed")], "source"
    )
    assert summary["strongest"] == 0
    assert summary["coverage"] == 1
    assert summary["expected"] == 2
