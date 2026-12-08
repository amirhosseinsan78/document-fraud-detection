"""Local plain-text preview and explicit export of an investigation snapshot."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QLabel, QPlainTextEdit, QPushButton

from euroid_forensics.domain.investigation import save_report
from euroid_forensics.ui.resizable import dialog_workspace


class InvestigationReportDialog(QDialog):
    def __init__(self, report, parent=None):
        super().__init__(parent)
        self.report = report
        self.setWindowTitle("Investigation Report")
        layout = dialog_workspace(self, 850, 650)
        note = QLabel(
            "Local summary only. Contains case identifiers and image hash. Handle securely."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlainText(report)
        self.preview.setAccessibleName("Investigation report preview")
        layout.addWidget(self.preview, 1)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        export = QPushButton("Save new local text report")
        export.setAutoDefault(False)
        export.clicked.connect(self._export)
        layout.addWidget(export)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        layout.addWidget(close)

    def _export(self):
        filename, _ = QFileDialog.getSaveFileName(
            self, "Save new investigation report", "investigation-report.txt", "Text (*.txt)"
        )
        if not filename:
            return
        try:
            save_report(filename, self.report)
        except FileExistsError:
            self.message.setText("File already exists. Choose a new filename; nothing overwritten.")
        except (ValueError, OSError):
            self.message.setText("Could not save the report. Choose a writable new .txt file.")
        else:
            self.message.setText("Local report saved.")
