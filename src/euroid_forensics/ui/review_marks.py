"""Accessible status icons for the case review tabs and results."""

from enum import IntEnum
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


class ReviewMark(IntEnum):
    INFO = 0
    PASS = 1
    COMPLETE = 2
    REVIEW = 3
    RISK = 4


LABELS = {
    ReviewMark.INFO: "Informational or not checked",
    ReviewMark.PASS: "Local check passed",
    ReviewMark.COMPLETE: "Completed; limited conclusion",
    ReviewMark.REVIEW: "Needs review",
    ReviewMark.RISK: "Risk or discrepancy",
}

_COLORS = {
    ReviewMark.INFO: ("#596779", "#a4b3c6"),
    ReviewMark.PASS: ("#16794b", "#62d9a1"),
    ReviewMark.COMPLETE: ("#32658d", "#80b8e5"),
    ReviewMark.REVIEW: ("#946200", "#f4cb75"),
    ReviewMark.RISK: ("#b42318", "#ff8888"),
}

_STROKES = {
    ReviewMark.INFO: ((5, 8, 11, 8),),
    ReviewMark.PASS: ((3, 8, 6, 11), (6, 11, 13, 4)),
    ReviewMark.COMPLETE: ((8, 3, 8, 4), (8, 7, 8, 13)),
    ReviewMark.REVIEW: ((8, 3, 8, 9), (8, 12, 8, 13)),
    ReviewMark.RISK: ((4, 4, 12, 12), (12, 4, 4, 12)),
}


@lru_cache(maxsize=16)
def _icon(mark, dark, shape=None):
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(_COLORS[mark][int(dark)]), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        for stroke in _STROKES[mark if shape is None else shape]:
            painter.drawLine(*stroke)
    return QIcon(pixmap)


def status_icon(widget, mark):
    dark = widget.palette().base().color().lightness() < 128
    return _icon(mark, dark)


def mark_item(table, item, mark):
    item.setIcon(status_icon(table, mark))
    item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, LABELS[mark])


def mark_measurement_item(table, item, status):
    """Execution indicators, deliberately distinct from authenticity review marks."""
    mark, shape, label = {
        "Descriptive only": (
            ReviewMark.COMPLETE,
            ReviewMark.PASS,
            "Measurement completed; no authenticity conclusion",
        ),
        "Not applicable": (
            ReviewMark.INFO,
            ReviewMark.INFO,
            "Measurement not applicable",
        ),
    }.get(
        status,
        (
            ReviewMark.REVIEW,
            ReviewMark.RISK,
            "Measurement unavailable; needs review",
        ),
    )
    dark = table.palette().base().color().lightness() < 128
    item.setIcon(_icon(mark, dark, shape))
    item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, label)
