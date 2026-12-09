from html import escape

from euroid_forensics.domain.ktp_intake import FIELDS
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
        "PNG container integrity": ("Readable", "Review"),
        "EXIF metadata": ("Present", "Not available"),
        "Image orientation": ("Observed", "Not available"),
        "Capture time": ("Observed", "Not available"),
        "Software metadata": ("Observed", "Not available"),
        "Sharpness": ("Within pilot range", "Consider retake"),
        "Lighting": ("Within pilot range", "Consider retake"),
        "Contrast": ("Within pilot range", "Consider retake"),
        "Card region quality": ("Descriptive only", "Not assessed"),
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
    "Image Forensics": {
        "JPEG compression": ("Descriptive only", "Not applicable", "Not available"),
        "Double JPEG screening": ("Descriptive only", "Not applicable", "Not available"),
        "*": ("Descriptive only", "Not available"),
    },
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
# Explain the scope of each observation, not internal decision rules or thresholds.
CONSISTENCY_HELP = {
    "NIK format": {
        "Consistent": "The identifier has a plausible local structure.",
        "Inconsistent": "The identifier has a structural discrepancy.",
        "Needs manual review": "The identifier could not be assessed reliably; consult the original document.",
    },
    "NIK and birth date": {
        "Consistent": "The local comparison found agreement with the recorded birth date.",
        "Inconsistent": "The local comparison reported a birth-date discrepancy.",
        "Needs manual review": "The birth-date comparison lacks reliable information.",
    },
    "NIK and recorded sex": {
        "Consistent": "The local comparison agrees with the recorded sex field.",
        "Inconsistent": "The local comparison reported a discrepancy with the recorded sex field.",
        "Needs manual review": "There is insufficient reliable information for the recorded-sex comparison.",
    },
    "NIK registry status": {
        "Not checked": "No authorized Dukcapil registry verification was performed. Actual issuance is unknown.",
    },
    "Birth and issue dates": {
        "Consistent": "The available birth and issuance dates are chronologically consistent.",
        "Inconsistent": "The available dates contain a chronological discrepancy.",
        "Needs manual review": "The available dates cannot support a reliable chronology assessment.",
    },
    "Administrative address": {
        "Consistent": "The recorded administrative address agrees with the local reference data.",
        "Inconsistent": "The recorded administrative address conflicts with the local reference data.",
        "Provisional mismatch": "A possible address discrepancy requires confirmation.",
        "Needs manual review": "The administrative address cannot be resolved reliably from the available information.",
    },
}
FILE_HELP = {
    "PNG container integrity": {
        "Readable": "The basic PNG container health check completed without a structural alert. This does not verify image origin or authenticity.",
        "Review": "The PNG container could not be confirmed structurally healthy. Request a readable original if necessary.",
    },
    "Stored file integrity": {
        "Consistent": "The stored file matches its recorded upload snapshot.",
        "Review": "The stored file could not be reconciled with its recorded upload snapshot.",
    },
    "File structure": {
        "Readable": "The image container and its pixel data are readable.",
        "Review": "The file container or image data could not be validated.",
    },
    "Sharpness": {
        "Within pilot range": "The photo's measured detail supports a local quality observation.",
        "Consider retake": "Insufficient visual detail may make examination difficult.",
    },
    "Lighting": {
        "Within pilot range": "The recorded lighting measurement is within the pilot quality range.",
        "Consider retake": "Illumination may limit visibility during examination.",
    },
    "Contrast": {
        "Within pilot range": "The recorded contrast measurement is within the pilot quality range.",
        "Consider retake": "Limited tonal separation may make image details difficult to examine.",
    },
    "Card region quality": {
        "Descriptive only": "Quality measurements for a candidate card area are available.",
        "Not assessed": "No usable quality assessment of the candidate card area was produced.",
    },
    "EXIF metadata": {
        "Present": "Embedded EXIF information was found; its truth is not independently verified.",
        "Not available": "No usable embedded EXIF information was found.",
    },
    "Image orientation": {
        "Observed": "An embedded display-orientation value was read.",
        "Not available": "No usable display-orientation information was found.",
    },
    "Capture time": {
        "Observed": "An embedded capture timestamp was read; its truth is not independently verified.",
        "Not available": "No usable embedded capture timestamp was found.",
    },
    "Software metadata": {
        "Observed": "Embedded software information was read; it does not establish editing history.",
        "Not available": "No usable embedded software information was found.",
    },
}
ROW_SCOPES = {
    "Document Consistency": {
        "NIK format": "Local identifier plausibility; not confirmation of registry issuance.",
        "NIK and birth date": "Consistency of the birth-date information; not identity verification.",
        "NIK and recorded sex": "Consistency of recorded document information; not verification of the person.",
        "NIK registry status": "Official issuance requires an authorized independent source.",
        "Birth and issue dates": "Chronology of the recorded dates; not official issuance verification.",
        "Administrative address": "Offline administrative reference comparison; not proof of residence.",
    },
    "File checks": {
        "Stored file integrity": "Integrity of the stored upload snapshot.",
        "File size": "Availability of a supported file for examination.",
        "Stored photo": "Availability of the original saved photo.",
        "File format": "Observed image container and dimensions.",
        "File structure": "Whether the image can be decoded and read.",
        "PNG container integrity": "Basic PNG container integrity; independent of image authenticity.",
        "EXIF metadata": "Presence of embedded camera or image metadata.",
        "Image orientation": "Recorded display orientation, if available.",
        "Capture time": "Recorded capture timestamp; not independently verified.",
        "Software metadata": "Recorded software information; not independently verified.",
        "Sharpness": "Visual detail and readability of the photograph.",
        "Lighting": "Exposure and illumination of the photograph.",
        "Contrast": "Tonal separation and visibility of image detail.",
        "Card region quality": "Image quality of a possible card region; not a verified boundary.",
        "Signed provenance (C2PA)": "Cryptographic content provenance, not identity or issuer verification.",
    },
    "Image Forensics": {
        "JPEG compression": "Exploratory compression observations.",
        "Double JPEG screening": "Exploratory compression-history observations.",
        "Error level analysis": "Exploratory image residual observations.",
        "Noise inconsistency": "Exploratory image noise observations.",
        "Copy-move screening": "Exploratory repeated-content observations.",
        "Resampling screening": "Exploratory spatial-pattern observations.",
    },
    "AI model results": {
        "DiffNet": "Experimental image-analysis response from DiffNet.",
        "TruFor": "Experimental image-analysis response from TruFor.",
    },
    "Evidence Overview": {
        "Upload snapshot": "Source-image availability and integrity.",
        "File and provenance": "Summary of file and signed-provenance observations.",
        "Photo quality": "Summary of photograph readability observations.",
        "Card region quality": "Quality of a possible card region.",
        "Classical image analysis": "Summary of exploratory image measurements.",
        "OCR comparison": "Summary of text-extraction and comparison evidence.",
        "Document consistency": "Summary of offline consistency observations.",
        "DiffNet": "Available experimental DiffNet evidence.",
        "TruFor": "Available experimental TruFor evidence.",
        "Model comparison": "Descriptive comparison of available model responses.",
        "Visual validation": "Availability of a possible document outline.",
        "Official verification": "Authorized issuer or registry verification.",
    },
    "Document Preview": {"Source image": "Availability and integrity of the submitted image."},
    "Visual validation": {
        "Visual geometry": "Possible document outline, not a verified physical document."
    },
}
OCR_TOPICS = {
    "NIK": "national identifier",
    "Nama lengkap": "full name",
    "Tempat lahir": "birthplace",
    "Tanggal lahir": "birth date",
    "Jenis kelamin": "recorded sex",
    "Alamat": "street address",
    "Provinsi": "province",
    "Kabupaten / Kota": "regency or city",
    "Kecamatan": "district",
    "Kelurahan / Desa": "village",
    "RT": "neighborhood field",
    "RW": "community field",
    "Tempat terbit": "issue place",
    "Tanggal terbit": "issue date",
    "Pekerjaan": "occupation",
    "Status perkawinan": "marital status",
    "Gol. Darah": "blood group",
    "Agama": "religion field",
    "Kewarganegaraan": "nationality",
    "Berlaku Hingga": "validity field",
}


LIMIT = "Local evidence only. No status alone proves document authenticity."


def explanation(section, name, status):
    if section == "Document Consistency":
        specific = CONSISTENCY_HELP.get(name, {}).get(status)
        if specific:
            return specific
    if section == "File checks":
        specific = FILE_HELP.get(name, {}).get(status)
        if specific:
            return specific
    if section == "OCR Comparison":
        topic = OCR_TOPICS.get(name, name)
        descriptions = {
            "Match": f"The extracted {topic} agrees with the submitted value.",
            "Match (format only)": f"The compared {topic} agrees after formatting normalization.",
            "Mismatch": f"The extracted {topic} differs from the submitted value.",
            "Accepted OCR reading": f"A {topic} reading was accepted without a submitted comparison value.",
            "Needs manual review": f"The {topic} reading needs confirmation by the reviewer.",
            "No value detected": f"No usable {topic} reading was extracted.",
            "No optional value to compare": f"No usable optional {topic} was supplied or read.",
            "Not checked": f"The {topic} comparison has not been performed.",
        }
        if status in descriptions:
            return descriptions[status]
    scope = ROW_SCOPES.get(section, {}).get(name)
    if section == "Image Forensics" and scope:
        if status == "Descriptive only":
            return scope + " A measurement is available, not a fraud verdict."
        if status == "Not available":
            return scope + " No usable measurement was produced."
        if status == "Not applicable":
            return scope + " This analysis does not apply to this input."
    generic = STATUS_HELP.get(status, "See the recorded observation and limitations.")
    if section in ("File checks", "AI model results", "Evidence Overview") and scope:
        return scope + " " + generic
    return generic


def row_guide(section, name, current):
    mapping = ROW_STATES.get(section, {})
    possible = mapping.get(name, mapping.get("*", ()))
    if section == "OCR Comparison":
        field = next((f for f in FIELDS if f.label == name), None)
        if field is not None and field.required:
            possible = tuple(s for s in possible if s != "No optional value to compare")
    states = tuple(dict.fromkeys((*possible, current)))
    scope = ROW_SCOPES.get(section, {}).get(name)
    lines = []
    for state in states:
        label = escape(state)
        if state == current:
            label = "<b>&#9658; " + label + " (current)</b>"
        else:
            label = "<b>" + label + "</b>"
        lines.append(label + ": " + escape(explanation(section, name, state)))
    return (
        '<div style="white-space:normal;max-width:420px;">'
        + "<b>"
        + escape(name)
        + "</b><br>"
        + (escape(scope) + "<br>" if scope else "")
        + "<b>Current result: "
        + escape(current)
        + "</b><br>"
        + escape(explanation(section, name, current))
        + "<hr><b>All possible results</b><br>"
        + "<br>".join(lines)
        + "<hr>"
        + escape(LIMIT)
        + "</div>"
    )


def apply_row_help(table, row, result_column, section):
    check = table.item(row, 0)
    result = table.item(row, result_column)
    if check is None or result is None:
        return
    name, status = check.text(), result.text()
    check.setToolTip(row_guide(section, name, status))
    check.setWhatsThis(check.toolTip())
    # Keep the result's existing icon and accessible description intact.
    result.setToolTip(check.toolTip())


def apply_label_help(icon, label, section, name, status):
    icon.setPixmap(status_icon(icon, ReviewMark.COMPLETE).pixmap(16, 16))
    icon.setToolTip(row_guide(section, name, status))
    icon.setAccessibleName(name + " possible results")
    label.setToolTip(icon.toolTip())
