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


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, 1.1, 10**400, True, "0.4"])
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


def test_raw_score_gap_is_descriptive_and_requires_two_unique_source_scores():
    summary = summarize_scores([result("DiffNet", 0.2), result("TruFor", 0.8)], "source")
    assert summary["spread"] == pytest.approx(60)
    equal = summarize_scores([result("DiffNet", 0.4), result("TruFor", 0.4)], "source")
    assert equal["spread"] == 0
    duplicate = summarize_scores(
        [result("DiffNet", 0.2), result("DiffNet", 0.5), result("TruFor", 0.8)], "source"
    )
    assert duplicate["spread"] is None
    assert duplicate["coverage"] == 1
    wrong_source = summarize_scores(
        [result("DiffNet", 0.2), result("TruFor", 0.8, source_sha256="other")], "source"
    )
    assert wrong_source["spread"] is None
