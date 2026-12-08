"""Examiner-only visualization; results are not an authenticity verdict."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from euroid_forensics.fraud_detection.model_runner import MODELS
from euroid_forensics.fraud_detection.risk_engine import assess_risk
from euroid_forensics.fraud_detection.score_summary import summarize_scores
from euroid_forensics.fraud_detection.visualization import render_map
from euroid_forensics.ui.image_view import ImageView


class ForensicsView(QWidget):
    def __init__(self, parent=None, *, results_table=None):
        super().__init__(parent)
        self.asset = None
        self.results = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        image_panel = QWidget()
        image_layout = QVBoxLayout(image_panel)
        image_layout.setContentsMargins(4, 4, 4, 4)
        image_layout.setSpacing(4)
        sidebar = QWidget()
        sidebar.setMinimumWidth(280)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(8, 4, 4, 4)
        side.setSpacing(6)
        controls = QFormLayout()
        controls.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.model = QComboBox()
        self.model.setAccessibleName("Select forensic model")
        self.mode = QComboBox()
        self.mode.setAccessibleName("Select forensic visualization")
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(50)
        self.opacity.setAccessibleName("Overlay opacity")
        self.opacity.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.opacity.setToolTip("Adjust heatmap overlay transparency only")
        self.opacity_label = QLabel("Overlay opacity: 50%")
        self.opacity_label.setMinimumWidth(
            self.opacity_label.fontMetrics().horizontalAdvance("Overlay opacity: 100%") + 8
        )
        self.fit = QPushButton("Fit")
        self.viewer = ImageView()
        self.viewer.setAccessibleName("Forensic evidence image, wheel to zoom")
        self.model.setMinimumContentsLength(16)
        self.model.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.mode.setMinimumContentsLength(17)
        self.mode.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        controls.addRow("Model", self.model)
        controls.addRow("View", self.mode)
        controls.addRow(self.opacity_label, self.opacity)
        side.addLayout(controls)
        self.signal_label = QLabel("Tamper signal: — / 100")
        self.signal_label.setWordWrap(True)
        self.signal_label.setTextFormat(Qt.TextFormat.PlainText)
        side.addWidget(self.signal_label)
        self.signal_bar = QProgressBar()
        self.signal_bar.setRange(0, 10000)
        self.signal_bar.setTextVisible(False)
        self.signal_bar.setFixedHeight(8)
        self.signal_bar.setAccessibleName("Strongest raw model response, not probability")
        self.signal_bar.setToolTip(
            "Maximum of available raw image scores on a 0–100 display scale. Not a combined probability or validated risk score."
        )
        side.addWidget(self.signal_bar)
        self.comparison_note = QLabel()
        self.comparison_note.setWordWrap(True)
        self.comparison_note.setTextFormat(Qt.TextFormat.PlainText)
        self.comparison_note.setAccessibleName("Raw model comparison")
        self.comparison_note.setToolTip(
            "Models have different response scales. This descriptive gap is not a calibrated disagreement probability or risk threshold. Compare localization maps and independent evidence."
        )
        side.addWidget(self.comparison_note)
        self.risk_note = QLabel("Risk: Inconclusive · manual review")
        self.risk_note.setTextFormat(Qt.TextFormat.PlainText)
        self.risk_note.setWordWrap(True)
        side.addWidget(self.risk_note)
        self.note = QLabel("Run a model to obtain visual evidence.")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        side.addWidget(self.note)
        if results_table is not None:
            side.addWidget(QLabel("Model execution results"))
            side.addWidget(results_table, 1)
        else:
            side.addStretch()
        zoom = QHBoxLayout()
        zoom.setSpacing(4)
        self.zoom_out = QPushButton("−")
        self.zoom_in = QPushButton("+")
        self.fit_width = QPushButton("Fit width")
        self.actual_size = QPushButton("100%")
        self.fit.setText("Fit photo")
        self.zoom_out.setToolTip("Zoom out")
        self.zoom_in.setToolTip("Zoom in")
        self.fit_width.setToolTip("Fit to width; drag to inspect the rest of the photo")
        self.actual_size.setToolTip("Display at original pixel scale")
        for widget in (self.zoom_out, self.zoom_in, self.fit, self.fit_width, self.actual_size):
            zoom.addWidget(widget)
        zoom.addStretch()
        image_layout.addLayout(zoom)
        image_layout.addWidget(self.viewer, 1)
        self.splitter.addWidget(image_panel)
        self.splitter.addWidget(sidebar)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([750, 340])
        self.zoom_out.clicked.connect(lambda: self.viewer.zoom(0.8))
        self.zoom_in.clicked.connect(lambda: self.viewer.zoom(1.25))
        self.fit_width.clicked.connect(self.viewer.fit_width)
        self.actual_size.clicked.connect(self.viewer.actual_size)
        self.model.currentIndexChanged.connect(self._model_changed)
        self.mode.currentIndexChanged.connect(self.refresh)
        self.opacity.valueChanged.connect(self.refresh)
        self.fit.clicked.connect(self.viewer.fit_image)
        self.set_results(None, [])

    def resizeEvent(self, event):
        orientation = (
            Qt.Orientation.Horizontal if event.size().width() >= 720 else Qt.Orientation.Vertical
        )
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
            self.splitter.setSizes(
                [650, 300] if orientation == Qt.Orientation.Horizontal else [350, 220]
            )
        super().resizeEvent(event)

    def set_results(self, asset, results, *, assessment=None):
        self.asset = asset
        summary = summarize_scores(results, getattr(asset, "sha256", None))
        strongest = summary["strongest"]
        coverage = f"{summary['coverage']}/{summary['expected']} scores"
        self.signal_label.setText(
            f"Strongest tamper signal: {strongest:.2f}/100 · {coverage}"
            if strongest is not None
            else f"Tamper signal: unavailable · {coverage}"
        )
        self.signal_bar.setVisible(strongest is not None)
        self.signal_bar.setValue(round(strongest * 100) if strongest is not None else 0)
        spread = summary["spread"]
        scores = summary["scores"]
        if spread is None:
            self.comparison_note.setText(
                "Model comparison unavailable: two unique source-matched scores are required."
            )
        else:
            self.comparison_note.setText(
                f"DiffNet {scores['DiffNet']:.2f}/100 | TruFor {scores['TruFor']:.2f}/100\n"
                f"Raw score gap: {spread:.2f} points. Compare maps during manual review; "
                "agreement does not establish authenticity."
            )
        risk = (
            assessment
            if isinstance(assessment, dict)
            else assess_risk(results, getattr(asset, "sha256", None))
        )
        level = risk.get("level", "Inconclusive")
        score = risk.get("score")
        label = f"Risk: {level}" + (
            f" · Fusion index {score * 100:.2f}/100" if isinstance(score, (float, int)) else ""
        )
        self.risk_note.setText(
            label + "\n" + risk.get("reason", "") + "\n" + risk.get("action", "Manual review")
        )
        self.risk_note.setToolTip(
            "Research-only decision support. Never an automatic authenticity or identity decision."
            + (f"\nProfile SHA-256: {risk['profile_id']}" if risk.get("profile_id") else "")
        )
        dark = self.palette().base().color().lightness() < 128
        colors = {
            "Low": "#72c8a4" if dark else "#196744",
            "Medium": "#f4cb75" if dark else "#946200",
            "High": "#f5a36a" if dark else "#a04a10",
            "Critical": "#ff9292" if dark else "#a02323",
        }
        self.risk_note.setStyleSheet(f"color: {colors[level]};" if level in colors else "")
        self.results = {
            r["model"]: r
            for r in results
            if r.get("model") in MODELS
            and r.get("source_sha256") == getattr(asset, "sha256", None)
            and r.get("status") == "Experimental result"
        }
        previous = self.model.currentData()
        self.model.blockSignals(True)
        self.model.clear()
        for name in MODELS:
            result = self.results.get(name, {})
            available = result.get("localization") is not None
            self.model.addItem(name if available else f"{name} (no map)", name)
        selected = next(
            (name for name in MODELS if self.results.get(name, {}).get("localization") is not None),
            None,
        )
        if previous and self.results.get(previous, {}).get("localization") is not None:
            selected = previous
        self.model.setCurrentIndex(max(0, self.model.findData(selected)))
        self.model.blockSignals(False)
        self._model_changed()

    def _model_changed(self, *_):
        self.mode.blockSignals(True)
        self.mode.clear()
        self.mode.addItem("Original", "original")
        result = self.results.get(self.model.currentData())
        if result and result.get("localization") is not None:
            self.mode.addItem("Heatmap overlay", "overlay")
            self.mode.addItem("Localization map", "localization")
            if result.get("confidence_map") is not None:
                self.mode.addItem("Reliability map", "confidence")
            self.mode.setCurrentIndex(1)
        self.mode.blockSignals(False)
        self.mode.setEnabled(self.mode.count() > 1)
        self.refresh()

    def refresh(self, *_):
        mode = self.mode.currentData()
        self.opacity.setEnabled(mode == "overlay")
        self.opacity_label.setEnabled(mode == "overlay")
        self.opacity_label.setText(
            f"Overlay opacity: {self.opacity.value()}%"
            if mode == "overlay"
            else "Opacity (overlay only)"
        )
        if self.asset is None:
            self.viewer.show_empty()
            return
        result = self.results.get(self.model.currentData())
        if not result or mode == "original":
            self.viewer.set_asset(self.asset, preserve_view=True)
            self.note.setText(
                f"{self.model.currentData()}: no visual map saved. Run AI models to generate maps."
                if not result or result.get("localization") is None
                else "Original image · compare with model observations."
            )
            return
        field = "confidence_map" if mode == "confidence" else "localization"
        try:
            self.viewer.set_asset(
                render_map(self.asset, result[field], mode, self.opacity.value() / 100),
                preserve_view=True,
            )
            self.note.setText(
                "Reliability: black = low, white = high. Not a probability of authenticity."
                if mode == "confidence"
                else "Fixed 0–1 model scale: dark = lower response, bright = higher response. Experimental localization, not proof of editing."
            )
        except (ValueError, KeyError):
            self.viewer.show_empty()
            self.note.setText(
                "Visual evidence unavailable: source alignment or map validation failed."
            )
