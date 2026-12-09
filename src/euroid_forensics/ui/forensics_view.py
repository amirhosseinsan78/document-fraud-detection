"""Examiner-only visualization; results are not an authenticity verdict."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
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
from euroid_forensics.ui.resizable import AdaptiveToolbar


class ForensicsView(QWidget):
    def __init__(self, parent=None, *, results_table=None):
        super().__init__(parent)
        self.asset = None
        self.results = {}
        self.results_table = results_table
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        calibration = QFrame()
        calibration.setObjectName("card")
        calibration_layout = QVBoxLayout(calibration)
        calibration_layout.setContentsMargins(12, 8, 12, 8)
        calibration_layout.setSpacing(3)
        self.risk_heading = QLabel("KTP-el calibration")
        heading_font = self.risk_heading.font()
        heading_font.setBold(True)
        self.risk_heading.setFont(heading_font)
        calibration_layout.addWidget(self.risk_heading)
        self.risk_note = QLabel()
        self.risk_note.setTextFormat(Qt.TextFormat.PlainText)
        self.risk_note.setWordWrap(True)
        calibration_layout.addWidget(self.risk_note)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        image_panel = QWidget()
        image_layout = QVBoxLayout(image_panel)
        image_layout.setContentsMargins(4, 4, 4, 4)
        image_layout.setSpacing(4)
        sidebar = QWidget()
        sidebar.setMinimumWidth(340)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(8, 4, 4, 4)
        side.setSpacing(6)
        side.addWidget(calibration)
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
        self.model.setMinimumContentsLength(9)
        self.model.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.mode.setMinimumContentsLength(12)
        self.mode.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        model_group = QWidget()
        model_row = QHBoxLayout(model_group)
        model_row.setContentsMargins(0, 0, 0, 0)
        model_row.addWidget(QLabel("Model"))
        model_row.addWidget(self.model, 1)
        mode_group = QWidget()
        mode_row = QHBoxLayout(mode_group)
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.addWidget(QLabel("View"))
        mode_row.addWidget(self.mode, 1)
        opacity_group = QWidget()
        opacity_row = QHBoxLayout(opacity_group)
        opacity_row.setContentsMargins(0, 0, 0, 0)
        self.opacity.setMinimumWidth(64)
        opacity_row.addWidget(self.opacity_label)
        opacity_row.addWidget(self.opacity, 1)
        self.comparison_note = QLabel()
        self.comparison_note.setWordWrap(True)
        self.comparison_note.setTextFormat(Qt.TextFormat.PlainText)
        self.comparison_note.setAccessibleName("Raw model comparison")
        self.comparison_note.setToolTip(
            "Models have different response scales. This descriptive gap is not a calibrated disagreement probability or risk threshold. Compare localization maps and independent evidence."
        )
        self.note = QLabel("Run a model to obtain visual evidence.")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        if results_table is not None:
            side.addWidget(results_table)
        side.addWidget(self.comparison_note)
        side.addStretch()
        zoom_group = QWidget()
        zoom = QHBoxLayout(zoom_group)
        zoom.setContentsMargins(0, 0, 0, 0)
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
            widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        zoom_group.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        preview_controls = AdaptiveToolbar(zoom_group, opacity_group)
        map_controls = AdaptiveToolbar(model_group, mode_group)
        image_panel.setMinimumWidth(
            max(
                group.minimumSizeHint().width()
                for group in (zoom_group, opacity_group, model_group, mode_group)
            )
            + 8
        )
        for toolbar in (map_controls, preview_controls):
            toolbar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            image_layout.addWidget(toolbar)
        image_layout.addWidget(self.viewer, 1)
        image_layout.addWidget(self.note)
        self.splitter.addWidget(image_panel)
        self.splitter.addWidget(sidebar)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([680, 400])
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
            Qt.Orientation.Horizontal if event.size().width() >= 820 else Qt.Orientation.Vertical
        )
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
            self.splitter.setSizes(
                [650, 390] if orientation == Qt.Orientation.Horizontal else [350, 160]
            )
        super().resizeEvent(event)

    def set_results(self, asset, results, *, assessment=None, basis=""):
        self.asset = asset
        summary = summarize_scores(results, getattr(asset, "sha256", None))
        spread = summary["spread"]
        comparison = (
            "Score comparison requires both models."
            if spread is None
            else f"Raw score gap: {spread:.2f} points"
        )
        if self.results_table is None:
            scores = " · ".join(
                f"{name} {score:.2f}/100" for name, score in summary["scores"].items()
            )
            comparison = "\n".join(filter(None, (scores, comparison)))
        self.comparison_note.setText(comparison)
        risk = (
            assessment
            if isinstance(assessment, dict)
            else assess_risk(results, getattr(asset, "sha256", None))
        )
        self.set_assessment(risk, basis=basis)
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

    def set_assessment(self, risk, *, basis=""):
        self.risk_heading.setText("KTP-el calibration" + (f" · {basis}" if basis else ""))
        level = risk.get("level", "Inconclusive")
        score = risk.get("score")
        label = f"Risk: {level}" + (
            f" · Fusion index {score * 100:.2f}/100" if isinstance(score, (float, int)) else ""
        )
        self.risk_note.setText(
            label + "\n" + " ".join(filter(None, (risk.get("reason"), risk.get("action"))))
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

    def _model_changed(self, model_index=None):
        # Keep the view when comparing engines, but default to Overlay for a new result.
        previous_mode = (
            self.mode.currentData() if model_index is not None and self.mode.isEnabled() else None
        )
        self.mode.blockSignals(True)
        self.mode.clear()
        self.mode.addItem("Original", "original")
        result = self.results.get(self.model.currentData())
        if result and result.get("localization") is not None:
            self.mode.addItem("Heatmap overlay", "overlay")
            self.mode.addItem("Localization map", "localization")
            if result.get("confidence_map") is not None:
                self.mode.addItem("Reliability map", "confidence")
            previous_index = self.mode.findData(previous_mode)
            self.mode.setCurrentIndex(previous_index if previous_index >= 0 else 1)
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
