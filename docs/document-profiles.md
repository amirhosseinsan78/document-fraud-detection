# Document rule profiles V1

DocumentProfile is an explicit rule adapter keyed by stored scope and rule revision. It contains a field schema, validation and consistency callables, and an OCR adapter identifier. ProfileRegistry resolves exact keys and rejects duplicates. The only installed profile is the existing Indonesian KTP-el WNI pilot; its rule revision and stored JSON format are unchanged.

The intake and repository use that profile's field validator and metadata. CaseReview exposes the stored rule revision rather than silently substituting the current one. KTP intake/resubmission and KTP admin review reject unsupported or missing profile revisions, leaving records unchanged. The Evidence Overview includes the selected scope and rule revision. This deliberately does not infer a document type or physical card version from pixels.

The existing visual TemplateRegistry remains empty. Rule support is not a verified official layout, issuer check or calibrated authenticity classifier. OCR and the intake/review widgets are still KTP-specific; a new document needs its own extraction adapter, field UI and validated rules before it is enabled. Generic file and image forensic engines need not be rewritten. No automatic migration of historical profiles, new countries, database schema change or new risk profile is introduced.
