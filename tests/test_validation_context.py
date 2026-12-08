from euroid_forensics.document_validation.validation_context import (
    select_ocr_report,
    select_validation_inputs,
)


def test_explicit_source_mismatch_cannot_supply_rule_inputs():
    report = {
        "source_image_sha256": "other",
        "fields": {"name": {"status": "Match", "value": "SYNTHETIC"}},
    }
    selected, status = select_ocr_report(report, "current")
    assert status == "Source mismatch"
    assert "fields" not in selected
    assert select_ocr_report(report, "other")[0] == report
    legacy = {"fields": report["fields"]}
    assert select_ocr_report(legacy, "current")[0] == legacy
    assert "legacy" in select_ocr_report(legacy, "current")[1]


def test_rule_inputs_keep_ocr_only_and_comparable_separate():
    fields = {
        "name": {"value": "TEST"},
        "city": {"value": "TEST"},
        "province": {"value": None, "state": "Unreadable"},
        "district": {"value": None, "state": "Not printed"},
        "village": {"value": None, "state": "Unreadable"},
    }
    checks = {
        "name": {"status": "Match", "value": "TEST"},
        "city": {"status": "Mismatch", "value": "OTHER"},
        "province": {"status": "Read by OCR only", "value": "TEST"},
        "district": {"status": "Read by OCR only", "value": "TEST"},
        "village": {"status": "Needs manual review", "reason": "Low confidence", "value": "TEST"},
        "unknown": {"status": "Match", "value": "OTHER"},
    }
    result = select_validation_inputs(fields, checks, fields.keys())
    assert result.comparable == {"name": "TEST"}
    assert result.provisional_address == {"province": "TEST"}
    assert select_validation_inputs({}, checks, fields.keys()).comparable == {}
