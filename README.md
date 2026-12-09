# EuroID Forensics — تشخیص جعل مدارک

![Document Fraud Detection — synthetic product concept](docs/assets/project-banner.svg)

*Illustrative product concept using synthetic data; model signals are experimental, not calibrated authenticity decisions.*

هدف این ابزار دسکتاپ، بررسی نشانه‌های جعل در انواع مدارک و دستکاری در عکس‌های مستقل است. اولویت با پاسپورت، کارت هویت، گواهینامه و مجوز اقامت است. قواعد بررسی هر مدرک به کشور صادرکننده و نسخهٔ آن وابسته‌اند. مدارک اثبات نشانی مانند قبض خدمات و صورت‌حساب بانکی نیز در دامنهٔ محصول قرار دارند.

**Status: desktop MVP v0.1 — Indonesia KTP-el WNI pilot. Current phase: engineering QA and scientific validation.** The local intake, case review and evidence workflow are implemented. The pilot does not provide a validated production authenticity classifier, official issuer verification or multi-country support.

[![Windows desktop tests](https://github.com/amirhosseinsan78/document-fraud-detection/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/amirhosseinsan78/document-fraud-detection/actions/workflows/tests.yml)

## Current capabilities

| Component | Implemented scope |
| --- | --- |
| Document intake | Country and document selection, original JPEG/PNG upload, revision-bound case workflow |
| OCR comparison | Local OCR adapters, field-level evidence and reviewer confirmation |
| Document consistency | Offline KTP-el field and administrative consistency observations |
| File and provenance checks | Source integrity, metadata, photo quality, local C2PA validation and PNG container health |
| Classical image forensics | Six exploratory image-analysis methods with diagnostic visualizations where available |
| AI image forensics | Optional DiffNet and TruFor adapters; experimental scores and localization maps |
| Visual validation | Candidate document outline for manual inspection |
| Review interface | Contextual field-level tooltips, outcome indicators and sequential local checks |
| Evidence overview and reports | Source-bound evidence, explicit limitations, human review and local export |
| Dataset Lab | Research coverage audits, aggregate validation reports and evaluation results |

## Validation status

The integrated development branch passed **362 local automated tests**, Ruff and Git diff checks before merging in [PR #18](https://github.com/amirhosseinsan78/document-fraud-detection/pull/18). The required Windows CI jobs on Python 3.12 and 3.13 also passed. These checks establish engineering behavior, not real-document detection accuracy.

Independent KTP-el validation, calibrated decision support, clean-machine packaging and physical-document authentication remain pending. Experimental signals, successful execution and file health must not be interpreted as proof of authenticity. Final case decisions remain with the authorized reviewer.

See [project roadmap](https://github.com/amirhosseinsan78/document-fraud-detection/issues/12), [open issues](https://github.com/amirhosseinsan78/document-fraud-detection/issues) and [validation notes](docs/validation.md).

### Architecture and technical guides

```mermaid
flowchart TD
    A[Local document intake] --> B[Verified revision and source image]
    B --> C[File and photo checks]
    B --> D[OCR and document rules]
    B --> E[Classical and optional AI image analysis]
    B --> F[Visual geometry]
    C --> G[Evidence overview]
    D --> G
    E --> G
    F --> G
    G --> H[Human review and report]
```

[Document profiles](docs/document-profiles.md) · [Document validation](docs/document-validation.md) · [Admin OCR](docs/admin-ocr.md) · [Image forensics](docs/image-forensics.md) · [Model setup](docs/model-deployment.md) · [Visual validation](docs/visual-validation.md) · [Evidence overview](docs/evidence-overview.md) · [Admin dashboard](docs/admin-dashboard.md) · [Investigation report](docs/investigation-report.md) · [Research dataset lab](docs/dataset-lab.md) · [Risk calibration](docs/risk-calibration.md).

**Remaining work:** manual end-to-end acceptance, clean Windows packaging and dependency audit, authorized independent KTP evaluation, validated visual references and further document profiles. The models' raw outputs and local consistency checks are not proof of legal issuance or identity.

[نقطهٔ عطف اول — طراحی پایلوت تشخیص جعل مدارک](https://github.com/amirhosseinsan78/document-fraud-detection/milestone/2) چهار خروجی دارد: انتخاب پروفایل هویتی، تعریف پایلوت اثبات نشانی، طراحی ارزیابی عکس و برنامهٔ پیاده‌سازی.

Target: 64-bit Windows 10 (1809+) / Windows 11, Python 3.12+. Stack: PySide6, OpenCV, Pillow, NumPy and SQLite. The tested environment and remaining platform checks are recorded in [validation](docs/validation.md). PySide6 is capped below 6.13 to retain the Windows 10 target; see [Qt's platform support](https://doc.qt.io/qt-6.12/windows.html).

Repository: [amirhosseinsan78/document-fraud-detection](https://github.com/amirhosseinsan78/document-fraud-detection) is **Public**; code, issues, PRs and Actions history are publicly readable. Management: [EuroID Forensics project](https://github.com/users/amirhosseinsan78/projects/1), [MVP v0.1 milestone](https://github.com/amirhosseinsan78/document-fraud-detection/milestone/1), [development issues](https://github.com/amirhosseinsan78/document-fraud-detection/issues). Project-board access is managed separately from repository visibility.

## Scope

Assist a human examiner in reviewing visible anomalies in lawfully obtained document images and standalone photographs. Document-specific checks depend on the issuing country or authority, document type and version. Photo review covers evidence of image alteration. Image observations cannot establish document authenticity or identity. Unsupported document versions and poor images must produce an inconclusive result.

MVP v0.1 currently supports one pilot rule profile; the pilot planning milestone records which profiles have sufficient references and evaluation samples. See [architecture](docs/architecture.md), [limitations](docs/authenticity-limitations.md), [backlog](docs/backlog.md) and [dependency notices](THIRD_PARTY_NOTICES.md).

## Install and run on Windows

Install 64-bit Python 3.12 or newer with pip and the Python launcher. In PowerShell:

```powershell
git clone https://github.com/amirhosseinsan78/document-fraud-detection.git
cd document-fraud-detection
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c requirements/windows-py312.constraints.txt -e ".[dev]"
.\.venv\Scripts\python.exe -m euroid_forensics
```

The constraint snapshot records exact runtime/test versions validated on Windows x64 / Python 3.12. Other Python versions can install `-e ".[dev]"` without the constraint file. No PowerShell activation or execution-policy change is required.

Start with synthetic non-identity samples, or choose a light palette:

```powershell
.\.venv\Scripts\python.exe -m euroid_forensics --demo
.\.venv\Scripts\python.exe -m euroid_forensics --demo --theme light
```

The installed GUI entry point is `.\.venv\Scripts\euroid-forensics.exe`. For the local KTP-el OCR pilot, install the optional Python wheel and pinned Indonesian model once:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ocr]"
$models = New-Item -ItemType Directory -Force '.venv/tessdata'
$model = Join-Path $models.FullName 'ind.traineddata'
Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/65727574dfcd264acbb0c3e07860e4e9e9b22185/ind.traineddata' -OutFile $model
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $model).Hash -ne '69786901DA87AB8766C1EA7FBB10B28F2110C14DA3F6C8F2735DF131FBA95D88') { throw 'Unexpected OCR model checksum.' }
```

Restart the application after setup. The bundled Tesseract library runs in a
time-limited subprocess without sending document images over the network.
Set `EUROID_TESSDATA` to use a different local model directory. If OCR is
unavailable or times out, the case goes to manual review.

## Indonesia KTP-el intake

The default home screen lists the supported issuing countries and their implemented document profiles. Choose **Indonesia** and **KTP-el WNI**, then **Continue** to open the card-photo step directly. Choose one JPG or PNG from the side showing the portrait and NIK; OCR and field review follow. The **Tools & settings** menu retains the admin queue, returned cases, preliminary image review, saved results and Dataset Lab. Confirm the side after previewing it. Review the
form and photo before selecting **Submit case**. The receipt shows the case ID.
For a clearly read mismatch, the receipt lists the field and offers **Edit and
resubmit**. Reopen a returned case later from the first step using its case ID.
A corrected submission keeps its case ID and creates a new revision. Fields
that OCR cannot reliably read are marked for manual review.

In **Admin queue**, filter the latest 100 cases by status or case ID and select a row to review the original image alongside the
submitted fields, OCR values and comparison results. Choose **Run OCR** to
compare the saved photo on a previous submission and save a separate admin OCR
result for that revision. The case status and any prior decision stay the same.
Choose **Approve**, **Reject**, or
**Request a new photo**, then save the decision. Rejection and photo requests require a reason. Saved decisions
remain visible in the queue and when reopening the case.

**Document Consistency** checks whether fields that agree between the form and the
selected OCR result also agree with the KTP rules or the pilot reference. It checks
NIK structure, its relationship to the printed birth date and recorded sex, and birth
and issuance chronology. The rule source is [PP 40/2019, Articles 30–31](https://peraturan.bpk.go.id/Download/99816/PP%20Nomor%2040%20Tahun%202019.pdf#page=26).
The offline address lookup covers 38 provinces, 514 regencies or cities, 7,285 districts,
and 83,762 villages or urban wards. It compares the full administrative path in the
[pinned wilayah snapshot](https://github.com/cahyadsn/wilayah/blob/d68e8d5516f969d1905d0b2940f20034becb0db7/db/wilayah.sql)
based on [Kemendagri's 2025 reference](https://peraturan.bpk.go.id/Details/322942/keputusan-mendagri-no-nomor-30022-2138-tahun).
Unknown or ambiguous names are sent for manual review. Known areas under a different
parent are reported as inconsistent. For an unreadable form field with a reliable OCR
reading, the address row shows a provisional result and names the field to verify on the
original card. Confirmation of a person's residence or NIK issuance requires independent
evidence.

This first slice is a local workspace for synthetic cases. It saves submitted
fields and original image bytes in a separate SQLite file next to the report
database. Corrected submissions archive the earlier form, image and OCR evidence
locally. A manual admin photo request records a status and reason. External
notifications and the reply to that manual request are separate steps. Automatic
returns for readable OCR mismatches can already be corrected and resubmitted.

## Review workflow

1. Choose **Open front** and **Open back** to import JPG/JPEG or PNG. One-sided reviews are allowed and explicitly marked incomplete. File size is limited to 25 MiB, dimensions to 24 MP and 12000 pixels per side. Animated images are rejected. EXIF orientation is applied to the displayed pixels; original bytes are unchanged and hashed. Transparent PNGs are composited onto white.
2. Use the wheel or +/− to zoom, drag to pan, or **Fit image** (`Ctrl+0`). **Select region** enables rectangle selection on the current side; selections use displayed-image pixel coordinates. **Full image** clears that side's ROI. Regions smaller than 32 × 32 are cleared. Each side keeps an independent ROI.
3. Choose **Analyze images** (`Ctrl+Enter`). Loading and analysis run outside the UI thread. **Cancel** (`Esc`) discards unfinished output after the current bounded operation; it does not interrupt native OpenCV mid-call. Inputs are locked while work runs.
4. Review findings, measurement values and limitations. Blue marks ROI; dashed green marks a possible rectangular boundary, not a confirmed card. Confidence describes uncalibrated observations, never an authenticity probability. Changing an image or ROI invalidates the current report and disables saving until reanalysis.
5. Choose **Save result** (`Ctrl+S`) to persist a snapshot, then **Saved results** to reopen it. Repeated saves of the same analysis do not create duplicates. Images are not stored in SQLite. Review history contains measurements, selected regions, filename, original hash, timestamps, processing version, stage status and limitations.

Results are stored in Qt's per-user `AppLocalDataLocation` under `reports.sqlite3` (shown after saving), outside the checkout. Use `--db C:\path\reports.sqlite3` to override it. The database is not encrypted. Automatic deletion and retention management are not implemented. KTP investigation summaries can be explicitly exported as local text files. Use synthetic data in this phase.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check src tests tools
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
Remove-Item Env:QT_QPA_PLATFORM
```

The offscreen variable is only for headless tests; remove it before launching a visible GUI. Tests generate geometric, non-identity fixtures at runtime. A Windows CI matrix is configured for Python 3.12 and 3.13. See [validation](docs/validation.md) for executed results and limitations.

Saved SQLite snapshots are untrusted input: schema/type/range/collection limits are checked before rendering; all dynamic text and numbers are HTML-escaped. Invalid snapshots show a controlled error in history instead of being partially rendered. See [memory evaluation](docs/memory-evaluation.md) for reproducible measurements with two retained 24 MP images and the decoding/display optimizations.

## Layout

```text
src/euroid_forensics/
  ui/                   # PySide6 shell, image viewer, report renderer, palettes
  image_processing/     # bounded decoding and OpenCV quality heuristics
  ocr/                  # optional offline KTP-el OCR and comparison
  document_validation/  # KTP rule profiles, consistency and geometry; empty visual templates
  fraud_detection/      # optional forensic adapters, provenance and research calibration
  storage/              # versioned SQLite report snapshots
  domain/               # regions, findings, evidence and report contracts
  services.py           # cancellable local analysis orchestration
  synthetic.py          # geometric non-identity demo generator
resources/              # non-sensitive application assets
tests/                  # automated unit, integration and Qt UI tests
docs/                   # architecture, scope and task definitions
packaging/              # future Windows build configuration
```

Do not commit actual identity-card images, extracted personal data, case databases, OCR outputs or reports. Use synthetic fixtures only.

## Licensing

Public visibility permits reading the repository; no open-source license is granted for the original project at this stage. The owner will choose its license. Third-party components retain their own licenses. The dependency inventory is preliminary and is not a distribution-ready notice bundle.
