# تشخیص جعل مدارک

هدف این ابزار دسکتاپ، بررسی نشانه‌های جعل در انواع مدارک و دستکاری در عکس‌های مستقل است. اولویت با پاسپورت، کارت هویت، گواهینامه و مجوز اقامت است. قواعد بررسی هر مدرک به کشور صادرکننده و نسخهٔ آن وابسته‌اند. مدارک اثبات نشانی مانند قبض خدمات و صورت‌حساب بانکی نیز در دامنهٔ محصول قرار دارند.

**Development status.** This branch contains the infrastructure scaffold. The first runnable desktop image-review prototype is tracked in [PR #7](https://github.com/amirhosseinsan78/document-fraud-detection/pull/7).

[نقطهٔ عطف اول — طراحی پایلوت تشخیص جعل مدارک](https://github.com/amirhosseinsan78/document-fraud-detection/milestone/2) چهار خروجی دارد: انتخاب پروفایل هویتی، تعریف پایلوت اثبات نشانی، طراحی ارزیابی عکس و برنامهٔ پیاده‌سازی.

Target: Windows 10/11, Python 3.12+. Planned stack: PySide6, OpenCV, local Tesseract OCR through pytesseract, SQLite and PyInstaller.

Repository: [amirhosseinsan78/document-fraud-detection](https://github.com/amirhosseinsan78/document-fraud-detection) (public). Management: [EuroID Forensics project](https://github.com/users/amirhosseinsan78/projects/1) (private), [MVP v0.1 milestone](https://github.com/amirhosseinsan78/document-fraud-detection/milestone/1), [development issues](https://github.com/amirhosseinsan78/document-fraud-detection/issues).

## Scope

Assist a human examiner in reviewing visible anomalies in lawfully obtained document images and standalone photographs. Document-specific checks depend on the issuing country or authority, document type and version. Photo review covers evidence of image alteration. Image observations cannot establish document authenticity or identity. Unsupported document versions and poor images must produce an inconclusive result.

MVP v0.1 will support a deliberately selected, documented subset of document versions; the pilot planning milestone records which profiles have sufficient references and evaluation samples. See [architecture](docs/architecture.md), [limitations](docs/authenticity-limitations.md), [backlog](docs/backlog.md) and [dependency notices](THIRD_PARTY_NOTICES.md).

## Development setup (future implementation)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,build]"
```

These commands install dependencies and the empty package. There is no launch command or executable yet. Tesseract and its language data are separate native assets; installation, provenance and packaging remain planned tasks. Dependencies are provisional ranges, not a tested lockfile. Resolve and lock them on Windows before implementation validation.

## Layout

```text
src/euroid_forensics/
  ui/                   # planned PySide6 interface
  image_processing/     # planned image quality and preprocessing
  ocr/                  # planned local OCR adapter
  document_validation/  # planned version-aware consistency checks
  fraud_detection/      # planned explainable anomaly observations
  storage/              # planned SQLite persistence
  domain/               # planned shared contracts
resources/              # non-sensitive application assets
tests/                  # planned unit/integration/system tests
docs/                   # architecture, scope and task definitions
packaging/              # future Windows build configuration
```

Do not commit actual identity-card images, extracted personal data, case databases, OCR outputs or reports. Use synthetic fixtures only. All package directories are placeholders.

## Licensing

No open-source license is granted for the original project at this stage; the owner will choose its license. Third-party components retain their own licenses. The dependency inventory is preliminary and is not a distribution-ready notice bundle.
