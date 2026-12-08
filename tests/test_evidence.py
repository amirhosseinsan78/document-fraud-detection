from euroid_forensics.domain.evidence import aggregate_evidence
from euroid_forensics.fraud_detection.provenance import FILE_CHECK_VERSION


def overview(**overrides):
    arguments = {"source_sha256": "source", "photo_verified": True}
    arguments.update(overrides)
    return {row.section: row for row in aggregate_evidence(**arguments)}


def model(name, score, source="source"):
    return {"model": name, "score": score, "source_sha256": source, "status": "Experimental result"}


def test_no_evidence_is_not_a_clean_verdict():
    rows = overview()
    assert rows["Upload snapshot"].status == "Verified snapshot"
    assert rows["File and provenance"].status == "Not available"
    assert rows["DiffNet"].status == "Not available"
    assert rows["Official verification"].status == "Not checked"
    assert rows["Visual validation"].status == "Not available"


def test_source_binding_and_invalid_preview():
    data = [model("DiffNet", 0.2), model("TruFor", 0.9)]
    ocr = {"fields": {"name": {"status": "Mismatch", "value": "PRIVATE VALUE"}}}
    rows = overview(models=data, ocr=ocr, ocr_source="Admin OCR")
    assert rows["Model comparison"].observation == "Raw score gap: 70.00 points."
    assert rows["OCR comparison"].source == "Admin OCR"
    assert rows["OCR comparison"].status == "Differences to review"
    assert "PRIVATE VALUE" not in repr(rows)
    assert overview(models=data, photo_verified=False)["DiffNet"].status == "Not available"
    assert overview(ocr=ocr, photo_verified=False)["OCR comparison"].status == "Not available"
    assert (
        overview(models=[*data, model("DiffNet", 0.3)])["Model comparison"].status
        == "Not available"
    )
    assert (
        overview(models=[data[0], model("TruFor", 0.9, "other")])["TruFor"].status
        == "Not available"
    )


def test_file_summary_requires_current_complete_report():
    complete = [
        ["Stored file integrity", "Consistent", "hash"],
        ["File structure", "Readable", "decoded"],
    ]
    assert (
        overview(file_report={"version": FILE_CHECK_VERSION, "checks": complete[:1]})[
            "File and provenance"
        ].status
        == "Incomplete / refresh required"
    )
    assert (
        overview(file_report={"version": FILE_CHECK_VERSION - 1, "checks": complete})[
            "File and provenance"
        ].status
        == "Incomplete / refresh required"
    )
    assert (
        overview(
            file_report={"version": FILE_CHECK_VERSION, "checks": complete}, photo_verified=False
        )["File and provenance"].status
        == "Incomplete / refresh required"
    )
    assert (
        overview(file_report={"checks": [*complete, complete[0]]})["File and provenance"].status
        == "Not available"
    )
    assert (
        overview(
            file_report={"checks": [["Stored file integrity", "Review", "mismatch"]]},
            photo_verified=False,
        )["File and provenance"].status
        == "Integrity blocked"
    )


def test_provisional_consistency_is_not_a_verified_match():
    rows = overview(
        consistency=[
            ("Administrative address", "Provisional mismatch", "private values"),
            ("NIK registry status", "Not checked", "issuer"),
        ]
    )
    assert rows["Document consistency"].status == "Review findings"
    assert "0 consistent; 1 differences" in rows["Document consistency"].observation
    assert "private values" not in repr(rows)
