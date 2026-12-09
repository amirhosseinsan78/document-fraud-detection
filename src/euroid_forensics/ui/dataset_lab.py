"""Local research benchmark workspace, isolated from case decisions."""

from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from euroid_forensics.fraud_detection.dataset_lab import (
    benchmark,
    benchmark_classical,
    read_manifest,
    require_benchmark_auc,
)
from euroid_forensics.ui.resizable import dialog_workspace, scrollable_workspace
from euroid_forensics.ui.validation_results import ValidationResults
from euroid_forensics.ui.worker import Worker


class DatasetLab(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dataset & Calibration Lab · research only")
        self.worker = None
        outer = dialog_workspace(self, 1050, 650, scroll=False)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        page = QWidget()
        layout = QVBoxLayout(page)
        self.tabs.addTab(scrollable_workspace(page), "Run benchmark")
        self.validation_results = ValidationResults()
        self.tabs.addTab(scrollable_workspace(self.validation_results), "Validation Results")
        note = QLabel(
            "FantasyID research benchmark only. Results do not activate a KTP-el risk profile. "
            "Use publisher-verified labels and independent source groups."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        self.root = QLineEdit()
        self.manifest = QLineEdit()
        self.output = QLineEdit()
        self._browse_buttons: list[QPushButton] = []
        for label, field, callback in (
            ("Extracted dataset", self.root, self.choose_root),
            ("Reviewed manifest CSV", self.manifest, self.choose_manifest),
            ("New results CSV", self.output, self.choose_output),
        ):
            row = QHBoxLayout()
            row.addWidget(field, 1)
            button = QPushButton("Browse…")
            button.clicked.connect(callback)
            row.addWidget(button)
            self._browse_buttons.append(button)
            form.addRow(label, row)
        self.mode = QComboBox()
        self.mode.addItem("AI model benchmark", "ai")
        self.mode.addItem("Classical analysis coverage", "classical")
        form.addRow("Benchmark type", self.mode)
        layout.addLayout(form)
        self.confirm = QCheckBox("I reviewed the dataset license, labels and independent groups.")
        layout.addWidget(self.confirm)
        buttons = QHBoxLayout()
        self.run_button = QPushButton("Run benchmark (max 200)")
        self.pause_button = QPushButton("Pause")
        self.cancel_button = QPushButton("Cancel")
        for button in (self.run_button, self.pause_button, self.cancel_button):
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        self.status = QLabel("Import a manifest: path, group, label (0 unaltered, 1 altered).")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.results = QPlainTextEdit()
        self.results.setReadOnly(True)
        layout.addWidget(self.results, 1)
        self.run_button.clicked.connect(self.start)
        self.pause_button.clicked.connect(self.toggle_pause)
        self.cancel_button.clicked.connect(self.cancel)
        self.confirm.toggled.connect(self.update_controls)
        self.update_controls()

    def choose_root(self):
        path = QFileDialog.getExistingDirectory(self, "Extracted dataset", self.root.text())
        if path:
            self.root.setText(path)

    def choose_manifest(self):
        path, _ = QFileDialog.getOpenFileName(self, "Reviewed manifest", "", "CSV (*.csv)")
        if path:
            self.manifest.setText(path)

    def choose_output(self):
        path, _ = QFileDialog.getSaveFileName(self, "New local results file", "", "CSV (*.csv)")
        if path:
            self.output.setText(path)

    def update_controls(self):
        busy = self.worker is not None
        self.run_button.setEnabled(not busy and self.confirm.isChecked())
        self.mode.setEnabled(not busy)
        self.pause_button.setEnabled(busy)
        self.cancel_button.setEnabled(busy)
        for field in (self.root, self.manifest, self.output):
            field.setReadOnly(busy)
        for button in self._browse_buttons:
            button.setEnabled(not busy)

    def start(self):
        if self.worker or not self.confirm.isChecked():
            return
        try:
            if not all(field.text().strip() for field in (self.root, self.manifest, self.output)):
                raise ValueError("Select dataset, manifest and new output file.")
            classical = self.mode.currentData() == "classical"
            if not classical:
                require_benchmark_auc()
            records = read_manifest(self.root.text(), self.manifest.text())
            output = Path(self.output.text())
            if output.exists() or output.suffix.lower() != ".csv":
                raise ValueError("Choose a new CSV file; existing files are never overwritten.")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        self.results.clear()
        self.progress.setValue(0)
        self.worker = Worker(
            partial(benchmark_classical if classical else benchmark, records, output),
            self,
            reports_control=True,
        )
        self.worker.progress.connect(self.show_progress)
        self.worker.succeeded.connect(self.show_report)
        self.worker.failed.connect(self.status.setText)
        self.worker.finished.connect(self.finished_run)
        self.update_controls()
        self.worker.start()

    def show_progress(self, value, stage):
        if self.worker and not self.worker.cancel_event.is_set():
            self.progress.setValue(value)
            self.status.setText(stage)

    def show_report(self, report):
        if report.get("kind") == "classical_coverage":
            lines = [f"Classical coverage: {report['attempted']} images"]
            for name, classes in report["tools"].items():
                lines.append(name)
                for label, counts in classes.items():
                    lines.append(
                        ("  Unaltered: " if label == 0 else "  Altered: ")
                        + ", ".join(f"{status}: {count}" for status, count in counts.items())
                    )
            lines.append(
                "Coverage only: no fraud classification, accuracy or calibrated thresholds."
            )
            self.results.setPlainText("\n".join(lines))
            self.status.setText("Classical coverage completed. Results saved locally.")
            return
        lines = [f"Completed both engines: {report['complete']}/{report['attempted']}"]
        for name, row in report["models"].items():
            auc = "Unavailable" if row["auc"] is None else f"{row['auc']:.4f}"
            lines.append(
                f"{name}: {row['coverage']}/{report['attempted']} scored · "
                f"{row['unscored']} unscored · ROC-AUC {auc}"
            )
            lines.append(f"  Evaluated: {row['unaltered']} unaltered, {row['altered']} altered")
        lines.append(
            "ROC-AUC measures ranking across labeled samples with scores. "
            "It does not give an authenticity percentage for an image."
        )
        lines.append("Research benchmark only. No operational risk profile was installed.")
        self.results.setPlainText("\n".join(lines))
        self.status.setText("Benchmark completed. Scores saved locally.")

    def toggle_pause(self):
        if self.worker and not self.worker.cancel_event.is_set():
            if self.worker.pause_event.is_set():
                self.worker.pause_event.clear()
                self.pause_button.setText("Pause")
            else:
                self.worker.pause_event.set()
                self.pause_button.setText("Resume")

    def cancel(self):
        if self.worker:
            self.worker.cancel_event.set()
            self.worker.pause_event.clear()
            self.cancel_button.setEnabled(False)
            self.pause_button.setEnabled(False)
            self.status.setText("Cancelling…")

    def finished_run(self):
        worker = self.worker
        if worker.cancel_event.is_set():
            self.status.setText("Cancelled. Completed CSV rows retained.")
        self.worker = None
        worker.deleteLater()
        self.pause_button.setText("Pause")
        self.update_controls()

    def done(self, result):
        if self.worker:
            self.status.setText("Cancel the running benchmark before closing.")
            return
        super().done(result)
