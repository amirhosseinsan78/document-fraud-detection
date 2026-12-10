"""KTP-el WNI intake and local pending-review queue."""

import sqlite3
from copy import deepcopy
from functools import partial
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from euroid_forensics.document_validation.profiles import DOCUMENT_PROFILES, KTP_PROFILE
from euroid_forensics.domain.ktp_intake import (
    ADDRESS_STATES,
    FIELDS,
    OPTIONS,
    FieldError,
)
from euroid_forensics.domain.review_queue import filter_queue, queue_counts
from euroid_forensics.image_processing.loading import decode_image, read_image_bytes
from euroid_forensics.ocr.ktp import (
    MISMATCH,
    NO_VALUE,
    OCR_ONLY,
    UNCERTAIN,
    assess_saved_card,
    compare_fields,
)
from euroid_forensics.storage.case_repository import (
    APPROVED,
    PENDING,
    PHOTO_REQUESTED,
    REJECTED,
    RETURNED,
    CaseRepository,
    SubmissionReceipt,
)
from euroid_forensics.ui.image_view import ImageView
from euroid_forensics.ui.ktp_admin import CaseReviewDialog
from euroid_forensics.ui.ocr_progress import OcrProgress
from euroid_forensics.ui.resizable import dialog_workspace
from euroid_forensics.ui.worker import Worker


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class IntakeMessage(QLabel):
    """Do not reserve space for an empty notification."""

    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setObjectName("notice")
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))

    def clear(self):
        self.setText("")


def _page_scroll(content):
    area = _scroll(content)
    area.setFrameShape(QFrame.Shape.NoFrame)
    return area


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
    steps = (
        "Document",
        "Card photo and OCR",
        "Review extracted fields",
        "Review and submit",
        "Receipt",
    )

    def __init__(self, repository: CaseRepository, parent=None, *, selected_profile=None):
        super().__init__(parent)
        self.repository = repository
        self.case_id = uuid4().hex
        self.revision = None
        self.returned = None
        self.attachment = None
        self.extraction = None
        self.scan_sha = None
        self.prefilled = {}
        self.field_hints = {}
        self.worker = None
        self.inputs = {}
        self.address_options = {}
        self.setWindowTitle("Indonesia KTP-el intake")
        root = dialog_workspace(self, 1160, 760, scroll=False)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)
        root.addWidget(_label("Local pilot workspace · Synthetic cases only"))
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        intake = QWidget()
        layout = QVBoxLayout(intake)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        self.step_label = _label()
        self.step_label.setObjectName("eyebrow")
        layout.addWidget(self.step_label)
        self.title = _label()
        self.title.setObjectName("title")
        layout.addWidget(self.title)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        for page in (
            self._document_page(),
            self._photo_page(),
            self._form_page(),
            self._review_page(),
            self._receipt_page(),
        ):
            self.pages.addWidget(_page_scroll(page))
        self.message = IntakeMessage()
        layout.addWidget(self.message)
        self.ocr_progress = OcrProgress(self)
        layout.addWidget(self.ocr_progress)
        nav = QHBoxLayout()
        self.back = _button("Back", lambda: self._show_step(self.pages.currentIndex() - 1))
        self.next = _button("Continue", self._advance)
        self.next.setObjectName("primary")
        nav.addWidget(self.back)
        nav.addStretch()
        nav.addWidget(self.next)
        layout.addLayout(nav)
        self.tabs.addTab(intake, "New case")
        self.tabs.addTab(_page_scroll(self._queue_page()), "Admin queue")
        self.tabs.currentChanged.connect(self._tab_changed)
        self._show_step(0)
        if selected_profile is not None:
            if selected_profile != (KTP_PROFILE.scope, KTP_PROFILE.revision):
                raise ValueError("Unsupported intake profile.")
            self.country.setCurrentIndex(1)
            self.document.setCurrentIndex(1)
            self._show_step(1)

    def _document_page(self):
        page = QWidget()
        form = QFormLayout(page)
        self.country = QComboBox()
        self.country.addItems(["Select country", KTP_PROFILE.country_label])
        self.document = QComboBox()
        self.document.addItem("Select document")
        self.document.setEnabled(False)
        self.country.currentIndexChanged.connect(self._update_documents)
        form.addRow("Country", self.country)
        form.addRow("Document", self.document)
        form.addRow("Profile", _label(KTP_PROFILE.revision))
        form.addRow(_button("Open a case returned for correction…", self._find_returned))
        return page

    def _update_documents(self, index):
        self.document.clear()
        self.document.addItem("Select document")
        if index:
            self.document.addItem(KTP_PROFILE.document_label)
        self.document.setEnabled(bool(index))

    def _preview_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(_label("Original document · scroll to zoom, drag to pan"))
        viewer = ImageView(panel)
        viewer.setMinimumSize(160, 120)
        layout.addWidget(viewer, 1)
        controls = QHBoxLayout()
        controls.setSpacing(5)
        controls.addStretch()
        for text, callback, name, width in (
            ("-", lambda: viewer.zoom(1 / 1.25), "Zoom out", 30),
            ("Fit", viewer.fit_image, "Fit image", 46),
            ("+", lambda: viewer.zoom(1.25), "Zoom in", 30),
        ):
            button = _button(text, callback)
            button.setObjectName("previewControl")
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFixedSize(width, 28)
            controls.addWidget(button)
        layout.addLayout(controls)
        return panel, viewer

    def _form_page(self):
        outer = QWidget()
        layout = QVBoxLayout(outer)
        self.scan_note = _label("Run OCR first, then check every field against the original photo.")
        layout.addWidget(self.scan_note)
        self.field_splitter = QSplitter(Qt.Orientation.Horizontal)
        panel, self.field_photo = self._preview_panel()
        self.field_splitter.addWidget(panel)
        page = QWidget()
        form = QFormLayout(page)
        form.setVerticalSpacing(5)
        form.setHorizontalSpacing(8)
        form.setContentsMargins(6, 6, 6, 6)
        for field in FIELDS:
            if field.key == "gender":
                entry = QComboBox()
                entry.addItems(["", *OPTIONS])
            else:
                entry = QLineEdit()
                entry.setMaxLength(200)
                if field.key in {"birth_date", "issue_date"}:
                    entry.setPlaceholderText("DD-MM-YYYY")
                elif field.key == "address":
                    entry.setPlaceholderText("As printed, e.g. KP. SAMPLE ROAD")
                    entry.setToolTip(
                        "Include punctuation if printed on the card; do not add it if absent."
                    )
                elif not field.required:
                    entry.setPlaceholderText("Optional · leave blank if unknown")
            entry.setAccessibleName(field.label)
            self.inputs[field.key] = entry
            options = QComboBox()
            options.setAccessibleName(f"{field.label} field status")
            options.addItems(["As printed", *ADDRESS_STATES])
            options.currentIndexChanged.connect(lambda index, e=entry: e.setEnabled(index == 0))
            self.address_options[field.key] = options
            row = QHBoxLayout()
            row.setSpacing(5)
            row.addWidget(entry, 1)
            row.addWidget(options)
            hint = _label()
            hint.setMinimumWidth(95)
            hint.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.field_hints[field.key] = hint
            row.addWidget(hint)
            form.addRow(field.label + (" *" if field.required else ""), row)
        self.field_scroll = _scroll(page)
        self.field_splitter.addWidget(self.field_scroll)
        self.field_splitter.setChildrenCollapsible(False)
        self.field_splitter.setStretchFactor(0, 2)
        self.field_splitter.setStretchFactor(1, 3)
        self.field_splitter.setSizes([420, 680])
        layout.addWidget(self.field_splitter, 1)
        layout.addWidget(
            _label("* Required field · all suggestions must be checked against the photo.")
        )
        return outer

    def _photo_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(4, 4, 4, 4)
        box.setSpacing(8)
        box.addWidget(
            _label("Upload the side showing the portrait, name and NIK. Keep all edges visible.")
        )
        self.choose = _button("Choose photo", self._choose_photo)
        self.choose.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogOpenButton))
        self.remove = _button("Remove", self._clear_photo)
        self.remove.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
        self.remove.setEnabled(False)
        actions = QHBoxLayout()
        actions.addWidget(self.choose)
        actions.addWidget(self.remove)
        actions.addStretch()
        box.addLayout(actions)
        self.preview = ImageView(
            empty_text="No photo selected\n\nChoose photo to upload a JPG or PNG."
        )
        self.preview.setAccessibleName("Uploaded photo preview; scroll to zoom and drag to pan")
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.preview.setMinimumHeight(140)
        box.addWidget(self.preview, 1)
        self.photo_status = _label("JPG / PNG  |  Up to 25 MiB and 24 megapixels")
        self.photo_status.setObjectName("eyebrow")
        box.addWidget(self.photo_status)
        self.confirm_side = QCheckBox("I confirm this photo shows the portrait and NIK.")
        self.confirm_side.setObjectName("intakeConfirm")
        self.confirm_side.setEnabled(False)
        box.addWidget(self.confirm_side)
        return page

    def _review_page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        panel, self.review_photo = self._preview_panel()
        splitter.addWidget(panel)
        self.review_table = QTableWidget(0, 3)
        self.review_table.setHorizontalHeaderLabels(["Field", "Final value", "Review status"])
        self.review_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.review_table.setWordWrap(True)
        self.review_table.setAlternatingRowColors(True)
        self.review_table.verticalHeader().hide()
        header = self.review_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.review_table.setColumnWidth(2, 172)
        header.setMinimumSectionSize(85)
        self.review_table.setObjectName("intakeReviewTable")
        header.sectionResized.connect(lambda *_: self.review_table.resizeRowsToContents())
        splitter.addWidget(self.review_table)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 4)
        splitter.setSizes([350, 750])
        self.review_splitter = splitter
        box.addWidget(splitter, 1)
        self.confirm_fields = QCheckBox(
            "I reviewed the photo and confirm the final field values or marked unreadable fields."
        )
        self.confirm_fields.setObjectName("intakeConfirm")
        box.addWidget(self.confirm_fields)
        return page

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
        box.addWidget(
            _label("Latest 100 submissions · click a row or select it and press Enter to review")
        )
        self._queue_rows = ()
        self._queue_loaded = False
        self.queue_summary = _label("Queue not loaded.")
        self.queue_summary.setAccessibleName("Recent submission counts")
        self.queue_summary.setObjectName("notice")
        box.addWidget(self.queue_summary)
        filters = QHBoxLayout()
        self.queue_status = QComboBox()
        self.queue_status.setAccessibleName("Filter cases by workflow status")
        self.queue_status.addItem("All statuses", None)
        for status in (PENDING, RETURNED, PHOTO_REQUESTED, APPROVED, REJECTED):
            self.queue_status.addItem(status, status)
        filters.addWidget(self.queue_status)
        self.queue_search = QLineEdit()
        self.queue_search.setAccessibleName("Search by case ID")
        self.queue_search.setPlaceholderText("Search case ID")
        self.queue_search.setClearButtonEnabled(True)
        filters.addWidget(self.queue_search, 1)
        box.addLayout(filters)
        self.queue_note = _label()
        box.addWidget(self.queue_note)
        self.queue = QTableWidget(0, 4)
        self.queue.setHorizontalHeaderLabels(["Case ID", "Submitted (UTC)", "Document", "Status"])
        self.queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue.setAccessibleName("Recent case submissions")
        self.queue.cellClicked.connect(self._open_review)
        open_shortcut = QShortcut(self.queue)
        open_shortcut.setKeys([QKeySequence(Qt.Key.Key_Return), QKeySequence(Qt.Key.Key_Enter)])
        open_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        open_shortcut.setAutoRepeat(False)
        open_shortcut.activated.connect(self._open_selected_case)
        self.queue.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.queue.horizontalHeader().setStretchLastSection(True)
        box.addWidget(self.queue, 1)
        box.addWidget(_button("Open selected case", self._open_selected_case))
        box.addWidget(_button("Refresh queue", self._refresh))
        self.queue_status.currentIndexChanged.connect(self._filter_queue)
        self.queue_search.textChanged.connect(self._filter_queue)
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
        self.step_label.setText(
            f"INDONESIA / KTP-el WNI    |    STEP {step + 1} OF {len(self.steps)}"
        )
        self.message.clear()
        self.back.setVisible(0 < step < 4)
        self.next.setVisible(step < 4)
        self.next.setText(
            {
                1: "Run OCR and review",
                2: "Continue to confirmation",
                3: "Submit for admin review",
            }.get(step, "Continue")
        )

    def _advance(self):
        step = self.pages.currentIndex()
        if self.worker is not None:
            return
        try:
            if step == 0 and (not self.country.currentIndex() or not self.document.currentIndex()):
                raise ValueError("Select Indonesia and the KTP-el WNI document.")
            if step >= 1 and (self.attachment is None or not self.confirm_side.isChecked()):
                raise ValueError("Add and confirm the photo showing the portrait and NIK.")
            if step == 1:
                data, sha = self.attachment
                if self.extraction is not None and self.scan_sha == sha:
                    self._show_step(2)
                else:
                    self._run(partial(self._extract, data, sha), self._show_extraction, ocr=True)
                return
            if step >= 2:
                if self.extraction is None or self.scan_sha != self.attachment[1]:
                    self._show_step(1)
                    raise ValueError("Run OCR on the current photo first.")
                form = KTP_PROFILE.validate_fields(*self._values())
            if step == 3 and not self.confirm_fields.isChecked():
                raise ValueError("Confirm that you reviewed the fields before submitting.")
        except FieldError as exc:
            self._show_step(2)
            self.inputs[exc.key].setFocus()
            self.message.setText(str(exc))
            return
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        if step == 2:
            self._populate_review_table(form)
            self.confirm_fields.setChecked(False)
        if step == 3:
            data, sha = self.attachment
            values, states = self._values()
            self._run(partial(self._submit, values, states, data, sha), self._show_receipt)
        else:
            self._show_step(step + 1)

    def _populate_review_table(self, form):
        self.review_table.setRowCount(len(FIELDS))
        for row, field in enumerate(FIELDS):
            entry = form[field.key]
            value = entry["value"] or entry["state"]
            check = self.extraction.get("fields", {}).get(field.key, {})
            changed = (
                entry["value"] != self.prefilled.get(field.key) or entry["state"] in ADDRESS_STATES
            )
            if changed:
                status = "Edited / marked"
            elif check.get("status") == OCR_ONLY and entry["value"]:
                status = "OCR suggestion"
            elif check.get("status") == NO_VALUE:
                status = "No value detected"
            else:
                status = "Check manually"
            for col, text in enumerate((field.label, value, status)):
                item = QTableWidgetItem(text)
                if col == 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    item.setToolTip(text)
                if col == 2 and status in {"Check manually", "Edited / marked"}:
                    item.setForeground(
                        QColor("#f4cb75")
                        if self.palette().base().color().lightness() < 128
                        else QColor("#946200")
                    )
                self.review_table.setItem(row, col, item)
        self.review_table.resizeRowsToContents()

    def _extract(self, data, sha, cancel, progress):
        empty = {field.key: {"state": "not supplied", "value": None} for field in FIELDS}
        return sha, assess_saved_card(data, empty, use_rapid=True, progress=progress)

    @staticmethod
    def _suggestion(field, check):
        value = check.get("display_value") or check.get("value")
        if not isinstance(value, str) or not value.strip():
            return ""
        if field.key == "gender":
            normalized = check.get("normalized")
            if normalized == "laki laki":
                return "Laki-laki"
            if normalized == "perempuan":
                return "Perempuan"
            return ""
        return value

    def _show_extraction(self, result):
        sha, extraction = result
        if self.attachment is None or self.attachment[1] != sha:
            return
        self.scan_sha, self.extraction = sha, extraction
        self.prefilled = {}
        self.scan_note.setText(
            "OCR finished. Check all suggested values against the original photo. "
            "Correct or clear any wrong text. Choose Not printed or Unreadable when appropriate. "
            "Missing values are not guessed. "
            + (extraction.get("engine") or "No OCR engine result; enter readable values manually.")
        )
        for field in FIELDS:
            check = extraction.get("fields", {}).get(field.key, {})
            suggested = self._suggestion(field, check)
            self.prefilled[field.key] = suggested or None
            widget = self.inputs[field.key]
            if self.revision is None:
                self.address_options[field.key].setCurrentIndex(0)
                if isinstance(widget, QComboBox):
                    widget.setCurrentText(suggested)
                else:
                    widget.setText(suggested)
            hint = self.field_hints[field.key]
            score = check.get("ocr_confidence")
            score_text = f"{score:.2f}%" if isinstance(score, (float, int)) else "—"
            dark = self.palette().base().color().lightness() < 128
            if suggested and check.get("status") == OCR_ONLY:
                hint.setText(score_text if score_text != "—" else "Read")
                hint.setStyleSheet("color: " + ("#62d9a1" if dark else "#16794b"))
            elif check.get("status") == NO_VALUE:
                hint.setText("No value")
                hint.setStyleSheet("color: " + ("#a4b3c6" if dark else "#697586"))
            else:
                hint.setText("Review" + (f" · {score_text}" if score_text != "—" else ""))
                hint.setStyleSheet("color: " + ("#f4cb75" if dark else "#946200"))
            hint.setToolTip(
                (check.get("reason") or "Check against original photo")
                + "\nOCR recognition score, not authenticity."
            )
        self.field_scroll.verticalScrollBar().setValue(0)
        self.ocr_progress.update_stage(100, "OCR review form ready.")
        self._show_step(2)

    def _choose_photo(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "Choose NIK-side photo", "", "Images (*.jpg *.jpeg *.png)"
        )
        if filename:
            # Keep the current photo and review until the replacement decodes.
            self._run(partial(_load_attachment, Path(filename)), self._show_photo)

    def _clear_photo(self):
        self.attachment = None
        self.extraction = None
        self.scan_sha = None
        self.prefilled = {}
        self.confirm_fields.setChecked(False)
        self.field_photo.show_empty()
        self.review_photo.show_empty()
        self.preview.show_empty()
        self.choose.setText("Choose photo")
        self.photo_status.setText("JPG / PNG  |  Up to 25 MiB and 24 megapixels")
        self.confirm_side.setChecked(False)
        self.confirm_side.setEnabled(False)
        self.remove.setEnabled(False)

    def _show_photo(self, result):
        data, asset = result
        self.attachment = data, asset.sha256
        self.field_photo.set_asset(asset)
        self.review_photo.set_asset(asset)
        self.extraction = None
        self.scan_sha = None
        self.prefilled = {}
        self.confirm_fields.setChecked(False)
        self.preview.set_asset(asset)
        self.choose.setText("Replace photo")
        self.photo_status.setText(f"Photo loaded  |  {asset.width} x {asset.height} pixels")
        self.confirm_side.setChecked(False)
        self.confirm_side.setEnabled(True)
        self.remove.setEnabled(True)

    def _run(self, job, done, *, ocr=False):
        self.message.setText("Working…")
        self.pages.setEnabled(False)
        self.back.setEnabled(False)
        self.next.setEnabled(False)
        self.worker = Worker(job, self, reports_progress=ocr)
        if ocr:
            self.ocr_progress.begin()
            self.worker.progress.connect(
                self.ocr_progress.update_stage, Qt.ConnectionType.QueuedConnection
            )
        self.worker.succeeded.connect(done, Qt.ConnectionType.QueuedConnection)
        self.worker.failed.connect(self.message.setText, Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.worker.start()

    def _finished(self):
        self.worker.wait()
        self.worker.deleteLater()
        self.worker = None
        self.ocr_progress.finish()
        self.pages.setEnabled(True)
        self.back.setEnabled(True)
        self.next.setEnabled(True)
        if self.message.text() == "Working…":
            self.message.clear()

    def _submit(self, values, states, data, sha, cancel):
        if self.extraction is None or sha != self.scan_sha:
            raise ValueError("Run OCR on the current photo before submitting.")
        form = KTP_PROFILE.validate_fields(values, states)
        # Compare against the immutable pre-review extraction, never use form data to OCR.
        checks = self.extraction.get("fields", {})
        readings, evidence = {}, {}
        for key, check in checks.items():
            if check.get("value") is not None and isinstance(check.get("confidence"), (int, float)):
                readings[key] = [(check["value"], check["confidence"])]
            if check.get("evidence"):
                evidence[key] = check["evidence"]
        assessment = compare_fields(
            form, readings, engine=self.extraction.get("engine"), evidence=evidence
        )
        for field in FIELDS:
            key = field.key
            original = checks.get(key, {})
            compared = assessment["fields"][key]
            if original.get("value") is None and original.get("candidates"):
                compared.update(deepcopy(original))
                compared["status"] = UNCERTAIN
            compared["initial_ocr_status"] = original.get("status")
            compared["initial_suggestion"] = self.prefilled.get(key)
            compared["user_changed"] = (
                form[key]["value"] != self.prefilled.get(key)
                or form[key]["state"] in ADDRESS_STATES
            )
        assessment["workflow"] = "ocr_first_user_confirmed"
        assessment["source_image_sha256"] = sha
        assessment["initial_ocr_note"] = self.extraction.get("note")
        assessment["note"] = (
            "User reviewed OCR suggestions. Final values and original OCR evidence are retained for independent admin review."
        )
        try:
            self.repository.submit(
                self.case_id,
                values,
                states,
                data,
                sha,
                ocr=assessment,
                expected_revision=self.revision,
                confirmed_review=True,
            )
            return self.repository.receipt(self.case_id)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not submit the case. Your draft is ready to retry.") from exc

    def _show_receipt(self, receipt: SubmissionReceipt):
        self._show_step(4)
        self.review_photo.show_empty()
        self.review_table.setRowCount(0)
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
            if (not checks and receipt.ocr.get("note")) or any(
                row.get("status") in (UNCERTAIN, MISMATCH) for row in checks.values()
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
            "Run OCR again on this photo, or replace it. Previously submitted values will remain editable."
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
        if DOCUMENT_PROFILES.require(case.profile, case.profile_revision) is not KTP_PROFILE:
            raise ValueError("This case does not belong to the KTP intake workspace.")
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
        self._show_step(0)

    def _tab_changed(self, index):
        if index == 1:
            self._refresh()

    def _refresh(self):
        try:
            rows = self.repository.list_cases()
        except (sqlite3.Error, OSError, ValueError):
            self._queue_loaded = False
            self._queue_rows = ()
            self.queue.setRowCount(0)
            self.queue_summary.setText("Queue counts unavailable.")
            self.queue_note.setText("Could not load the queue. Try refreshing.")
            return
        self._queue_rows = tuple(rows)
        self._queue_loaded = True
        counts = queue_counts(rows)
        self.queue_summary.setText(
            f"Recent submissions: {len(rows)} (latest 100 only)\n"
            f"Pending: {counts.get(PENDING, 0)} | Correction: {counts.get(RETURNED, 0)} | "
            f"New photo: {counts.get(PHOTO_REQUESTED, 0)} | "
            f"Approved: {counts.get(APPROVED, 0)} | Rejected: {counts.get(REJECTED, 0)}"
        )
        self._filter_queue()

    def _filter_queue(self, *_):
        if not self._queue_loaded:
            return
        rows = filter_queue(
            self._queue_rows,
            status=self.queue_status.currentData(),
            case_query=self.queue_search.text(),
        )
        self.queue.clearSelection()
        self.queue.setCurrentCell(-1, -1)
        self.queue.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, value in enumerate(row):
                self.queue.setItem(index, column, QTableWidgetItem(value))
        self.queue_note.setText(
            f"Showing {len(rows)} of {len(self._queue_rows)} recent cases."
            if self._queue_rows
            else "No submitted cases."
        )

    def _open_selected_case(self):
        self._open_review(self.queue.currentRow())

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
