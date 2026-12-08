# Investigation Report V1

Open a case, select Evidence Overview, and choose Investigation report after loading or processing completes. The read-only preview is generated from the same source-bound evidence rows displayed in the overview, with the selected OCR source, AI assessment, case revision, image SHA-256, rule profile and workflow status. The generation time and recorded manual decision time are included. A decision saved in the open review updates the report's case status and timestamp.

Select Save new local text report to export a UTF-8 .txt file. Existing files are never overwritten. The report omits document photos, field values, forensic maps and free-text decision reasons. Case IDs and source hashes are still sensitive; use authorized storage only.

This is a snapshot of the local review, not a complete history, immutable audit trail, or calibrated authenticity verdict. It does not include per-engine execution timestamps or an evidence chain signature. Official verification remains unavailable. No new database table or risk threshold is introduced.
