"""Country and document selection for the local review workspace."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class HomePage(QWidget):
    profile_selected = Signal(object)

    def __init__(self, profiles, parent=None):
        super().__init__(parent)
        self.profiles = tuple(profiles)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        header = QHBoxLayout()
        header.addStretch()
        self.tools_button = QToolButton()
        self.tools_button.setText("Tools && settings")
        self.tools_button.setAccessibleName("Tools and settings")
        self.tools_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.tools_menu = QMenu(self.tools_button)
        self.tools_button.setMenu(self.tools_menu)
        header.addWidget(self.tools_button)
        root.addLayout(header)
        root.addStretch(1)

        content = QWidget()
        self.content = content
        content.setMaximumWidth(1000)
        layout = QVBoxLayout(content)
        layout.setSpacing(20)
        logo = QLabel("E / ID")
        logo.setObjectName("badge")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(logo, alignment=Qt.AlignmentFlag.AlignHCenter)
        brand = QLabel("EuroID Forensics")
        brand.setObjectName("homeBrand")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(brand)
        subtitle = QLabel("Document review workspace")
        subtitle.setObjectName("eyebrow")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(subtitle)
        layout.addSpacing(18)

        question = QLabel("What do you want to analyze?")
        question.setObjectName("title")
        question.setWordWrap(True)
        question.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(question)
        hint = QLabel("Select the issuing country and document type.")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

        self.cards = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.cards.setSpacing(16)
        self.country_list = QListWidget()
        self.document_list = QListWidget()
        self.cards.addWidget(self._card("Country", "Issuing country", self.country_list), 1)
        self.cards.addWidget(
            self._card("Document type", "Supported documents", self.document_list), 1
        )
        layout.addLayout(self.cards)
        self.continue_button = QPushButton("Continue")
        self.continue_button.setObjectName("primary")
        self.continue_button.setMinimumSize(200, 46)
        self.continue_button.setEnabled(False)
        self.continue_button.clicked.connect(self._continue)
        layout.addWidget(self.continue_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        root.addWidget(content, alignment=Qt.AlignmentFlag.AlignHCenter)
        root.addStretch(1)
        footer = QLabel(
            "MVP v0.1  /  Local workspace  /  Supports human review, not proof of authenticity."
        )
        footer.setObjectName("eyebrow")
        footer.setWordWrap(True)
        root.addWidget(footer)

        self.country_list.currentItemChanged.connect(self._country_changed)
        self.document_list.currentItemChanged.connect(self._document_changed)
        countries = {profile.country: profile.country_label for profile in self.profiles}
        for code, label in sorted(countries.items(), key=lambda item: item[1]):
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, code)
            if code == "IDN":
                item.setIcon(self._indonesia_flag())
            self.country_list.addItem(item)
        if self.country_list.count():
            self.country_list.setCurrentRow(0)

    @staticmethod
    def _card(title, hint, choices):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        label = QLabel(title)
        label.setObjectName("homeSection")
        layout.addWidget(label)
        caption = QLabel(hint)
        caption.setObjectName("eyebrow")
        layout.addWidget(caption)
        choices.setObjectName("homeChoices")
        choices.setAccessibleName(title)
        choices.setWordWrap(True)
        choices.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        choices.setIconSize(QSize(32, 22))
        choices.setMinimumHeight(70)
        choices.setMaximumHeight(110)
        layout.addWidget(choices)
        return card

    @staticmethod
    def _indonesia_flag():
        flag = QPixmap(32, 22)
        flag.fill(QColor("#ffffff"))
        painter = QPainter(flag)
        painter.fillRect(0, 0, 32, 11, QColor("#ce1126"))
        painter.end()
        return QIcon(flag)

    def resizeEvent(self, event):
        self.content.setFixedWidth(max(300, min(1000, event.size().width() - 48)))
        self.cards.setDirection(
            QBoxLayout.Direction.LeftToRight
            if event.size().width() >= 700
            else QBoxLayout.Direction.TopToBottom
        )
        super().resizeEvent(event)

    def _country_changed(self, current, _previous):
        self.document_list.clear()
        if current is not None:
            country = current.data(Qt.ItemDataRole.UserRole)
            for profile in self.profiles:
                if profile.country == country:
                    item = QListWidgetItem(profile.document_label)
                    item.setData(Qt.ItemDataRole.UserRole, (profile.scope, profile.revision))
                    self.document_list.addItem(item)
        if self.document_list.count() == 1:
            self.document_list.setCurrentRow(0)
        self._document_changed(self.document_list.currentItem(), None)

    def _document_changed(self, current, _previous):
        self.continue_button.setEnabled(current is not None)

    def _continue(self):
        current = self.document_list.currentItem()
        if current is not None:
            self.profile_selected.emit(tuple(current.data(Qt.ItemDataRole.UserRole)))
