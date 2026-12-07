# Research risk assessment

The KTP-el AI model panel includes a separate research decision-support assessment. Without an independently evaluated profile the status is Inconclusive, not Low or High. Raw model scores are not probabilities. Low, Medium, High and Critical are review priorities, never an automatic approval, rejection or confirmed forgery. Independent verification is required for an authenticity decision.

## Offline workflow

Collect authorized, labelled research samples independently of the detector predictions. Keep images local; the calibration utility accepts only a CSV of pseudonymous groups, source digests and model scores, not document images. Use a separate dataset and protocol for every change in model checkpoint, preprocessing, capture population or document scope. Each row must represent an independent source group; related or augmented images must not be split between train, validation and test. Use one representative per group. Ground truth label 1 means known digital alteration, 0 means known unaltered image, not genuine identity.

CSV columns: group,source_sha256,scope,split,label,DiffNet,TruFor,DiffNet_sha256,TruFor_sha256. Scope is IDN/KTP-el WNI, splits are train/validation/test, scores are raw 0–1. All records must have the same checkpoints. The tool rejects repeated groups and digests, missing classes, and invalid values. It cannot independently verify the truth of supplied labels or independence of sources.

Install the optional calibration dependency using the project's Python environment (uv pip install --python .venv/Scripts/python.exe -e ".[calibration]"). Run:

    python -m euroid_forensics.fraud_detection.calibration scores.csv candidate.json --low-miss-target TARGET --high-false-alert-target TARGET --critical-false-alert-target TARGET

Choose explicit numerical error targets (fractions) with a qualified reviewer before evaluating. The critical false-alert target must be stricter than the high target. The model fits a nonnegative-coefficient logistic score fusion on train; validation selects distinct cutoffs using one-sided 95% Wilson upper bounds for false low classifications among altered samples and false high/critical alerts among unaltered samples. The untouched test must satisfy the same bounds and contain useful alert and low bands. The profile records measured counts, error bounds and detection rates; the fusion index is not a calibrated probability. The bounds are individual, not simultaneous, and assume independent representative samples. Repeated selection on the test set invalidates its independence.

No real evaluation data or policy targets are bundled. Synthetic tests verify mechanics only. A reviewer must examine the dataset, error rates, subgroup performance, deployment conditions and candidate profile before explicitly copying the candidate into the local administrator-controlled configuration at %LOCALAPPDATA%/EuroID Forensics/risk-profile.json (not in Git). Do not deploy a synthetic test profile. If the checkpoint or scope changes, invalidate and re-evaluate the profile; the runtime checks checkpoint hashes, but cannot detect every change in upstream code, preprocessing or population. Never rely on the result as the sole decision criterion.

The latest assessment is stored with its source-bound model summary and profile digest. Previous reports are not silently reclassified; rerun after a reviewed profile is activated. Old reports without assessment remain Inconclusive. Existing manual decisions are not changed. No sample images or operational risk profile are uploaded.
