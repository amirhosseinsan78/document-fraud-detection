"""Read-only, descriptive diagnostic maps for the classical review tab."""

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from euroid_forensics.domain.models import Region
from euroid_forensics.ui.image_view import ImageView


class ClassicalMapDialog(QDialog):
    def __init__(self, asset, name, rect, values, unit, parent=None):
        super().__init__(parent)
        self.setWindowTitle(name + " - diagnostic map")
        self.resize(920, 560)
        layout = QVBoxLayout(self)
        note = QLabel(
            "Descriptive map only. Colors represent measured values, not likelihood of tampering. Unmeasured areas are not shown."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        columns = QHBoxLayout()
        original = QWidget()
        original_layout = QVBoxLayout(original)
        original_layout.addWidget(QLabel("Original photo / measured area"))
        self.original = ImageView()
        self.original.set_asset(asset)
        x, y, w, h = rect
        if min(w, h) >= 32:
            self.original.set_region(Region(x, y, w, h))
        original_layout.addWidget(self.original, 1)
        columns.addWidget(original, 1)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(QLabel("Measured area / coarse grid"))
        # A per-map display scale, explicitly labelled. Never a calibrated risk scale.
        low, high = float(values.min()), float(values.max())
        scaled = (
            np.zeros(values.shape, np.uint8)
            if high == low
            else np.rint((values - low) / (high - low) * 255).astype(np.uint8)
        )
        # Keep the measured region's aspect ratio rather than the grid's.
        factor = 360 / max(w, h)
        scaled = cv2.resize(
            scaled,
            (max(1, round(w * factor)), max(1, round(h * factor))),
            interpolation=cv2.INTER_NEAREST,
        )
        colors = cv2.applyColorMap(scaled, cv2.COLORMAP_VIRIDIS)
        rgb = cv2.cvtColor(colors, cv2.COLOR_BGR2RGB)
        image = QImage(
            rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format.Format_RGB888
        ).copy()
        self.map_label = QLabel()
        self.map_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.map_label.setMinimumSize(140, 140)
        self.map_label.setPixmap(
            QPixmap.fromImage(image).scaled(
                360,
                360,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        )
        right_layout.addWidget(self.map_label, 1)
        legend = QLabel(
            f"{unit}: {low:.3f} to {high:.3f} (local display scale). Grid {values.shape[1]} x {values.shape[0]}."
        )
        legend.setWordWrap(True)
        right_layout.addWidget(legend)
        columns.addWidget(right, 1)
        layout.addLayout(columns, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
