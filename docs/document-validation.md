# Document validation V2

The KTP review selects rule inputs through validation_context.py. Only comparable readings from known profile fields with a supplied form value enter the ordinary consistency checks. OCR-only address candidates remain separate and are described as OCR-only, even where a reference lookup returns a unique path. Missing and ambiguous readings do not become confirmed matches. The review panel reports the number of comparable inputs and OCR-only address inputs. These are coverage counts, not a fraud probability.

New administrator OCR runs retain the original image SHA-256; the repository rejects an explicitly mismatched OCR source on submission or admin save. On reopening a case, explicitly mismatched OCR reports are excluded from the comparison and rule inputs, and the overview identifies the mismatch. Older reports without an embedded hash retain their existing database revision association and are identified as legacy; rerun OCR for an explicit source hash. A matching hash is a source-binding check, not proof of OCR correctness, document authenticity or issuance.

No new issuer verification, operational risk profile, legal decision or automatic approval/rejection is introduced. Existing local address-reference semantics remain unchanged. The rule selection is isolated and tested separately from the UI.
