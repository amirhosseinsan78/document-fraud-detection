"""Select local rule inputs from revision-bound OCR observations."""

from dataclasses import dataclass

from euroid_forensics.document_validation.indonesia_regions import ADDRESS_LEVELS
from euroid_forensics.ocr.ktp import (
    FORMAT_MATCH,
    MATCH,
    NO_COMPARABLE_SUBMITTED,
    OCR_ONLY,
    UNCERTAIN,
)


def select_ocr_report(report, source_sha256):
    """Keep legacy revision-bound reports, but never use an explicitly wrong source."""
    if not isinstance(report, dict):
        return {}, "No OCR report"
    if "source_image_sha256" not in report:
        return report, "Revision-bound legacy OCR; no explicit source hash"
    if not source_sha256 or report["source_image_sha256"] != source_sha256:
        return {
            "note": "OCR source hash mismatch. Rerun OCR on the saved photo."
        }, "Source mismatch"
    return report, "OCR source hash matches"


@dataclass(frozen=True)
class ValidationInputs:
    comparable: dict[str, str]
    provisional_address: dict[str, str]


def select_validation_inputs(fields, checks, field_keys):
    """Do not turn OCR-only or uncertain readings into confirmed field agreement."""
    fields = fields if isinstance(fields, dict) else {}
    checks = checks if isinstance(checks, dict) else {}
    comparable = {}
    for key in field_keys:
        entry = fields.get(key)
        check = checks.get(key)
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("value"), str)
            or not entry["value"].strip()
            or not isinstance(check, dict)
            or check.get("status") not in (MATCH, FORMAT_MATCH)
        ):
            continue
        value = check.get("normalized") or check.get("value")
        if isinstance(value, str) and value.strip():
            comparable[key] = value
    provisional = {}
    for key, _ in ADDRESS_LEVELS:
        entry = fields.get(key)
        check = checks.get(key)
        if (
            not isinstance(entry, dict)
            or entry.get("value")
            or entry.get("state") not in ("Unreadable", "not supplied")
            or not isinstance(check, dict)
        ):
            continue
        reliable_only = check.get("status") == OCR_ONLY or (
            check.get("status") == UNCERTAIN and check.get("reason") == NO_COMPARABLE_SUBMITTED
        )
        value = check.get("value")
        if reliable_only and isinstance(value, str) and value.strip():
            provisional[key] = value
    return ValidationInputs(comparable, provisional)
