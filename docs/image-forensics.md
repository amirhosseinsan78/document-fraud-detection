# Image forensics: research and evaluation plan (2026-12-07)

## Scope and current implementation

The KTP admin **File checks** tab compares the stored file with its upload snapshot using
SHA-256. A matching file is checked for JPEG or PNG format, supported dimensions and frame
count, full pixel decoding, container integrity, and metadata presence. The admin sees the
failure reason in the case even when the preview is unavailable. Running the checks saves
the report locally for the current case revision. Older reports can be rerun with the full
validation. Missing metadata is an observation.
Local model analysis has its own **AI model results** tab with model controls, progress
and visualization maps.

For a verified KTP photo, **File checks** also reports sharpness, lighting, and contrast
using the local acquisition-quality checks. A **Consider retake** row describes the
observation and gives a concrete capture suggestion. The measurements use the whole photo,
including the background, and use provisional thresholds. Retake requests are an admin
decision. Rerun a previously saved file report to add the quality results.

The metadata rows display the stored orientation, EXIF capture time and its UTC offset
when available, and the software label from EXIF or PNG. Missing or unreadable values are
reported as observations. Capture time comes from `DateTimeOriginal`, with no time zone
inferred from the workstation or file dates. The report displays these selected fields
without including EXIF GPS coordinates or camera serial numbers.

### C2PA signature verification

**Signed provenance (C2PA)** validates the embedded active manifest and its binding to
the original stored JPEG or PNG using the C2PA Python SDK. The report distinguishes
**Unsigned**, **Valid signature**, **Signer untrusted**, and **Invalid signature**.
It shows **Not verified** when the verifier cannot complete the check, including for a
manifest available only remotely. A result concerns the photo's signed provenance.
The admin decides whether to approve a case.

The app ships the official [C2PA claim-signing and timestamp trust lists](https://github.com/c2pa-org/conformance-public/tree/f4ee91501001285083b3fdded4cc1785c134a954/trust-list)
as local PEM snapshots. C2PA checks use the two trust lists for their respective roles.
Remote manifest and OCSP fetching are disabled. Updating the SDK or the trust lists
requires updating the local installation. Rerun **Run local file checks** on an older
report to verify the same stored photo with C2PA.

## Candidate tools

- DiffNet (ECCV 2026): document manipulation localization; evaluate published code/weights and license before installing: https://github.com/Mohamed-Dhouib/DiffNet and https://doi.org/10.1007/978-3-032-37196-6_7 . Retrieved release documentation was inconsistent across snapshots; verify actual release contents.
- TruFor (CVPR 2023): generic manipulation localization and reliability evidence; verify code and weights usage rights: https://github.com/grip-unina/TruFor
- DTD / DocTamper (CVPR 2023): document text manipulation detection: https://github.com/qcf-568/DocTamper
- DCL-Net (2026): another document-specific research candidate: https://github.com/media-sec-lab/DCLNet
- ForensicHub (NeurIPS 2025): evaluation framework: https://github.com/scu-zjz/ForensicHub
- DocForge-Bench (2026): external evaluation and calibration concerns: https://arxiv.org/abs/2603.01433
- FantasyID (2025): synthetic identity document research dataset; verify dataset license and access terms: https://arxiv.org/abs/2507.20808
- AIForge-Doc (2026): supplementary document benchmark: https://arxiv.org/abs/2602.20569

## Acceptance requirements

Evaluate licensed models in isolated local environments on authorized synthetic or explicitly consented datasets, with held-out evaluation by document family and capture source. Measure false positives, false negatives, localization quality, uncertainty, runtime and peak memory; do not infer KTP accuracy from published aggregate metrics. Retain model/version and source hash in the eventual audit record, and keep automated observations separate from manual decision. Model evidence must not trigger automatic approval or rejection. Validate signed provenance with a supported C2PA verifier and trust policy before describing a signature as verified. Checkpoint provenance, license, and integrity must be reviewed before execution. Do not upload identification documents to third-party demos.

Observed connected workstation: GTX 1060 6 GiB. Initial learned-model evaluation used isolated environments.

## Implementation update

Both model adapters have passed real synthetic-image inference on the local CPU (DiffNet via WSL2, TruFor via its Windows environment). The admin UI exposes fixed-scale visual maps without automatic decisions and saves only the latest summary for each report type and case revision. Raw float maps are transient; compressed 8-bit visualization maps are saved locally and restored after reopening. Older summary-only reports require one rerun. SQLite migration advances the case database to schema 6. No external document service is used; operational accuracy and server deployment remain unvalidated.

Visualization cache: the latest maps are saved atomically with each model summary, bound to case revision, source hash, checkpoint hash and dimensions. Cache decompression is bounded and checked by a payload digest. Cached maps use the fixed 0–1 display scale at 8-bit precision, not raw numerical evidence; they are not exported or uploaded. The model selector lists both engines even when no maps are available. Opacity is only enabled in overlay mode.


## Descriptive tamper signal scale

The admin view displays each valid source-bound model image score multiplied by 100 and the strongest available score (maximum, not a fusion or probability), alongside model coverage. Missing, failed, invalid or mismatched results do not count as zero. This is a descriptive experimental display, not a calibrated fraud risk or a threshold-based verdict. Operational risk categories require independent authorized KTP validation, calibration, error-rate measurement and a documented human-review policy. Opacity only applies to the overlay view; independent localization and reliability maps are not modified by the slider.
