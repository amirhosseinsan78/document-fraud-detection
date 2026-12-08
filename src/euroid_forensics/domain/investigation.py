"""Plain-text, local investigation snapshots of already displayed evidence."""

import errno
import os
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

REPORT_VERSION = 1


def build_investigation_report(case, evidence, *, ocr_source, model_level, generated_at=None):
    """Summarize the current reviewed revision, without document values or free text."""
    generated_at = generated_at or datetime.now(timezone.utc)
    lines = [
        "EuroID Forensics | Investigation Report",
        f"Report schema: {REPORT_VERSION}",
        f"Generated (UTC): {generated_at.astimezone(timezone.utc).isoformat()}",
        "",
        "CASE SNAPSHOT",
        f"Case ID: {case.case_id}",
        f"Revision: {case.revision}",
        f"Upload SHA-256: {case.image_sha256}",
        f"Rule profile: {case.profile}",
        f"Rule revision: {case.profile_revision or 'Unavailable'}",
        f"Workflow status: {case.status}",
        f"Decision recorded (UTC): {case.decided_at or 'Not recorded'}",
        "Decision reason omitted; see the local case record.",
        f"Selected OCR source: {ocr_source}",
        f"AI review assessment: {model_level}",
        "",
        "LOCAL EVIDENCE",
    ]
    for row in evidence:
        lines.extend(
            [
                "",
                f"{row.section} | {row.status}",
                f"Source: {row.source}",
                f"Observation: {row.observation}",
                f"Limitation: {row.limitation}",
            ]
        )
    lines.extend(
        [
            "",
            "SCOPE AND LIMITATIONS",
            "This is a point-in-time summary of displayed local evidence, not an immutable audit log.",
            "Model responses are not probabilities of fraud. No combined authenticity verdict is made.",
            "Legal issuance, identity and physical security features are not independently verified.",
            "Document images, field values, localization maps and free-text decision reasons are omitted.",
            "Case identifiers and image hashes remain sensitive; keep this report within authorized storage.",
        ]
    )
    return "\n".join(lines) + "\n"


def save_report(path, report):
    """Write a new local text file without overwriting any existing file."""
    path = Path(path)
    if path.suffix.lower() != ".txt":
        raise ValueError("Choose a .txt report filename.")
    if os.path.lexists(path):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), path)

    stream = NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=path.parent,
        prefix=".investigation-",
        suffix=".tmp",
        delete=False,
    )
    staged = Path(stream.name)
    try:
        try:
            stream.write(report)
        except BaseException:
            with suppress(OSError):
                stream.close()
            raise
        stream.close()
        # Publish only a complete report, with an atomic no-replace operation.
        if os.name == "nt":
            staged.rename(path)
        else:
            path.hardlink_to(staged)
    finally:
        with suppress(OSError):
            staged.unlink(missing_ok=True)
