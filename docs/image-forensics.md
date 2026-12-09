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

## File checks review criteria for the KTP pilot

File checks applies these rules to the stored photo and its case revision. The tab shows
the highest review priority beside the C2PA state. The table shows each affected row's
priority and evidence. The case decision remains with the admin.

| Finding | Review priority and action |
| --- | --- |
| Stored SHA-256 differs from the upload snapshot | **Integrity blocked.** Pause use of the stored photo and investigate the discrepancy with the recorded upload. |
| C2PA validator reports a signed content binding mismatch | **High provenance alert.** Review the signature failure and ask for the original capture when available. |
| Photo missing, empty, corrupt, oversized, or in an unsupported format | **Replacement needed.** Explain the file problem and request a usable copy. |
| Other C2PA validation failure, such as a certificate validity problem or unreadable manifest | **Provenance review.** Show the reported reason and inspect the original if available. |
| C2PA signer untrusted | **Trust not established.** Escalate to provenance review only for intake channels that expressly require an approved signer. |
| C2PA unsigned, not verified, or not run | **Coverage only.** Preserve the distinct states. Rerun an old or unavailable check when possible. |
| C2PA valid signature | **Positive provenance evidence.** Show successful validation for the photo and retain all other findings. |
| Expected file format and dimensions, successful decoding, or matching SHA-256 | **Routine observation.** A matched hash identifies the upload snapshot. |
| EXIF presence or absence, stored orientation, capture time, or software name | **Context only.** A specific contradiction confirmed against an independent, reliable record may prompt manual follow-up. Consider clock accuracy and time-zone evidence when comparing dates. |
| Sharpness, lighting, or contrast flagged | **Photo quality review.** Request a new image if the flag corresponds to a visible problem reading the NIK or other required printed fields. List the affected checks with one retake recommendation. |

Quality flags reuse the current pilot thresholds. Flag detail below 100, mean luminance
below 55 or above 210 on a 0–255 scale, more than 35% of pixels near either extreme
(luminance at most 10 or at least 245, evaluated separately), and contrast standard
deviation below 15. These are full-photo measurements and the background can influence them.

Use the first applicable summary in this order: **Integrity blocked**, **High provenance
alert**, **Replacement needed**, **Provenance review**, **Photo quality review**, and
**No file alerts**. Keep every applicable reason and show C2PA coverage separately.
Derive the priority from the recorded check outcomes and available failure reason.
Keep model-based risk in the AI tab. A combined score would require separate evaluation
using labelled KTP samples.

In the illustrated case with matching SHA-256, a readable PNG, and all quality checks
within range, the summary would be **No file alerts** with **C2PA not run**. Missing
metadata is contextual. If a later C2PA run reports a binding mismatch for the same
file, the summary becomes **High provenance alert**.

References: [C2PA validation states and UX guidance](https://spec.c2pa.org/specifications/specifications/2.2/ux/UX_Recommendations.html)
and [what a C2PA signing certificate identifies](https://opensource.contentauthenticity.org/docs/technical-faqs/tech-faq-certificates/#is-a-c2pa-claim-signing-certificate-the-same-as-a-creator-identity-certificate).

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


## Classical Image Forensics (experimental v1)

The **Image Forensics** tab runs six descriptive measurements in a worker on the
revision-bound original photo. Results are saved locally and restored when reopened.
**Run all checks** includes the classical stage before the AI models. No result is a
validated detection probability and overlapping signals are not fused into a risk score.

- JPEG compression: current quantization-table summary.
- Double JPEG: approximate decoded aligned DCT histogram occupancy; not a validated detector.
- ELA: diagnostic recompression residual summary; no localization map in v1.
- Noise: local high-pass residual statistics; not a camera fingerprint.
- Copy-move: nonlocal SIFT descriptor matches and translation clusters; not a verified duplicated region.
- Resampling: directional residual spectrum observations; not a validated detector.

The JPEG-specific checks are not applicable to PNG in v1. Native center samples and bounded
processing are labelled where used. File checks also measures detail, brightness and contrast
inside a candidate card outline, separately from whole-photo metrics. A missing candidate
leaves that measurement unavailable. Neither an outline nor these measurements verify authenticity.
Validation on independently labelled data, visualization maps, and calibrated thresholds remain
future work. Background patterns, benign processing, and repetitive card printing can influence
multiple measurements.


### Classical diagnostics v2

ELA and noise residual measurements now include bounded, source-bound diagnostic grids
(up to 32 by 32 cells). Select a supported result and open **View diagnostic map**.
The map shows the measured region and the numeric display range. Colors are not
tampering probabilities. PNG recompression is supported as a descriptive sensitivity
test, not evidence of prior JPEG encoding. The two JPEG-specific checks remain
not applicable to PNG. Not-applicable checks are excluded from coverage counts.
Older classical reports must be rerun to obtain v2 maps.
Copy-move and resampling visualization and independent dataset validation remain pending.


### Classical diagnostics v3

Copy-move now preserves up to 200 feature correspondence pairs and displays them on
the original photo. They are observations, not verified copied regions. Resampling
now displays bounded directional residual spectra and the measured area, not a
localization or manipulation probability. Re-run older reports for the new details.

Dataset Lab includes a separate **Classical analysis coverage** mode. Its CSV records
source/group digests, the supplied label, engine version, analysis name and availability
status. It does not export operational fraud scores, calculate accuracy, or install
thresholds. Tests use abstract synthetic images; real document accuracy remains unknown.


### Format-aware container health

The intake currently supports single-image JPEG and PNG. File checks version 8
adds a bounded basic PNG container integrity observation on original stored
bytes. It supplements the existing decoder and container verification.
A successful check is a file-health observation, not an authenticity verdict.
An incomplete or invalid container requires review; no source bytes are rewritten.
JPEG-specific image measurements remain format-specific, and unsupported intake
formats are not added by this change.
