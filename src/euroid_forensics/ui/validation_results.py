"""Read-only aggregate validation results tab."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from euroid_forensics.fraud_detection.validation_results import load_report


class ValidationResults(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        notice = QLabel(
            "Research results only. Imported reports are not independently authenticated. No operational risk profile is installed."
        )
        notice.setWordWrap(True)
        layout.addWidget(notice)
        actions = QHBoxLayout()
        self.open_button = QPushButton("Open aggregate report")
        self.open_button.clicked.connect(self.choose_report)
        actions.addWidget(self.open_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.summary = QLabel("Select a validation or cache coverage JSON report.")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 7)
        self.default_headers = [
            "Format",
            "Method",
            "Test N",
            "ROC-AUC",
            "Balanced accuracy",
            "False alerts",
            "Missed alterations",
        ]
        self.table.setHorizontalHeaderLabels(self.default_headers)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        self.status = QLabel("No report loaded.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.default_limitation = "ROC-AUC measures ranking, not authenticity. Incomplete samples are excluded from accuracy; unrecorded metrics are not zero. FantasyID findings do not validate KTP-el."
        self.limitation = QLabel(self.default_limitation)
        self.limitation.setWordWrap(True)
        layout.addWidget(self.limitation)

    def choose_report(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open aggregate research report", "", "JSON (*.json)"
        )
        if path:
            self.open_report(path)

    def open_report(self, path):
        self.table.setRowCount(0)
        self.table.setHorizontalHeaderLabels(self.default_headers)
        self.limitation.setText(self.default_limitation)
        self.summary.setText("No valid report loaded.")
        try:
            data = load_report(path)
        except (OSError, ValueError):
            self.status.setText(
                "Could not load a supported aggregate report. No results displayed."
            )
            return False
        self.summary.setText(data["note"] + "\n" + "\n".join(data["coverage"]))
        self.table.setHorizontalHeaderLabels(data.get("headers", self.default_headers))
        self.limitation.setText(data.get("limitation", self.default_limitation))
        self.table.setRowCount(len(data["rows"]))
        for row, values in enumerate(data["rows"]):
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(row, col, item)
        self.table.resizeRowsToContents()
        self.status.setText("Aggregate report loaded (read-only).")
        return True
