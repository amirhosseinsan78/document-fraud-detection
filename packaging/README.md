# Windows packaging

Reserved for future PyInstaller configuration and release tooling. No standalone executable build is configured yet. Build and test on Windows 10/11; inventory native DLLs, Qt plugins, OCR assets and licenses before distribution.

The desktop application uses `src/euroid_forensics/assets/app-icon.ico`. A future Windows PyInstaller build should set `--icon src/euroid_forensics/assets/app-icon.ico` and include the package assets. The icon is also available as SVG and PNG.
