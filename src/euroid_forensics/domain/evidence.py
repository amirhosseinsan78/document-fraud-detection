"""Source-bound evidence overview, not a document-authenticity classifier."""

from dataclasses import dataclass

from euroid_forensics.document_validation.visual import describe_geometry
from euroid_forensics.domain.ktp_intake import FIELDS
from euroid_forensics.fraud_detection.classical import validated_rows
from euroid_forensics.fraud_detection.provenance import FILE_CHECK_VERSION, summarize_file_checks
from euroid_forensics.fraud_detection.score_summary import summarize_scores
from euroid_forensics.ocr.ktp import FORMAT_MATCH, MATCH, MISMATCH, OCR_ONLY


@dataclass(frozen=True)
class EvidenceRow:
    section: str
    source: str
    status: str
    observation: str
    limitation: str


def _checks(report):
    checks = report.get("checks") if isinstance(report, dict) else None
    if not isinstance(checks, list) or not checks:
        return []
    if not all(
        isinstance(row, (list, tuple))
        and len(row) == 3
        and all(isinstance(value, str) for value in row)
        for row in checks
    ):
        return []
    return checks if len({row[0] for row in checks}) == len(checks) else []


def aggregate_evidence(
    *,
    source_sha256,
    photo_verified,
    ocr=None,
    ocr_source="Submission OCR",
    ocr_binding=None,
    ocr_only_address_count=0,
    consistency=(),
    file_report=None,
    models=(),
    visual_report=None,
    classical_report=None,
    include_classical=False,
    image_width=None,
    image_height=None,
):
    """Summarize already selected, revision-bound local reports.

    The caller verifies the photo and selects reports from that case revision.
    No personally identifying field values, score fusion or decision is emitted.
    """
    usable = bool(source_sha256 and photo_verified)
    rows = [
        EvidenceRow(
            "Upload snapshot",
            "Document Preview",
            "Verified snapshot" if usable else "Unavailable / integrity review",
            "Stored bytes match the upload and decode."
            if usable
            else "Cannot establish a usable source image.",
            "Snapshot integrity is not proof of original issuance.",
        )
    ]
    checks = _checks(file_report)
    if checks:
        summary = summarize_file_checks(
            checks,
            version=file_report.get("version"),
            binding_mismatch=file_report.get("c2pa_binding_mismatch") is True,
        )
        current = file_report.get("version") == FILE_CHECK_VERSION
        complete = ("Stored file integrity", "Consistent") in [(r[0], r[1]) for r in checks] and (
            "File structure",
            "Readable",
        ) in [(r[0], r[1]) for r in checks]
        status = summary.priority
        if status == "No file alerts" and not (usable and complete and current):
            status = "Incomplete / refresh required"
        rows.append(
            EvidenceRow(
                "File and provenance",
                "File checks",
                status,
                f"{len(checks)} recorded checks; C2PA: {summary.c2pa_status}.",
                "Metadata and signatures have limited scope. "
                + ("" if current else "Older report; rerun checks."),
            )
        )
    else:
        rows.append(
            EvidenceRow(
                "File and provenance",
                "File checks",
                "Not available",
                "No usable file report.",
                "Run local file checks.",
            )
        )
    quality = [r for r in checks if r[0] in {"Sharpness", "Lighting", "Contrast"}]
    rows.append(
        EvidenceRow(
            "Photo quality",
            "File checks",
            "Consider retake"
            if any(r[1] == "Consider retake" for r in quality)
            else "Pilot checks available"
            if usable and len(quality) == 3 and all(r[1] == "Within pilot range" for r in quality)
            else "Not assessed / incomplete",
            f"{len(quality)} of 3 quality checks recorded.",
            "Whole-photo measurements; not a guarantee of readable card details.",
        )
    )
    if include_classical:
        card = next((r for r in checks if r[0] == "Card region quality"), None)
        rows.append(
            EvidenceRow(
                "Card region quality",
                "File checks",
                card[1] if usable and card else "Not assessed",
                card[2] if usable and card else "Run current file checks.",
                "Candidate outline only; not a verified card boundary.",
            )
        )
        results = validated_rows(classical_report, source_sha256 if usable else None)
        rows.append(
            EvidenceRow(
                "Classical image analysis",
                "Image Forensics",
                "Descriptive only" if results else "Not available",
                f"{sum(r['status'] == 'Descriptive only' for r in results)}/{sum(r['status'] != 'Not applicable' for r in results)} applicable measurements; inspect individual results."
                if results
                else "Run classical image analysis.",
                "Uncalibrated, overlapping signals; no independent fraud verdict.",
            )
        )
    fields = (
        ocr.get("fields", {})
        if usable and isinstance(ocr, dict) and ocr_binding != "Source mismatch"
        else {}
    )
    fields = fields if isinstance(fields, dict) else {}
    known = [fields[f.key].get("status") for f in FIELDS if isinstance(fields.get(f.key), dict)]
    matches = sum(s in (MATCH, FORMAT_MATCH) for s in known)
    differences = known.count(MISMATCH)
    only_ocr = known.count(OCR_ONLY)
    rows.append(
        EvidenceRow(
            "OCR comparison",
            ocr_source,
            "Source mismatch"
            if ocr_binding == "Source mismatch"
            else "Differences to review"
            if differences
            else "Observations available"
            if known
            else "Not available",
            f"{matches} matches; {differences} differences; {only_ocr} OCR-only; "
            f"{len(FIELDS) - matches - differences - only_ocr} other / unconfirmed fields.",
            "Text agreement is not proof of authenticity; confirm readings on the photo."
            + (f" {ocr_binding}." if ocr_binding else ""),
        )
    )
    # Do not count registry checks as local consistency or repeat individual field values.
    local = [r[1] for r in consistency if usable and r[0] != "NIK registry status"]
    conflicts = sum(s in ("Inconsistent", "Provisional mismatch") for s in local)
    consistent = local.count("Consistent")
    rows.append(
        EvidenceRow(
            "Document consistency",
            ocr_source + " / Document Consistency",
            "Review findings"
            if conflicts
            else "Observations available"
            if local
            else "Not available",
            f"{consistent} consistent; {conflicts} differences (including provisional); "
            f"{len(local) - consistent - conflicts} other / unconfirmed.",
            "Offline field rules only; provisional results require confirmation."
            + (
                f" {ocr_only_address_count} address inputs are OCR-only, not confirmed form matches."
                if ocr_only_address_count and usable
                else ""
            ),
        )
    )
    scores = summarize_scores(models, source_sha256 if usable else None)
    for name in ("DiffNet", "TruFor"):
        score = scores["scores"].get(name)
        rows.append(
            EvidenceRow(
                name,
                "AI model results",
                "Experimental result" if score is not None else "Not available",
                f"Raw response {score:.2f}/100."
                if score is not None
                else "No unique valid source-matched score.",
                "Review localization maps; raw response is not a probability.",
            )
        )
    spread = scores["spread"]
    rows.append(
        EvidenceRow(
            "Model comparison",
            "AI model results",
            "Descriptive only" if spread is not None else "Not available",
            f"Raw score gap: {spread:.2f} points."
            if spread is not None
            else "Two valid scores required.",
            "No validated disagreement cutoff; agreement does not establish authenticity.",
        )
    )
    visual_status, visual_observation, _ = describe_geometry(
        visual_report, source_sha256 if usable else None, image_width, image_height
    )
    rows.extend(
        [
            EvidenceRow(
                "Visual validation",
                "Visual validation",
                visual_status,
                visual_observation,
                "Geometry only. No validated document template or security-feature check.",
            ),
            EvidenceRow(
                "Official verification",
                "Authorized issuer",
                "Not checked",
                "No registry verification performed.",
                "Requires an authorized independent source.",
            ),
        ]
    )
    return tuple(rows)
