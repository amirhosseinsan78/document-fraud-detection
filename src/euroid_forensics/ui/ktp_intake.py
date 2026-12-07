"""KTP-el WNI intake and local pending-review queue."""

import sqlite3
from functools import partial
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from euroid_forensics.domain.ktp_intake import (
    ADDRESS_STATES,
    FIELDS,
    OPTIONS,
    PROFILE_REVISION,
    FieldError,
    validate_fields,
)
from euroid_forensics.image_processing.loading import decode_image, read_image_bytes
from euroid_forensics.ocr.ktp import MISMATCH, UNCERTAIN, assess_card
from euroid_forensics.storage.case_repository import RETURNED, CaseRepository, SubmissionReceipt
from euroid_forensics.ui.ktp_admin import CaseReviewDialog
from euroid_forensics.ui.worker import Worker


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _button(title, callback):
    button = QPushButton(title)
    button.setAutoDefault(False)
    button.clicked.connect(callback)
    return button


def _scroll(content):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(content)
    return area


def _load_attachment(path, cancel):
    data = read_image_bytes(path)
    return data, decode_image(data, path.name)


class KtpIntakeDialog(QDialog):
    steps = ("Document", "Card details", "Card photo", "Review and submit", "Receipt")

    def __init__(self, repository: CaseRepository, parent=None):
        super().__init__(parent)
        self.repository = repository
        self.case_id = uuid4().hex
        self.revision = None
        self.returned = None
        self.attachment = None
        self.worker = None
        self.inputs = {}
        self.address_options = {}
        self.setWindowTitle("Indonesia KTP-el intake")
        self.resize(900, 720)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.addWidget(_label("Local pilot workspace · Synthetic cases only"))
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        intake = QWidget()
        layout = QVBoxLayout(intake)
        self.title = _label()
        self.title.setObjectName("title")
        layout.addWidget(self.title)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.pages.addWidget(self._document_page())
        self.pages.addWidget(self._form_page())
        self.pages.addWidget(self._photo_page())
        self.pages.addWidget(self._review_page())
        self.pages.addWidget(self._receipt_page())
        self.message = _label()
        self.message.setObjectName("notice")
        layout.addWidget(self.message)
        nav = QHBoxLayout()
        self.back = _button("Back", lambda: self._show_step(self.pages.currentIndex() - 1))
        self.next = _button("Continue", self._advance)
        self.next.setObjectName("primary")
        nav.addWidget(self.back)
        nav.addStretch()
        nav.addWidget(self.next)
        layout.addLayout(nav)
        self.tabs.addTab(intake, "New case")
        self.tabs.addTab(self._queue_page(), "Admin queue")
        self.tabs.currentChanged.connect(self._tab_changed)
        self._show_step(0)

    def _document_page(self):
        page = QWidget()
        form = QFormLayout(page)
        self.country = QComboBox()
        self.country.addItems(["Select country", "Indonesia"])
        self.document = QComboBox()
        self.document.addItem("Select document")
        self.document.setEnabled(False)
        self.country.currentIndexChanged.connect(self._update_documents)
        form.addRow("Country", self.country)
        form.addRow("Document", self.document)
        form.addRow("Profile", _label(PROFILE_REVISION))
        form.addRow(_button("Open a case returned for correction…", self._find_returned))
        return page

    def _update_documents(self, index):
        self.document.clear()
        self.document.addItem("Select document")
        if index:
            self.document.addItem("KTP-el WNI · Physical national identity card")
        self.document.setEnabled(bool(index))

    def _form_page(self):
        page = QWidget()
        form = QFormLayout(page)
        for field in FIELDS:
            if field.key == "gender":
                entry = QComboBox()
                entry.addItems(["", *OPTIONS])
            else:
                entry = QLineEdit()
                entry.setMaxLength(200)
                if field.key in {"birth_date", "issue_date"}:
                    entry.setPlaceholderText("DD-MM-YYYY")
            entry.setAccessibleName(field.label)
            self.inputs[field.key] = entry
            if field.address_status:
                options = QComboBox()
                options.setAccessibleName(f"{field.label} field status")
                options.addItems(["As printed", *ADDRESS_STATES])
                options.currentIndexChanged.connect(lambda index, e=entry: e.setEnabled(index == 0))
                self.address_options[field.key] = options
                row = QHBoxLayout()
                row.addWidget(entry, 1)
                row.addWidget(options)
                form.addRow(field.label, row)
            else:
                form.addRow(field.label + (" (optional)" if not field.required else ""), entry)
        return _scroll(page)

    def _photo_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.addWidget(_label("Upload one JPG or PNG of the side with the portrait, name and NIK."))
        box.addWidget(_label("Keep all edges visible. Limit: 25 MiB and 24 megapixels."))
        self.preview = _label("No photo selected")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.preview, 1)
        self.confirm_side = QCheckBox("This photo shows the portrait and NIK.")
        self.confirm_side.setEnabled(False)
        box.addWidget(self.confirm_side)
        self.choose = _button("Choose or replace photo…", self._choose_photo)
        self.remove = _button("Remove photo", self._clear_photo)
        self.remove.setEnabled(False)
        box.addWidget(self.choose)
        box.addWidget(self.remove)
        return page

    def _review_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        self.review_photo = _label()
        self.review_photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.review_photo)
        self.review_fields = _label()
        box.addWidget(self.review_fields)
        box.addStretch()
        return _scroll(page)

    def _receipt_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        self.receipt = _label()
        self.receipt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.receipt)
        self.edit_returned = _button("Edit and resubmit", self._edit_returned)
        box.addWidget(self.edit_returned)
        box.addWidget(_button("Open admin queue", lambda: self.tabs.setCurrentIndex(1)))
        box.addWidget(_button("Start another case", self._reset))
        box.addStretch()
        return page

    def _queue_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.addWidget(_label("Latest 100 submissions · choose a row to review the form and photo"))
        self.queue_note = _label()
        box.addWidget(self.queue_note)
        self.queue = QTableWidget(0, 4)
        self.queue.setHorizontalHeaderLabels(["Case ID", "Submitted (UTC)", "Document", "Status"])
        self.queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue.cellClicked.connect(self._open_review)
        self.queue.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.queue.horizontalHeader().setStretchLastSection(True)
        box.addWidget(self.queue, 1)
        box.addWidget(
            _button("Open selected case", lambda: self._open_review(self.queue.currentRow()))
        )
        box.addWidget(_button("Refresh queue", self._refresh))
        return page

    def _values(self):
        values = {
            key: entry.currentText() if isinstance(entry, QComboBox) else entry.text()
            for key, entry in self.inputs.items()
        }
        states = {
            key: choice.currentText()
            for key, choice in self.address_options.items()
            if choice.currentIndex()
        }
        return values, states

    def _show_step(self, step):
        self.pages.setCurrentIndex(step)
        self.title.setText(self.steps[step])
        self.message.clear()
        self.back.setVisible(0 < step < 4)
        self.next.setVisible(step < 4)
        self.next.setText("Submit case" if step == 3 else "Continue")

    def _advance(self):
        step = self.pages.currentIndex()
        try:
            if step == 0 and (not self.country.currentIndex() or not self.document.currentIndex()):
                raise ValueError("Select Indonesia and the KTP-el WNI document.")
            if step >= 1:
                form = validate_fields(*self._values())
            if step >= 2 and (self.attachment is None or not self.confirm_side.isChecked()):
                raise ValueError("Add and confirm the photo showing the portrait and NIK.")
        except FieldError as exc:
            self._show_step(1)
            self.address_options.get(exc.key, self.inputs[exc.key]).setFocus()
            self.message.setText(str(exc))
            return
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        if step == 2:
            self.review_photo.setPixmap(self.preview.pixmap())
            self.review_fields.setText(
                "\n".join(
                    f"{field.label}: {form[field.key]['value'] or form[field.key]['state']}"
                    for field in FIELDS
                )
            )
        if step == 3:
            data, sha = self.attachment
            values, states = self._values()
            self._run(partial(self._submit, values, states, data, sha), self._show_receipt)
        else:
            self._show_step(step + 1)

    def _choose_photo(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "Choose NIK-side photo", "", "Images (*.jpg *.jpeg *.png)"
        )
        if filename:
            self._clear_photo()
            self._run(partial(_load_attachment, Path(filename)), self._show_photo)

    def _clear_photo(self):
        self.attachment = None
        self.preview.setText("No photo selected")
        self.confirm_side.setChecked(False)
        self.confirm_side.setEnabled(False)
        self.remove.setEnabled(False)

    def _show_photo(self, result):
        data, asset = result
        self.attachment = data, asset.sha256
        image = QImage(
            asset.bgr.data,
            asset.width,
            asset.height,
            asset.bgr.strides[0],
            QImage.Format.Format_BGR888,
        )
        preview = image.scaled(
            560, 410, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self.preview.setPixmap(QPixmap.fromImage(preview))
        self.confirm_side.setEnabled(True)
        self.remove.setEnabled(True)

    def _run(self, job, done):
        self.message.setText("Working…")
        self.pages.setEnabled(False)
        self.back.setEnabled(False)
        self.next.setEnabled(False)
        self.worker = Worker(job, self)
        self.worker.succeeded.connect(done, Qt.ConnectionType.QueuedConnection)
        self.worker.failed.connect(self.message.setText, Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.worker.start()

    def _finished(self):
        self.worker.wait()
        self.worker.deleteLater()
        self.worker = None
        self.pages.setEnabled(True)
        self.back.setEnabled(True)
        self.next.setEnabled(True)
        if self.message.text() == "Working…":
            self.message.clear()

    def _submit(self, values, states, data, sha, cancel):
        assessment = assess_card(data, values, states)
        try:
            self.repository.submit(
                self.case_id,
                values,
                states,
                data,
                sha,
                ocr=assessment,
                expected_revision=self.revision,
            )
            return self.repository.receipt(self.case_id)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not submit the case. Your draft is ready to retry.") from exc

    def _show_receipt(self, receipt: SubmissionReceipt):
        self._show_step(4)
        self.review_photo.clear()
        self.review_fields.clear()
        returned = receipt.status == RETURNED
        self.returned = receipt if returned else None
        self.edit_returned.setVisible(returned)
        checks = receipt.ocr.get("fields", {})
        text = [f"{receipt.status} · Case ID: {receipt.case_id}"]
        if returned:
            text.append("Check these fields against the card. Edit the form or replace the photo.")
            values, _ = self._values()
            text.extend(
                f"{field.label}: form {values[field.key]} · photo {checks[field.key]['value']}"
                for field in FIELDS
                if checks.get(field.key, {}).get("status") == MISMATCH
            )
        else:
            self._clear_photo()
            if receipt.ocr.get("note") or any(
                row.get("status") == UNCERTAIN for row in checks.values()
            ):
                text.append("The admin will review fields OCR could not verify.")
        self.receipt.setText("\n\n".join(text))
        if self.tabs.currentIndex() == 1:
            self._refresh()

    def _edit_returned(self):
        if self.returned is None:
            return
        self.revision = self.returned.revision
        self._show_step(1)
        self.message.setText(
            "Correct the indicated fields or replace the photo, then submit again."
        )

    def _find_returned(self):
        case_id, ok = QInputDialog.getText(self, "Open returned case", "Case ID from the receipt")
        if ok and case_id.strip():
            self._run(partial(self._load_returned, case_id.strip()), self._restore_returned)

    def _load_returned(self, case_id, cancel):
        try:
            case = self.repository.load_review(case_id)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not open the returned case. Try again.") from exc
        if case.status != RETURNED:
            raise ValueError("This case is not awaiting correction.")
        photo = None
        if case.image:
            try:
                asset = decode_image(case.image, "ktp.jpg")
                if asset.sha256 == case.image_sha256:
                    photo = case.image, asset
            except ValueError:
                pass
        return case, photo

    def _restore_returned(self, result):
        case, photo = result
        self._reset()
        self.case_id = case.case_id
        self.country.setCurrentIndex(1)
        self.document.setCurrentIndex(1)
        for key, widget in self.inputs.items():
            field = case.fields.get(key, {})
            value = field.get("value") or ""
            if isinstance(widget, QComboBox):
                widget.setCurrentText(value)
            else:
                widget.setText(value)
            state = field.get("state")
            if key in self.address_options and state in ADDRESS_STATES:
                self.address_options[key].setCurrentText(state)
        if photo:
            self._show_photo(photo)
            self.confirm_side.setChecked(True)
        self._show_receipt(SubmissionReceipt(case.case_id, case.status, case.revision, case.ocr))

    def _reset(self):
        self.case_id = uuid4().hex
        self.revision = None
        self.returned = None
        self._clear_photo()
        for entry in self.inputs.values():
            if isinstance(entry, QComboBox):
                entry.setCurrentIndex(0)
            else:
                entry.clear()
        for choice in self.address_options.values():
            choice.setCurrentIndex(0)
        self._show_step(1)

    def _tab_changed(self, index):
        if index == 1:
            self._refresh()

    def _refresh(self):
        try:
            rows = self.repository.list_cases()
        except (sqlite3.Error, OSError, ValueError):
            self.queue.setRowCount(0)
            self.queue_note.setText("Could not load the queue. Try refreshing.")
            return
        self.queue.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, value in enumerate(row):
                self.queue.setItem(index, column, QTableWidgetItem(value))
        self.queue_note.setText("" if rows else "No submitted cases.")

    def _open_review(self, row, _column=0):
        if row < 0:
            self.queue_note.setText("Select a submitted case first.")
            return
        item = self.queue.item(row, 0)
        if item is None:
            return
        dialog = CaseReviewDialog(self.repository, item.text(), self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        self._refresh()

    def done(self, result):
        if self.worker is None:
            super().done(result)
