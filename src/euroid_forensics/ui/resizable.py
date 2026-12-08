"""Resizable desktop workspaces with scroll fallback on compact windows."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QBoxLayout, QFrame, QScrollArea, QVBoxLayout, QWidget


def scrollable_workspace(content: QWidget) -> QScrollArea:
    """Allow shrinking below a dense layout's minimum without clipping controls."""
    area = QScrollArea()
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setWidget(content)
    area.setMinimumSize(0, 0)
    return area


def dialog_workspace(dialog, width: int, height: int, *, scroll=True) -> QVBoxLayout:
    """Keep native resize borders and maximize/restore for modal review windows."""
    dialog.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
    dialog.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
    dialog.setSizeGripEnabled(True)
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    if scroll:
        content = QWidget()
        layout = QVBoxLayout(content)
        outer.addWidget(scrollable_workspace(content))
    else:
        layout = outer
    dialog.setMinimumSize(480, 360)
    dialog.resize(width, height)
    return layout


class CompactPageLayout(QVBoxLayout):
    """Use the actual minimum height rather than wrapped preferred height in a scroll area."""

    def hasHeightForWidth(self):
        return False

    def heightForWidth(self, width):
        return -1


class AdaptiveToolbar(QWidget):
    """Keep groups of controls together, wrapping into two rows when narrow."""

    def __init__(self, *groups):
        super().__init__()
        self.bar = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.bar.setContentsMargins(0, 0, 0, 0)
        self.bar.setSpacing(4)
        self.groups = groups
        for group in groups:
            self.bar.addWidget(group)
        self.bar.addStretch()
        self.reflow(0)

    def reflow(self, width):
        needed = sum(group.minimumSizeHint().width() for group in self.groups) + 8
        direction = (
            QBoxLayout.Direction.LeftToRight
            if width >= needed
            else QBoxLayout.Direction.TopToBottom
        )
        if self.bar.direction() != direction:
            self.bar.setDirection(direction)

    def resizeEvent(self, event):
        self.reflow(event.size().width())
        super().resizeEvent(event)
