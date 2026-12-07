"""Local single-admin review of submitted KTP-el cases."""

import sqlite3
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from euroid_forensics.domain.ktp_intake import FIELDS
from euroid_forensics.image_processing.loading import decode_image
from euroid_forensics.ocr.ktp import MATCH, MISMATCH, UNCERTAIN, assess_saved_card
from euroid_forensics.storage.case_repository import (
    APPROVED,
    MAX_DECISION_REASON,
    PENDING,
    PHOTO_REQUESTED,
    REJECTED,
    CaseRepository,
    CaseReview,
)
from euroid_forensics.ui.image_view import ImageView
from euroid_forensics.ui.worker import Worker


class CaseReviewDialog(QDialog):
    def __init__(self, repository: CaseRepository, case_id: str, parent=None):
        super().__init__(parent)
        self.repository = repository
        self.case_id = case_id
        self.case = None
        self.worker = None
        self.setWindowTitle("Review KTP-el case")
        self.resize(1040, 700)
        box = QVBoxLayout(self)
        self.case_header = QLabel("Loading case…")
        self.case_header.setTextFormat(Qt.TextFormat.PlainText)
        self.case_header.setWordWrap(True)
        self.case_header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.case_header)

        side_by_side = QSplitter()
        self.card = ImageView()
        self.card.setAccessibleName("Submitted card photo. Drag to pan and scroll to zoom.")
        side_by_side.addWidget(self.card)
        self.form = QTableWidget(0, 4)
        self.form.setAccessibleName("Comparison of submitted card fields with OCR")
        self.form.setHorizontalHeaderLabels(
            ["Field", "Submitted value", "Read from photo", "Comparison"]
        )
        self.form.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.form.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.form.horizontalHeader().setStretchLastSection(True)
        self.form.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.form.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        side_by_side.addWidget(self.form)
        side_by_side.setStretchFactor(0, 1)
        side_by_side.setStretchFactor(1, 1)
        box.addWidget(side_by_side, 1)

        self.ocr_details = QLabel()
        self.ocr_details.setTextFormat(Qt.TextFormat.PlainText)
        self.ocr_details.setWordWrap(True)
        box.addWidget(self.ocr_details)
        self.ocr_button = QPushButton("بررسی با OCR · Run OCR")
        self.ocr_button.setAutoDefault(False)
        self.ocr_button.clicked.connect(self._check_saved_photo)
        box.addWidget(self.ocr_button)

        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        box.addWidget(self.details)
        self.actions = QComboBox()
        self.actions.setAccessibleName("Case decision")
        self.actions.addItem("Choose a decision", None)
        box.addWidget(self.actions)
        self.reason = QLineEdit()
        self.reason.setAccessibleName("Decision reason")
        self.reason.setPlaceholderText("Reason (required for rejection or a new photo request)")
        self.reason.setMaxLength(MAX_DECISION_REASON)
        box.addWidget(self.reason)
        self.save = QPushButton("Save decision")
        self.save.setObjectName("primary")
        self.save.setAutoDefault(False)
        self.save.clicked.connect(self._save)
        box.addWidget(self.save)
        self.actions.currentIndexChanged.connect(self._update_controls)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        box.addWidget(self.message)
        close = QPushButton("Return to queue")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        box.addWidget(close)
        self._run(self._load, self._show_case)

    def _load(self, cancel):
        try:
            case = self.repository.load_review(self.case_id)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not open the case. Return to the queue and retry.") from exc
        asset = None
        if case.image:
            try:
                loaded = decode_image(case.image, "ktp-el.jpg")
                if loaded.sha256 == case.image_sha256:
                    asset = loaded
            except ValueError:
                pass
        return case, asset

    def _show_case(self, result):
        case, asset = result
        self.case = case if asset is not None else None
        self.case_header.setText(f"{case.profile} · {case.status}\nCase ID: {case.case_id}")
        self.form.setRowCount(len(FIELDS))
        for row, field in enumerate(FIELDS):
            entry = case.fields.get(field.key)
            value = (entry.get("value") or entry.get("state")) if isinstance(entry, dict) else None
            self.form.setItem(row, 0, QTableWidgetItem(field.label))
            self.form.setItem(row, 1, QTableWidgetItem(value if isinstance(value, str) else "—"))
        self._show_comparison(
            case.admin_ocr if case.admin_ocr is not None else case.ocr,
            admin_run=case.admin_ocr is not None,
        )
        if asset is None:
            self.card.scene().clear()
            self.card.scene().addText("Saved photo unavailable")
            self.details.setText("The stored photo could not be verified or displayed.")
        else:
            self.card.set_asset(asset)
        if case.status == PENDING:
            if asset is not None:
                self.actions.addItem("Approve", APPROVED)
            self.actions.addItem("Reject", REJECTED)
            self.actions.addItem("Request a new photo", PHOTO_REQUESTED)
        elif case.decided_at:
            decision = f"Decision saved (UTC): {case.decided_at}\nReason: {case.reason or '—'}"
            self.details.setText("\n".join(filter(None, (self.details.text(), decision))))

    def _show_comparison(self, comparison, *, admin_run):
        checks = comparison.get("fields", {})
        for row, field in enumerate(FIELDS):
            check = checks.get(field.key, {})
            self.form.setItem(row, 2, QTableWidgetItem(str(check.get("value") or "—")))
            status = check.get("status", "Not checked")
            result_item = QTableWidgetItem(status)
            if status in {MISMATCH, UNCERTAIN}:
                font = result_item.font()
                font.setBold(True)
                result_item.setFont(font)
            self.form.setItem(row, 3, result_item)
        self.form.resizeRowsToContents()
        note = comparison.get("note")
        if not note and checks:
            matched = sum(check.get("status") == MATCH for check in checks.values())
            different = sum(check.get("status") == MISMATCH for check in checks.values())
            uncertain = sum(check.get("status") == UNCERTAIN for check in checks.values())
            note = f"{matched} matched · {different} different · {uncertain} for manual review"
        self.ocr_details.setText(
            ("Admin OCR · " if admin_run else "")
            + (note or "No saved OCR result. Run OCR on the saved photo to compare fields.")
        )

    def _check_saved_photo(self):
        if self.case is not None and self.worker is None:
            self._run(partial(self._run_ocr, self.case), self._ocr_saved)

    def _run_ocr(self, case: CaseReview, cancel):
        result = assess_saved_card(case.image, case.fields)
        try:
            self.repository.save_admin_ocr(case, result)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not save the OCR comparison. You can retry.") from exc
        return result

    def _ocr_saved(self, result):
        self._show_comparison(result, admin_run=True)
        self.message.setText("OCR comparison saved.")

    def _save(self):
        status = self.actions.currentData()
        if status is None or self.worker is not None:
            return
        reason = self.reason.text().strip()
        if status != APPROVED and not reason:
            self.message.setText("Enter a reason for this decision.")
            self.reason.setFocus()
            return
        self._run(partial(self._record, status, reason), self._saved)

    def _record(self, status, reason, cancel):
        try:
            self.repository.record_decision(self.case_id, status, reason)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not save the decision. You can retry.") from exc
        return status, reason

    def _saved(self, result):
        status, reason = result
        self.case_header.setText(f"Case ID: {self.case_id} · {status}")
        self.details.setText(f"Decision recorded · {status}\nReason: {reason or '—'}")
        self.actions.clear()
        self.reason.clear()
        self.message.clear()

    def _run(self, job, done):
        self.message.setText("Working…")
        self.worker = Worker(job, self)
        self._update_controls()
        self.worker.succeeded.connect(done, Qt.ConnectionType.QueuedConnection)
        self.worker.failed.connect(self.message.setText, Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.worker.start()

    def _finished(self):
        self.worker.wait()
        self.worker.deleteLater()
        self.worker = None
        if self.message.text() == "Working…":
            self.message.clear()
        self._update_controls()

    def _update_controls(self):
        self.ocr_button.setEnabled(self.worker is None and self.case is not None)
        active = self.worker is None and self.actions.count() > 1
        self.actions.setEnabled(active)
        self.reason.setEnabled(active)
        self.save.setEnabled(active and self.actions.currentData() is not None)

    def done(self, result):
        if self.worker is None:
            super().done(result)
