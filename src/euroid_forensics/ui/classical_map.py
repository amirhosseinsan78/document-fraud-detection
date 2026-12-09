"""Read-only, descriptive diagnostic maps for the classical review tab."""

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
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


class ClassicalDetailsDialog(QDialog):
    """Display measured feature correspondences or a directional residual spectrum."""

    def __init__(self, asset, name, details, parent=None):
        super().__init__(parent)
        self.setWindowTitle(name + " - diagnostic details")
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        note = QLabel()
        note.setWordWrap(True)
        layout.addWidget(note)
        self.original = ImageView()
        self.original.set_asset(asset)
        layout.addWidget(self.original, 1)
        if "pairs" in details:
            pairs = details["pairs"]
            note.setText(
                f"{len(pairs)} displayed feature correspondences (up to 200). "
                "Lines connect similar features, not confirmed duplicated or altered regions."
            )
            pen = QPen(QColor("#40c9e9"), 1.5)
            pen.setCosmetic(True)
            dot = QPen(QColor("#f8c76a"), 2)
            dot.setCosmetic(True)
            for x1, y1, x2, y2 in pairs:
                self.original.scene().addLine(x1, y1, x2, y2, pen).setZValue(2)
                self.original.scene().addEllipse(x1 - 2, y1 - 2, 4, 4, dot).setZValue(3)
                self.original.scene().addEllipse(x2 - 2, y2 - 2, 4, 4, dot).setZValue(3)
        else:
            x, y, w, h = details["rect"]
            if min(w, h) >= 32:
                self.original.set_region(Region(x, y, w, h))
            note.setText(
                "Directional residual spectrum for the marked sample. "
                "Bins are averaged for display; peaks can arise from ordinary print or acquisition."
            )
            chart = SpectrumWidget(details["spectra"])
            layout.addWidget(chart)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)


class SpectrumWidget(QWidget):
    def __init__(self, spectra):
        super().__init__()
        self.spectra = spectra
        self.setMinimumHeight(180)
        self.setAccessibleName("Directional residual spectrum, relative amplitude by frequency bin")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().base())
        painter.setPen(self.palette().text().color())
        left, top, right, bottom = 45, 30, self.width() - 15, self.height() - 28
        if right <= left or bottom <= top:
            return
        peak = max(1.0, max(max(s["values"]) for s in self.spectra))
        painter.drawLine(left, top, left, bottom)
        painter.drawLine(left, bottom, right, bottom)
        painter.drawText(5, top + 5, f"{peak:.1f}")
        painter.drawText(22, bottom, "0")
        painter.drawText(left, bottom + 18, "Low frequency")
        painter.drawText(max(left, right - 95), bottom + 18, "High frequency")
        for i, series in enumerate(self.spectra):
            color = QColor("#35a8d8" if series["axis"] == "Vertical" else "#dba84e")
            painter.setPen(QPen(color, 2))
            painter.drawText(left + i * 115, 18, series["axis"])
            values = series["values"]
            points = [
                (
                    round(left + j * (right - left) / max(1, len(values) - 1)),
                    round(bottom - v / peak * (bottom - top)),
                )
                for j, v in enumerate(values)
            ]
            for a, b in zip(points, points[1:]):
                painter.drawLine(*a, *b)
            if len(points) == 1:
                painter.drawPoint(*points[0])
        painter.end()
