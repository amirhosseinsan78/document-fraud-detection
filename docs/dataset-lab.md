# Dataset & Calibration Lab — public research pilot

FantasyID (Idiap Research Institute, DOI 10.34777/c966-nn94) is available from https://zenodo.org/records/17063366. The public archive is FantasyID.tgz, published MD5 5a6e608762f640db026ac122b4400a72. Cite the authors and review the record's license and any included terms before use. FantasyID-val (record 17063494) is restricted and is not downloaded by this workflow.

Keep archives, images, manifests and score outputs outside the repository. On the research workstation the download directory is D:/euroid-datasets/FantasyID. Do not extract an unverified or partial archive. Review archive member paths and reject unsafe paths, links and unexpected file sizes before extraction.

Dataset Lab in the desktop header accepts an extracted directory, a reviewed CSV manifest, and a new output CSV. The manifest requires path,group,label. Paths are relative to the dataset root, groups must represent independent sources, and label 0 denotes an unaltered image while 1 denotes an altered image. The application does not infer ground truth from a filename or detector output. Confirm labels against publisher annotations. The initial pilot supports at most 200 images, one per independent group. Duplicate paths, groups and image bytes are rejected. A balanced pilot is useful for preliminary research but is not a deployment population estimate.

The benchmark requires the optional calibration extra. From the project root, install it into the desktop app's Python environment with `uv pip install --python .venv/Scripts/python.exe -e ".[calibration]"` and restart the app. Dataset Lab checks for the dependency before starting or creating a results CSV.

Both local engines run sequentially on the original file bytes with pause/resume and cancellation. The new CSV retains completed rows on cancellation, includes source/group digests and checkpoint digests, excludes filenames and image content, and never overwrites an existing file. The report shows scored and unscored counts for each engine. ROC-AUC measures ranking across scored samples and requires both classes and one checkpoint version. It does not give an authenticity percentage for an image.

All rows are marked FantasyID research. They cannot be used directly as IDN/KTP-el WNI calibration records. No operational threshold or profile is installed. Cross-domain evaluation and an independent authorized KTP-specific dataset are necessary before any deployment risk claims. The tests use synthetic images and mocked model outputs; the actual archive and annotations must be verified separately before running the first real benchmark.

## Verified extraction

The public record metadata was checked through the Zenodo API: CC BY 4.0, published 2025-09-05, archive size 2,554,330,167 bytes. Once the download has completed and the final FantasyID.tgz exists, use the project interpreter from the repository root:

    .\.venv\Scripts\python.exe -m euroid_forensics.fraud_detection.dataset_archive D:\euroid-datasets\FantasyID\FantasyID.tgz D:\euroid-datasets\FantasyID\extracted

The utility verifies the pinned size and published MD5, calculates a local SHA-256, rejects unsafe archive members and extracts to a temporary directory before publishing a new extraction directory. It refuses to overwrite an existing extraction. A local inventory is printed; no labels are inferred. The 30 GB free-space guard is a conservative extraction limit, not the claimed actual extracted size.

## Reproducible public pilot

From the project root, run the following against the verified public extraction:

    .\.venv\Scripts\python.exe -m euroid_forensics.fraud_detection.fantasyid_pilot D:\euroid-datasets\FantasyID\extracted\FantasyID D:\euroid-datasets\FantasyID\pilot-v1

This creates separate train-manifest.csv and test-manifest.csv (50 altered and 50 unaltered images each), plus a two-row development smoke manifest. The public test/digital_3 subset is excluded because it includes source cards also in train; the retained test pool is checked for source-stem overlap with train. Each selected group contributes one image, SHA-256 duplicates are rejected, and the sample is reproducible using a recorded seed. Model-compatible JPEGs with standard EXIF orientation are used. Independence is approximated by the publisher's filename convention; this does not prove independence from the models' upstream training datasets. Report development and test performance separately, and do not use the two-image smoke run as accuracy evidence. Do not publish dataset images, manifests, or operational settings.

In Dataset Lab choose the extracted/FantasyID directory, the respective manifest, and a new scores CSV. Run the development and held-out sets separately. The public pilot is not a KTP-el risk calibration dataset.

## Benchmark reliability

The two-image development smoke test initially returned only one valid score out of four expected engine outputs. Missing scores remain blank, not zero. The original five-minute per-model active-time limit is retained for ordinary case review, while supervised research benchmarking permits 1200 active seconds per model (pause time excluded). The CSV records engine status and wall-clock elapsed seconds, including timeout or numeric process exit failures when available, without upstream logs or images. This is a diagnostic change, not evidence of improved accuracy; rerun into a new CSV and verify both engines before launching the full 200-image pilot. An incomplete sample is not treated as a negative detection. No research-derived operational KTP-el thresholds are enabled.


## Resumable Windows GPU batch

For the 200-image public pilot, the optional Windows-only CLI can use a separately installed, CUDA-compatible TruFor runtime with the authorized local checkpoint configuration. Supply the extracted root, external pilot directory and runtime interpreter explicitly:

    .\.venv\Scripts\python.exe tools/run_trufor_batch.py <dataset-root> <pilot-directory> <gpu-python.exe> --preflight
    .\.venv\Scripts\python.exe tools/run_trufor_batch.py <dataset-root> <pilot-directory> <gpu-python.exe> --passes 3

The runner keeps outputs and scratch files outside the repository, checks group and source separation, records runtime and checkpoint metadata, and acquires an exclusive batch lock. It writes each completed score atomically, preserves valid scores on restart, and retries failed samples in later passes (at most three passes per invocation). After eight consecutive failures it checks CUDA health and stops safely if the check fails. A STOP file in the output directory requests a stop between samples; remove it deliberately to resume. The runner requests prevention of automatic idle sleep while active. A machine shutdown or GPU failure can still interrupt processing. Missing outputs remain missing, and a run with unresolved samples is not a completed benchmark.

The local pilot demonstrated two successful GPU smoke results, but full-resolution batch inference has also produced intermittent missing-output errors. Retry support does not establish the root cause or guarantee successful inference. CUDA-enabled DiffNet setup is still experimental. Do not treat either runtime's setup as proof of accuracy or apply public-pilot scores to operational KTP risk decisions.

## Classical held-out discrimination study

A separate research-only CLI fits a fixed exploratory baseline on the development
manifest, then reports aggregate ROC-AUC and balanced accuracy on a retained
manifest. It compares four classical feature families and their combination on
the same complete-case cohort, separately by file format. It refuses overlapping
groups, duplicate image bytes and small complete-case cohorts. It exports no
trained model, per-image prediction or operational threshold. The minimum cohort
is an engineering smoke-study gate, not statistical evidence of deployment readiness.

Example for the local FantasyID pilot (use a new JSON output path):

    .\.venv\Scripts\python.exe -m euroid_forensics.fraud_detection.classical_evaluation D:\euroid-datasets\FantasyID\extracted\FantasyID D:\euroid-datasets\FantasyID\pilot-v1\train-manifest.csv D:\euroid-datasets\FantasyID\pilot-v1\test-manifest.csv D:\euroid-datasets\FantasyID\pilot-v1\classical-heldout.json --per-class 20

The retained set must not be used for tuning. A new independent test set is needed
after any feature/model selection prompted by these results. This experiment is
not a KTP-el validation and does not change case-review decisions. JPEG-specific
diagnostics and AI fusion are outside this initial baseline.

### Second-stage classical validation

The classical_validation CLI uses 20 development training, 20 separate
validation, and 30 fresh retained groups per class. The first 20 retained
groups per class from the previous study are excluded. Group overlap and
duplicate file hashes (including the excluded set) are rejected. The protocol
assumes the original pilot manifests are unchanged and does not establish
independence from upstream model datasets.

    .\.venv\Scripts\python.exe -m euroid_forensics.fraud_detection.classical_validation D:\euroid-datasets\FantasyID\extracted\FantasyID D:\euroid-datasets\FantasyID\pilot-v1\train-manifest.csv D:\euroid-datasets\FantasyID\pilot-v1\test-manifest.csv D:\euroid-datasets\FantasyID\pilot-v1\classical-validation.json

Compare the fixed baseline and a validation-selected research decision rule
on exactly the same fresh complete-case cohort. Reports contain only aggregate
ROC-AUC, balanced accuracy, false-alert and missed-alteration counts and
Wilson 95% intervals, separated by source format. They do not export the
classifier, individual predictions, or decision thresholds. The held-out set
must not be reused for development. This is a FantasyID study, not a verified
KTP-el operating point; the application continues to require manual review.

### Validation Results tab

In Dataset Lab, open **Validation Results** and choose an existing aggregate
JSON report generated by classical_evaluation or classical_validation.
The read-only viewer shows cohort coverage, ROC-AUC, balanced accuracy,
and error counts with confidence intervals where recorded. Missing metrics
are explicitly unavailable. Malformed or inconsistent reports are rejected
and previously displayed data is cleared. Imported reports are not independently
authenticated; the viewer does not install a model, configure a risk profile,
or change a case decision. Individual predictions and identity images are not
part of this report viewer.

### Joint research cache coverage

The joint_coverage CLI audits existing DiffNet and TruFor research cache records
against the reviewed manifests, source hashes, labels, split and checkpoint
metadata. It exports aggregate coverage only, distinguishing missing, invalid
and unscored records. Complete paired AI coverage is a prerequisite for further
joint research, not a performance result or proof of independent validation.
Open its JSON in Validation Results to inspect coverage. Existing cache files
are not changed; no model scores, thresholds or operational profile are exported.
Previously inspected retained data cannot establish a new independent test.

### Research status — 2026-12-09

The local FantasyID pilot contains 200 manifest entries. The latest coverage
audit records the following usable outputs. These are execution/coverage
counts, not counts of correctly classified images.

| Engine / scope | Usable outputs | Expected outputs |
| --- | ---: | ---: |
| DiffNet | 200 | 200 |
| TruFor | 154 | 200 |
| Paired AI outputs, full manifest | 154 | 200 |
| Paired AI outputs, classical research cohort | 113 | 140 |

A separate supervised CPU diagnostic returned a usable TruFor output. This
does not establish CPU/GPU equivalence or resolve the remaining missing
outputs. Missing results are not negative detections. No new checkpoint,
operational calibration profile or classifier has been installed.

#### Engineering and scientific acceptance gates

Keep execution reliability separate from model discrimination. Engineering
acceptance covers source/checkpoint binding, reproducible execution,
cancellation, explicit failure reporting and preservation of missing results.
Use synthetic, non-identity fixtures for regression tests.

Scientific acceptance requires authorized data and model usage rights,
an independent evaluation set with verified labels, a fixed evaluation
protocol, aggregate uncertainty and coverage reporting, and documented
limitations. Previously inspected test groups are not independent test data.
Compare any future candidate to a frozen baseline on an untouched evaluation
set before making improvement claims. Do not publish individual document
predictions or private images. No operational identity decision is authorized
by these research results.

The current integration is a research pilot. The existing model weights are
unchanged, and independent KTP-el accuracy has not been established. Review
[model usage restrictions](model-deployment.md) before any further model work.

### Metadata-only preflight for a fresh research dataset

The existing Dataset Lab benchmark remains FantasyID-only. Before a separate
research study, freeze the dataset and release identifier and check its declared
split without opening images or running a model:

```shell
python tools/research_split_preflight.py reviewed-split.csv --dataset FictionalCards --version 1.0
```

Use the exact CSV columns `sample_id,partition,label,source_ids,sha256`. Use
opaque IDs (not names or paths), partitions `validation` and `test` (optional
`development`), and labels `0` (unaltered) or `1` (altered). Record all known
original and donor family keys in the same namespace, separated by semicolons.
Resolve lineage before making the manifest; the tool cannot infer missing
relationships. Use one sample per family and list the reviewed SHA-256 digest.
The JSON prints dataset/version and class totals only. It is not a score report
or a manifest accepted by the Dataset Lab GUI. A passing check does not verify
the actual image bytes, source labels, upstream training overlap, or accuracy.
