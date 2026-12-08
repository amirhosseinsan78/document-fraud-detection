# Preliminary dependency and license inventory

This inventory records reviewed dependencies and data sources. Exact resolved versions, transitive dependencies, native DLLs, OCR models, fonts and notices must be inventoried before shipping.

| Component | Planned purpose | Upstream license / source |
| --- | --- | --- |
| Python | Runtime, including sqlite3 binding | [PSF and included notices](https://docs.python.org/3/license.html) |
| PySide6 / Qt | Desktop UI | LGPLv3/GPLv3/commercial options; exact module terms vary. [Qt licensing](https://www.qt.io/development/qt-framework/qt-licensing) |
| OpenCV 4.10+ | Image processing | Apache-2.0 for modern OpenCV; [upstream](https://opencv.org/license/) |
| opencv-python-headless | OpenCV wheels, without a second GUI toolkit | [Packaging license and bundled notices](https://github.com/opencv/opencv-python/blob/master/LICENSE.txt); inspect exact wheel contents |
| tesserocr | Optional native OCR wrapper | [MIT](https://github.com/sirfz/tesserocr/blob/master/LICENSE) |
| Tesseract | Native OCR engine supplied by the optional Windows wheel | [Apache-2.0](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE) |
| tessdata_fast Indonesian model | Separately installed offline OCR model | [Apache-2.0](https://github.com/tesseract-ocr/tessdata_fast/blob/main/LICENSE) |
| RapidOCR / PP-OCRv6 | Optional offline OCR detection and recognition | [RapidOCR upstream](https://github.com/RapidAI/RapidOCR); review model-specific licenses before redistribution |
| ONNX Runtime | Optional local OCR inference | [Upstream license](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) |
| SQLite | Local database engine | [Public domain](https://sqlite.org/copyright.html) |
| cahyadsn/wilayah | Bundled offline Indonesian administrative names and codes | [MIT, Cahya DSN](https://github.com/cahyadsn/wilayah/blob/d68e8d5516f969d1905d0b2940f20034becb0db7/LICENSE). The notice accompanies the SQLite snapshot. |
| PyInstaller | Windows executable build tooling | [GPL with distribution exception and some Apache-2.0 files](https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt) |
| pytest | Development testing | [MIT](https://github.com/pytest-dev/pytest/blob/main/LICENSE) |
| Ruff | Development linting | [MIT](https://github.com/astral-sh/ruff/blob/main/LICENSE) |
| setuptools | Build backend | [MIT](https://github.com/pypa/setuptools/blob/main/LICENSE) |
| NumPy | Direct image-array dependency | [BSD-3-Clause and bundled notices](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| Pillow | Bounded header inspection and EXIF orientation | [MIT-CMU and bundled notices](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| pytest-qt | Development GUI tests | [MIT](https://github.com/pytest-dev/pytest-qt/blob/master/LICENSE) |

The KTP-el pilot supports optional local OCR via the tesserocr wheel and the separately installed Indonesian model. Neither is committed to this repository. The supplied wheel's native-library notices must also be included in any redistribution inventory.

The Indonesian lookup ships as SQLite generated from the pinned
[wilayah.sql](https://github.com/cahyadsn/wilayah/blob/d68e8d5516f969d1905d0b2940f20034becb0db7/db/wilayah.sql)
snapshot. Its SQL header cites 300.2.2-2138/2025. The upstream directory README describes
the 300.2.2-2430/2025 update. The bundled snapshot retains the pinned source's names and
codes and adds parent, type, and normalized lookup keys. Rebuild with
`python tools/build_indonesia_regions.py path/to/wilayah.sql` from an installed checkout.

Before distribution, select and document the Qt licensing route and permitted modules, preserve notices and applicable source/relinking obligations, and evaluate the chosen PyInstaller bundle. The exception for PyInstaller does not remove obligations of bundled libraries. Produce a versioned dependency lock and SBOM from the actual Windows build, including Pillow, NumPy, Shiboken and other transitive components.
