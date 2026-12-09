from html import escape

from euroid_forensics.ui.review_marks import ReviewMark, status_icon

# User-facing descriptions only. Never used to calculate or change an outcome.
STATUS_HELP = {
    "Match": "The extracted text agrees with the submitted field.",
    "Match (format only)": "The text agrees after limited formatting normalization.",
    "Mismatch": "The extracted and submitted values differ. Review the source.",
    "Needs manual review": "There is not enough reliable evidence for a clear local result.",
    "Accepted OCR reading": "A reading was accepted, but no submitted value was compared.",
    "Read by OCR only": "A reading was extracted without a submitted value to compare.",
    "No value detected": "No usable text was extracted for this field.",
    "No optional value to compare": "Neither source provided a usable optional value.",
    "Not checked": "This check was not performed; no conclusion is available.",
    "Consistent": "The available information agrees with this local check.",
    "Inconsistent": "The available information conflicts with this local check.",
    "Provisional mismatch": "A possible conflict needs confirmation before a conclusion.",
    "Review": "A finding requires manual attention.",
    "Present": "The file contains embedded metadata. Presence alone does not establish its accuracy.",
    "Observed": "Information was read from the file; this is not a verification verdict.",
    "Readable": "The image file was successfully opened and decoded.",
    "Within pilot range": "The measured image quality is within the current pilot range.",
    "Consider retake": "Image quality may limit review; consider requesting a clearer photo.",
    "Descriptive only": "A measurement is available, but it is not a validated fraud decision.",
    "Not applicable": "This analysis does not apply to the available input.",
    "Not available": "There is no usable result for this check.",
    "Not run": "This analysis has not been executed.",
    "Not verified": "Verification could not be completed; consult the recorded reason.",
    "Unsigned": "No embedded C2PA credentials were found. This is not evidence of forgery.",
    "Valid signature": "The signature and image binding validated with a trusted signer, not proof of document authenticity.",
    "Signer untrusted": "The signature validated but the signer is outside the local trust list.",
    "Invalid signature": "Signature or content binding validation failed; review the evidence.",
    "Scored": "A model returned a usable experimental response, not an authenticity decision.",
    "Invalid score": "The model response could not be used for this image.",
    "Not configured": "The local model runtime or weights are unavailable.",
    "Not completed": "The model execution did not produce a usable result.",
    "Experimental result": "An experimental model response is available; it is not a probability of fraud.",
    "Verified snapshot": "The stored image matches the saved upload and opens; issuance is not verified.",
    "Unavailable / integrity review": "The stored source could not be verified or opened.",
    "No file alerts": "The completed file checks reported no alert; authenticity remains unverified.",
    "Incomplete / refresh required": "The saved report is incomplete or needs refreshing.",
    "Integrity blocked": "The stored source failed an integrity check.",
    "High provenance alert": "A signed provenance discrepancy needs expert review.",
    "Replacement needed": "The source file needs replacement or further review.",
    "Provenance review": "The provenance finding needs further review.",
    "Photo quality review": "Photo quality may limit the examination.",
    "Pilot checks available": "The pilot image quality checks are available.",
    "Not assessed / incomplete": "The analysis has not produced all necessary observations.",
    "Not assessed": "This analysis has not produced a usable observation.",
    "Review findings": "Review the underlying observations before making a decision.",
    "Source mismatch": "The stored analysis is not bound to this source image.",
    "Differences to review": "Some compared values require manual review.",
    "Observations available": "Local observations are available; they do not establish authenticity.",
    "Candidate only": "A possible outline was found, not a verified document boundary.",
    "No candidate": "No usable outline was found; this does not establish forgery.",
    "Inconclusive": "Available evidence does not support a conclusive assessment.",
    "Low": "A local assessment category, not proof of authenticity.",
    "Medium": "A local assessment category requiring review.",
    "High": "A local assessment category requiring review.",
    "Critical": "A local assessment category requiring review.",
    "No alert": "This individual check reported no alert.",
    "Informational": "The observation is provided for context, not a verdict.",
    "Unverified": "Verification was not completed.",
}

# These are presentation labels, not decision rules.
ROW_STATES = {
    "Document Consistency": {
        "NIK registry status": ("Not checked",),
        "Administrative address": (
            "Consistent",
            "Inconsistent",
            "Provisional mismatch",
            "Needs manual review",
        ),
        "*": ("Consistent", "Inconsistent", "Needs manual review"),
    },
    "File checks": {
        "Signed provenance (C2PA)": (
            "Unsigned",
            "Valid signature",
            "Signer untrusted",
            "Invalid signature",
            "Not verified",
            "Not run",
        ),
        "Stored file integrity": ("Consistent", "Review"),
        "File size": ("Review",),
        "Stored photo": ("Review",),
        "File format": ("Observed",),
        "File structure": ("Readable", "Review"),
        "EXIF metadata": ("Present", "Not available"),
        "Image orientation": ("Observed", "Not available"),
        "Capture time": ("Observed", "Not available"),
        "Software metadata": ("Observed", "Not available"),
        "Sharpness": ("Within pilot range", "Consider retake"),
        "Lighting": ("Within pilot range", "Consider retake"),
        "Contrast": ("Within pilot range", "Consider retake"),
        "Card region quality": ("Descriptive only", "Not available"),
    },
    "OCR Comparison": {
        "*": (
            "Match",
            "Match (format only)",
            "Mismatch",
            "Accepted OCR reading",
            "Needs manual review",
            "No value detected",
            "No optional value to compare",
            "Not checked",
        ),
    },
    "Image Forensics": {"*": ("Descriptive only", "Not applicable", "Not available")},
    "AI model results": {"*": ("Scored", "Invalid score", "Not configured", "Not completed")},
    "Evidence Overview": {
        "Upload snapshot": ("Verified snapshot", "Unavailable / integrity review"),
        "File and provenance": (
            "No file alerts",
            "Incomplete / refresh required",
            "Integrity blocked",
            "High provenance alert",
            "Replacement needed",
            "Provenance review",
            "Photo quality review",
            "Not available",
        ),
        "Photo quality": ("Consider retake", "Pilot checks available", "Not assessed / incomplete"),
        "Card region quality": ("Descriptive only", "Not available", "Not assessed"),
        "Classical image analysis": ("Review findings", "Not available"),
        "OCR comparison": (
            "Source mismatch",
            "Differences to review",
            "Observations available",
            "Not available",
        ),
        "Document consistency": ("Review findings", "Observations available", "Not available"),
        "DiffNet": ("Experimental result", "Not available"),
        "TruFor": ("Experimental result", "Not available"),
        "Model comparison": ("Descriptive only", "Not available"),
        "Visual validation": ("Candidate only", "No candidate", "Not available"),
        "Official verification": ("Not checked",),
    },
    "Document Preview": {
        "*": ("Verified snapshot", "Unavailable / integrity review", "Not checked")
    },
    "Visual validation": {"*": ("Candidate only", "No candidate", "Not available")},
}
LIMIT = "Local evidence only. No status alone proves document authenticity."


def explanation(status):
    return STATUS_HELP.get(status, "See the recorded observation and limitations.")


def row_guide(section, name, current):
    mapping = ROW_STATES.get(section, {})
    possible = mapping.get(name, mapping.get("*", ()))
    # Preserve unknown/legacy observed labels without inventing alternative results.
    states = tuple(dict.fromkeys((*possible, current)))
    lines = []
    for state in states:
        label = escape(state)
        if state == current:
            label += " (current)"
        lines.append("<b>" + label + "</b>: " + escape(explanation(state)))
    return (
        "<b>"
        + escape(name)
        + " - possible results</b><br>"
        + "<br>".join(lines)
        + "<br><br>"
        + escape(LIMIT)
    )


def result_tip(name, status):
    return (
        "<b>"
        + escape(name)
        + ": "
        + escape(status)
        + "</b><br>"
        + escape(explanation(status))
        + "<br><br>"
        + escape(LIMIT)
    )


def apply_row_help(table, row, result_column, section):
    check = table.item(row, 0)
    result = table.item(row, result_column)
    if check is None or result is None:
        return
    name, status = check.text(), result.text()
    check.setIcon(status_icon(table, ReviewMark.COMPLETE))
    check.setToolTip(row_guide(section, name, status))
    check.setWhatsThis(check.toolTip())
    # Keep the result's existing icon and accessible description intact.
    result.setToolTip(result_tip(name, status))


def apply_label_help(icon, label, section, name, status):
    icon.setPixmap(status_icon(icon, ReviewMark.COMPLETE).pixmap(16, 16))
    icon.setToolTip(row_guide(section, name, status))
    icon.setAccessibleName(name + " possible results")
    label.setToolTip(result_tip(name, status))
