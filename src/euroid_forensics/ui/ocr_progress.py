"""Shared OCR stage progress for intake and admin review."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget


class OcrProgress(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(5)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFormat("%p%")
        self.bar.setAccessibleName("OCR stage progress")
        self.bar.setMinimumHeight(22)
        layout.addWidget(self.bar)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        self.busy.setFixedHeight(5)
        self.busy.setAccessibleName("OCR is running")
        layout.addWidget(self.busy)
        self.hide()

    def begin(self, message="Starting OCR…"):
        self.bar.setValue(0)
        self.status.setText(message)
        self.busy.show()
        self.show()

    def update_stage(self, percent, stage):
        if self.isHidden():
            return
        self.bar.setValue(max(self.bar.value(), min(100, max(0, percent))))
        self.status.setText(stage)

    def finish(self):
        self.busy.hide()
        self.hide()
