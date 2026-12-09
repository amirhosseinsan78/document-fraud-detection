"""Local single-admin review of submitted KTP-el cases."""

import math
import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QFontMetrics, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QWidget,
)

from euroid_forensics.document_validation.ktp_consistency import (
    CONSISTENT,
    INCONSISTENT,
    REVIEW,
)
from euroid_forensics.document_validation.profiles import DOCUMENT_PROFILES, KTP_PROFILE
from euroid_forensics.document_validation.validation_context import (
    select_ocr_report,
    select_validation_inputs,
)
from euroid_forensics.document_validation.visual import describe_geometry, inspect_geometry
from euroid_forensics.domain.evidence import aggregate_evidence
from euroid_forensics.domain.investigation import build_investigation_report
from euroid_forensics.domain.ktp_intake import FIELDS
from euroid_forensics.fraud_detection.classical import (
    diagnostic_details,
    diagnostic_grid,
    inspect_classical,
    validated_rows,
)
from euroid_forensics.fraud_detection.model_runner import run_models
from euroid_forensics.fraud_detection.provenance import (
    FILE_CHECK_VERSION,
    PHOTO_QUALITY_RETAKE,
    inspect_file,
    summarize_file_checks,
)
from euroid_forensics.fraud_detection.risk_engine import (
    assess_local_risk,
    assess_risk,
    stored_assessment,
)
from euroid_forensics.fraud_detection.score_summary import summarize_scores
from euroid_forensics.image_processing.loading import decode_image, verify_image_container
from euroid_forensics.ocr.ktp import (
    FORMAT_MATCH,
    MATCH,
    MISMATCH,
    NO_VALUE,
    OCR_ONLY,
    UNCERTAIN,
    assess_saved_card,
)
from euroid_forensics.storage.case_repository import (
    APPROVED,
    MAX_DECISION_REASON,
    PENDING,
    PHOTO_REQUESTED,
    REJECTED,
    CaseRepository,
    CaseReview,
)
from euroid_forensics.ui.classical_map import ClassicalDetailsDialog, ClassicalMapDialog
from euroid_forensics.ui.forensics_view import ForensicsView
from euroid_forensics.ui.image_view import ImageView
from euroid_forensics.ui.investigation_report import InvestigationReportDialog
from euroid_forensics.ui.ocr_progress import OcrProgress
from euroid_forensics.ui.resizable import (
    AdaptiveToolbar,
    CompactPageLayout,
    dialog_workspace,
    scrollable_workspace,
)
from euroid_forensics.ui.review_marks import (
    LABELS,
    ReviewMark,
    mark_item,
    mark_measurement_item,
    status_icon,
)
from euroid_forensics.ui.status_help import apply_label_help, apply_row_help
from euroid_forensics.ui.worker import Worker

OCR_MARKS = {
    MATCH: ReviewMark.PASS,
    FORMAT_MATCH: ReviewMark.PASS,
    MISMATCH: ReviewMark.REVIEW,
    OCR_ONLY: ReviewMark.COMPLETE,
    UNCERTAIN: ReviewMark.REVIEW,
}
CONSISTENCY_MARKS = {
    CONSISTENT: ReviewMark.PASS,
    INCONSISTENT: ReviewMark.REVIEW,
    REVIEW: ReviewMark.REVIEW,
    "Provisional mismatch": ReviewMark.REVIEW,
}
MODEL_RISK_MARKS = {
    "Low": ReviewMark.COMPLETE,
    "Medium": ReviewMark.REVIEW,
    "High": ReviewMark.REVIEW,
    "Critical": ReviewMark.REVIEW,
}


class EvidenceTable(QTableWidget):
    """Compact wrapped rows measured against the actual available column widths."""

    def __init__(self, weights=(0.13, 0.16, 0.18, 0.25, 0.28)):
        super().__init__(0, len(weights))
        self.weights = weights
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.timeout.connect(self.reflow)
        self.viewport().installEventFilter(self)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setMinimumSectionSize(0)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().setMinimumSectionSize(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.schedule_reflow()

    def eventFilter(self, watched, event):
        if watched is self.viewport() and event.type() == QEvent.Type.Resize:
            self.schedule_reflow()
        return super().eventFilter(watched, event)

    def schedule_reflow(self, *_):
        self._reflow_timer.start(0)

    def reflow(self):
        width = max(740, self.viewport().width())
        weights = self.weights
        widths = [round(width * weight) for weight in weights[:-1]]
        widths.append(width - sum(widths))
        for column, size in enumerate(widths):
            self.setColumnWidth(column, size)
        for row in range(self.rowCount()):
            height = 32
            for column, size in enumerate(widths):
                item = self.item(row, column)
                if item is None:
                    continue
                metrics = QFontMetrics(item.font().resolve(self.font()))
                available = max(24, size - 16 - (24 if not item.icon().isNull() else 0))
                text_height = metrics.boundingRect(
                    QRect(0, 0, available, 10000),
                    int(Qt.TextFlag.TextWordWrap),
                    item.text(),
                ).height()
                height = max(height, text_height + 12)
            self.setRowHeight(row, height)


class CaseReviewDialog(QDialog):
    def __init__(self, repository: CaseRepository, case_id: str, parent=None):
        super().__init__(parent)
        self.repository = repository
        self.case_id = case_id
        self.case = None
        self.file_case = None
        self.worker = None
        self._batch_active = False
        self._batch_stop = False
        self._batch_index = 0
        self._batch_current = None
        self._batch_errors = []
        self._batch_skipped = []
        self.comparison = {}
        self.admin_result = None
        self._evidence_ready = False
        self._report_rows = ()
        self._report_model_level = "Not assessed"
        self.document_profile = None
        self._evidence_file = None
        self._visual_report = None
        self._classical_report = None
        self._evidence_models = []
        self._evidence_consistency = []
        self._evidence_ocr_source = "Submission OCR"
        self._ocr_binding = "No OCR report"
        self._ocr_only_address_count = 0
        self._submission_comparison = {}
        self._tab_marks = {}
        self.setWindowTitle("Review KTP-el case")
        box = dialog_workspace(self, 1100, 760, scroll=False)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(6)
        self.case_header = QLabel("Loading case…")
        self.case_header.setTextFormat(Qt.TextFormat.PlainText)
        self.case_header.setWordWrap(True)
        self.case_header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.case_header)
        legend = QLabel(
            "✓ Local check passed  ·  ! Completed / limited  ·  × Risk or discrepancy  ·  ! Needs review  ·  "
            "- Informational or not checked"
        )
        legend.setWordWrap(True)
        box.addWidget(legend)

        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(16, 16))
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.tabs.setMinimumSize(0, 0)
        preview = QWidget()
        preview_layout = CompactPageLayout(preview)
        self.card = ImageView()
        self.card.setAccessibleName("Submitted card photo. Drag to pan and scroll to zoom.")
        preview_layout.setContentsMargins(6, 6, 6, 6)
        zoom_group = QWidget()
        tools = QHBoxLayout(zoom_group)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(4)
        self.select_region = QCheckBox("OCR area")
        self.select_region.setToolTip(
            "Select a card region for OCR; forensics still uses the original photo."
        )
        self.select_region.toggled.connect(self.card.set_selection_mode)
        fit = QPushButton("Fit")
        fit.clicked.connect(self.card.fit_image)
        tools.addWidget(fit)
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: self.card.set_region(None))
        tools.addWidget(clear)
        minus = QPushButton("−")
        minus.clicked.connect(lambda: self.card.zoom(0.8))
        plus = QPushButton("+")
        plus.clicked.connect(lambda: self.card.zoom(1.25))
        tools.addWidget(minus)
        tools.addWidget(plus)
        actions_group = QWidget()
        preview_actions = QHBoxLayout(actions_group)
        preview_actions.setContentsMargins(0, 0, 0, 0)
        preview_actions.setSpacing(4)
        preview_actions.addWidget(self.select_region)
        self.preview_ocr = QPushButton("Run OCR")
        self.preview_ocr.setToolTip("Run OCR on the photo or selected area")
        self.preview_ocr.clicked.connect(self._check_saved_photo)
        preview_actions.addWidget(self.preview_ocr)
        preview_layout.addWidget(AdaptiveToolbar(zoom_group, actions_group))
        preview_status_row = QHBoxLayout()
        self.preview_help = QLabel()
        self.preview_help.setFixedSize(18, 18)
        self.preview_status = QLabel("Not checked")
        preview_status_row.addWidget(self.preview_help)
        preview_status_row.addWidget(self.preview_status, 1)
        preview_layout.addLayout(preview_status_row)
        apply_label_help(
            self.preview_help,
            self.preview_status,
            "Document Preview",
            "Source image",
            "Not checked",
        )
        preview_layout.addWidget(self.card, 1)
        self.preview_page = preview
        self.preview_tab = scrollable_workspace(preview)
        self.tabs.addTab(self.preview_tab, "Document Preview")

        self.form = QTableWidget(0, 6)
        self.form.setAccessibleName("Comparison of submitted card fields with OCR")
        self.form.setHorizontalHeaderLabels(
            [
                "Field",
                "Submitted value",
                "Read from photo",
                "Comparison",
                "OCR Confidence",
                "Field score",
            ]
        )
        self.form.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.form.setWordWrap(True)
        self.form.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.form.cellDoubleClicked.connect(self._open_field_details)
        self.form.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.form.setAlternatingRowColors(True)
        self.form.verticalHeader().hide()
        header = self.form.horizontalHeader()
        header.setMinimumSectionSize(75)
        for column in (0, 1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        for column in (4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.sectionResized.connect(self._resize_table_rows)
        self.ocr_page = QWidget()
        self.ocr_layout = CompactPageLayout(self.ocr_page)
        self.ocr_layout.setContentsMargins(6, 6, 6, 6)
        self.ocr_layout.setSpacing(5)
        self.ocr_tab = scrollable_workspace(self.ocr_page)
        self.tabs.addTab(self.ocr_tab, "OCR Comparison")

        consistency_page = QWidget()
        consistency_layout = CompactPageLayout(consistency_page)
        consistency_layout.setContentsMargins(6, 6, 6, 6)
        self.consistency_note = QLabel()
        self.consistency_note.setTextFormat(Qt.TextFormat.PlainText)
        self.consistency_note.setWordWrap(True)
        consistency_layout.addWidget(self.consistency_note)
        self.consistency_table = QTableWidget(0, 3)
        self.consistency_table.setHorizontalHeaderLabels(["Check", "Result", "Evidence / scope"])
        self.consistency_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.consistency_table.setWordWrap(True)
        self.consistency_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.consistency_table.setAlternatingRowColors(True)
        self.consistency_table.verticalHeader().hide()
        header = self.consistency_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.sectionResized.connect(lambda *_: self.consistency_table.resizeRowsToContents())
        consistency_layout.addWidget(self.consistency_table, 1)
        self.consistency_tab = scrollable_workspace(consistency_page)
        self.tabs.addTab(self.consistency_tab, "Document Consistency")

        file_page = QWidget()
        file_layout = CompactPageLayout(file_page)
        file_layout.setContentsMargins(6, 6, 6, 6)
        self.file_summary = QLabel("File checks not run · C2PA: Not run")
        self.file_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.file_summary.setWordWrap(True)
        summary_font = self.file_summary.font()
        summary_font.setBold(True)
        self.file_summary.setFont(summary_font)
        file_layout.addWidget(self.file_summary)
        self.file_note = QLabel()
        self.file_note.setTextFormat(Qt.TextFormat.PlainText)
        self.file_note.setWordWrap(True)
        self.file_note.hide()
        file_layout.addWidget(self.file_note)
        self.forensics_button = QPushButton("Run local file checks")
        self.forensics_button.setAutoDefault(False)
        self.forensics_button.clicked.connect(self._check_file)
        file_layout.addWidget(self.forensics_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.forensics_table = QTableWidget(0, 4)
        self.forensics_table.setHorizontalHeaderLabels(
            ["Check", "Status", "Evidence / limitation", "Review priority"]
        )
        self.forensics_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.forensics_table.setWordWrap(True)
        header = self.forensics_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.sectionResized.connect(lambda *_: self.forensics_table.resizeRowsToContents())
        self.forensics_table.verticalHeader().hide()
        self.forensics_table.setAlternatingRowColors(True)
        self.forensics_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        file_layout.addWidget(self.forensics_table, 1)
        self.file_tab = scrollable_workspace(file_page)
        self.tabs.addTab(self.file_tab, "File checks")
        classical_page = QWidget()
        classical_layout = CompactPageLayout(classical_page)
        classical_layout.setContentsMargins(6, 6, 6, 6)
        self.classical_note = QLabel(
            "Exploratory classical measurements. No validated fraud score."
        )
        self.classical_note.setWordWrap(True)
        classical_layout.addWidget(self.classical_note)
        measurement_legend = QLabel(
            "Amber warning: descriptive or unavailable measurement | "
            "Dash: not applicable. No validated authenticity result."
        )
        measurement_legend.setWordWrap(True)
        classical_layout.addWidget(measurement_legend)
        classical_actions = QHBoxLayout()
        self.classical_button = QPushButton("Run image analyses")
        self.classical_button.setObjectName("primary")
        self.classical_button.setAutoDefault(False)
        self.classical_button.clicked.connect(self._check_classical)
        classical_actions.addWidget(self.classical_button)
        self.classical_map_button = QPushButton("View diagnostic map")
        self.classical_map_button.setAutoDefault(False)
        self.classical_map_button.setEnabled(False)
        self.classical_map_button.clicked.connect(self._open_classical_map)
        classical_actions.addWidget(self.classical_map_button)
        classical_actions.addStretch()
        classical_layout.addLayout(classical_actions)
        self.classical_table = EvidenceTable((0.19, 0.15, 0.33, 0.33))
        self.classical_table.setObjectName("evidenceTable")
        self.classical_table.setHorizontalHeaderLabels(
            ["Analysis", "Measurement status", "Observation", "Limitation"]
        )
        self.classical_table.setWordWrap(True)
        self.classical_table.setAlternatingRowColors(True)
        self.classical_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.classical_table.verticalHeader().hide()
        self.classical_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.classical_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.classical_table.currentCellChanged.connect(self._update_classical_map)
        self.classical_table.cellDoubleClicked.connect(self._open_classical_map)
        classical_layout.addWidget(self.classical_table, 1)
        self.classical_tab = scrollable_workspace(classical_page)
        self.tabs.addTab(self.classical_tab, "Image Forensics")

        model_page = QWidget()
        model_layout = CompactPageLayout(model_page)
        model_layout.setContentsMargins(6, 6, 6, 6)
        self.model_note = QLabel("AI models have not run.")
        self.model_note.setWordWrap(True)
        model_layout.addWidget(self.model_note)
        model_actions = QHBoxLayout()
        self.model_button = QPushButton("Run AI models")
        self.model_button.setToolTip("Run DiffNet and TruFor experimental analysis")
        self.model_button.setAutoDefault(False)
        self.model_button.clicked.connect(self._check_models)
        model_actions.addWidget(self.model_button)
        self.calibration_button = QPushButton("Check saved scores")
        self.calibration_button.setAutoDefault(False)
        self.calibration_button.setToolTip(
            "Preview the active KTP-el calibration on both saved scores. "
            "Requires two scores from this photo."
        )
        self.calibration_button.clicked.connect(self._check_calibration)
        model_actions.addWidget(self.calibration_button)
        model_actions.addStretch()
        self.model_controls = QWidget()
        control_row = QHBoxLayout(self.model_controls)
        control_row.setContentsMargins(0, 0, 0, 0)
        self.pause_button = QPushButton("Pause")
        self.pause_button.setToolTip(
            "Suspend the current AI engine; Resume continues from the same process."
        )
        self.cancel_button = QPushButton("Cancel analysis")
        self.cancel_button.setToolTip("Stop the current AI engine and skip remaining engines.")
        self.pause_button.setAutoDefault(False)
        self.cancel_button.setAutoDefault(False)
        self.pause_button.clicked.connect(self._toggle_model_pause)
        self.cancel_button.clicked.connect(self._cancel_models)
        control_row.addWidget(self.pause_button)
        control_row.addWidget(self.cancel_button)
        model_actions.addWidget(self.model_controls)
        self.model_controls.hide()
        model_layout.addLayout(model_actions)
        self.model_progress = OcrProgress(model_page)
        self.model_progress.bar.setAccessibleName("AI analysis progress")
        self.model_progress.busy.setAccessibleName("AI analysis is running")
        model_layout.addWidget(self.model_progress)
        self.model_table = QTableWidget(0, 4)
        self.model_table.setHorizontalHeaderLabels(["Model", "Execution", "Raw score", "Details"])
        self.model_table.horizontalHeaderItem(2).setToolTip(
            "Model response on a 0–100 display scale"
        )
        self.model_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.model_table.setWordWrap(True)
        self.model_table.setAlternatingRowColors(True)
        self.model_table.verticalHeader().hide()
        self.model_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        model_header = self.model_table.horizontalHeader()
        model_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        model_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        model_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        model_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        model_header.sectionResized.connect(self._resize_model_table)
        self.model_table.hide()
        self.model_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.forensics_view = ForensicsView(results_table=self.model_table)
        self.model_table.cellClicked.connect(self._inspect_model_row)
        model_layout.addWidget(self.forensics_view, 1)
        self.model_tab = scrollable_workspace(model_page)
        self.tabs.addTab(self.model_tab, "AI model results")
        overview = QWidget()
        overview_layout = CompactPageLayout(overview)
        overview_layout.setContentsMargins(6, 6, 6, 6)
        self.evidence_note = QLabel("Loading evidence overview.")
        self.evidence_note.setWordWrap(True)
        self.evidence_note.setTextFormat(Qt.TextFormat.PlainText)
        overview_layout.addWidget(self.evidence_note)
        self.review_summary = QLabel("Review summary unavailable.")
        self.review_summary.setWordWrap(True)
        self.review_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.review_summary.setAccessibleName("Local review status counts")
        overview_layout.addWidget(self.review_summary)
        self.review_next = QPushButton("Inspect first flagged section")
        self.review_next.setAutoDefault(False)
        self.review_next.setEnabled(False)
        self.review_next.clicked.connect(self._inspect_flagged_section)
        self.report_button = QPushButton("Investigation report")
        self.report_button.setAutoDefault(False)
        self.report_button.setEnabled(False)
        self.report_button.clicked.connect(self._open_investigation)
        self.run_all_button = QPushButton("Run all checks")
        self.run_all_button.setObjectName("primary")
        self.run_all_button.setAutoDefault(False)
        self.run_all_button.setToolTip(
            "Run full-photo OCR, consistency, file checks, classical analysis, AI models and geometry in order."
        )
        self.run_all_button.clicked.connect(self._run_all_checks)
        self.stop_all_button = QPushButton("Stop after current")
        self.stop_all_button.setAutoDefault(False)
        self.stop_all_button.clicked.connect(self._stop_all_checks)
        self.stop_all_button.hide()
        batch_group = QWidget()
        batch_actions = QHBoxLayout(batch_group)
        batch_actions.setContentsMargins(0, 0, 0, 0)
        batch_actions.addWidget(self.run_all_button)
        batch_actions.addWidget(self.stop_all_button)
        batch_actions.addStretch()
        report_group = QWidget()
        report_actions = QHBoxLayout(report_group)
        report_actions.setContentsMargins(0, 0, 0, 0)
        report_actions.addWidget(self.review_next)
        report_actions.addWidget(self.report_button)
        overview_layout.addWidget(AdaptiveToolbar(batch_group, report_group))
        self.batch_status = QLabel()
        self.batch_status.setTextFormat(Qt.TextFormat.PlainText)
        self.batch_status.setWordWrap(True)
        self.batch_status.hide()
        overview_layout.addWidget(self.batch_status)
        self.batch_progress = QProgressBar()
        self.batch_progress.setRange(0, 5)
        self.batch_progress.setFormat("%v / %m stages")
        self.batch_progress.hide()
        overview_layout.addWidget(self.batch_progress)
        self.evidence_table = EvidenceTable()
        self.evidence_table.setAccessibleName("Case evidence overview")
        self.evidence_table.setHorizontalHeaderLabels(
            ["Layer", "Source", "Status", "Observation", "Limitation / next step"]
        )
        self.evidence_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.evidence_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.evidence_table.setWordWrap(True)
        self.evidence_table.setAlternatingRowColors(True)
        self.evidence_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.evidence_table.verticalHeader().hide()
        self.evidence_table.setObjectName("evidenceTable")
        self.evidence_table.setIconSize(QSize(16, 16))
        self.evidence_table.cellDoubleClicked.connect(self._open_evidence_source)
        overview_layout.addWidget(self.evidence_table, 1)
        self.evidence_tab = scrollable_workspace(overview)
        visual_page = QWidget()
        visual_layout = CompactPageLayout(visual_page)
        visual_layout.setContentsMargins(6, 6, 6, 6)
        self.visual_note = QLabel("Visual geometry not assessed.")
        self.visual_note.setWordWrap(True)
        self.visual_note.setTextFormat(Qt.TextFormat.PlainText)
        visual_status_row = QHBoxLayout()
        self.visual_help = QLabel()
        self.visual_help.setFixedSize(18, 18)
        visual_status_row.addWidget(self.visual_help)
        visual_status_row.addWidget(self.visual_note, 1)
        visual_layout.addLayout(visual_status_row)
        apply_label_help(
            self.visual_help,
            self.visual_note,
            "Visual validation",
            "Visual geometry",
            "Not available",
        )
        self.visual_activity = QLabel("Load a verified photo to begin.")
        self.visual_activity.setTextFormat(Qt.TextFormat.PlainText)
        self.visual_activity.setWordWrap(True)
        visual_layout.addWidget(self.visual_activity)
        self.visual_busy = QProgressBar()
        self.visual_busy.setRange(0, 0)
        self.visual_busy.setTextVisible(False)
        self.visual_busy.setFixedHeight(6)
        self.visual_busy.setAccessibleName("Visual geometry processing")
        self.visual_busy.hide()
        visual_layout.addWidget(self.visual_busy)

        run_group = QWidget()
        run_tools = QHBoxLayout(run_group)
        run_tools.setContentsMargins(0, 0, 0, 0)
        self.visual_button = QPushButton("Run visual geometry checks")
        self.visual_button.setAutoDefault(False)
        self.visual_button.clicked.connect(self._check_visual)
        run_tools.addWidget(self.visual_button)
        self.visual_preview = QPushButton("Open in Document Preview")
        self.visual_preview.setAutoDefault(False)
        self.visual_preview.setEnabled(False)
        self.visual_preview.clicked.connect(self._inspect_outline)
        run_tools.addWidget(self.visual_preview)

        view_group = QWidget()
        view_tools = QHBoxLayout(view_group)
        view_tools.setContentsMargins(0, 0, 0, 0)
        self.visual_overlay = QCheckBox("Show outline")
        self.visual_overlay.setChecked(True)
        self.visual_overlay.setEnabled(False)
        self.visual_overlay.toggled.connect(self._toggle_visual_outline)
        view_tools.addWidget(self.visual_overlay)
        self.visual_image = ImageView()
        self.visual_image.setAccessibleName("Visual geometry image; wheel to zoom, drag to pan")
        self.visual_image.setMinimumHeight(150)
        self.visual_fit = QPushButton("Fit")
        self.visual_fit.setAutoDefault(False)
        self.visual_fit.clicked.connect(self.visual_image.fit_image)
        view_tools.addWidget(self.visual_fit)
        visual_toolbar = AdaptiveToolbar(run_group, view_group)
        visual_toolbar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        visual_layout.addWidget(visual_toolbar)
        visual_layout.addWidget(self.visual_image, 1)
        self.visual_view = QLabel(
            "Dashed outline: possible card-like object, not a verified boundary. "
            "Geometry only; no official template, security feature or authenticity check."
        )
        self.visual_view.setWordWrap(True)
        visual_layout.addWidget(self.visual_view)
        self.visual_tab = scrollable_workspace(visual_page)
        self.tabs.addTab(self.visual_tab, "Visual validation")
        self.tabs.addTab(self.evidence_tab, "Evidence Overview")
        for index in range(self.tabs.count()):
            self._set_tab_mark(self.tabs.widget(index), ReviewMark.INFO)
        self.tabs.currentChanged.connect(self._resize_table_rows)
        self.tabs.currentChanged.connect(self.evidence_table.schedule_reflow)
        self.result_source = QComboBox()
        self.result_source.setAccessibleName("OCR result source")
        self.result_source.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.result_source.setMinimumContentsLength(14)
        self.result_source.currentIndexChanged.connect(self._change_result_source)
        ocr_actions = QHBoxLayout()
        ocr_actions.addWidget(self.result_source, 1)
        box.addWidget(self.tabs, 1)
        self.field_details = QPushButton("Field evidence")
        self.field_details.setAutoDefault(False)
        self.field_details.clicked.connect(lambda: self._open_field_details(self.form.currentRow()))
        ocr_actions.addWidget(self.field_details)

        self.ocr_details = QLabel()
        self.ocr_details.setTextFormat(Qt.TextFormat.PlainText)
        self.ocr_details.setWordWrap(True)
        self.ocr_layout.addLayout(ocr_actions)
        self.ocr_layout.addWidget(self.form, 1)
        self.ocr_layout.addWidget(self.ocr_details)
        self.ocr_button = QPushButton("Run OCR")
        self.ocr_button.setAutoDefault(False)
        self.ocr_button.clicked.connect(self._check_saved_photo)
        ocr_actions.addWidget(self.ocr_button)
        self.ocr_progress = OcrProgress(self)
        box.addWidget(self.ocr_progress)

        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        box.addWidget(self.details)
        self.actions = QComboBox()
        self.actions.setAccessibleName("Case decision")
        self.actions.addItem("Choose a decision", None)
        decision_row = QHBoxLayout()
        decision_row.addWidget(self.actions)
        self.reason = QLineEdit()
        self.reason.setAccessibleName("Decision reason")
        self.reason.setPlaceholderText("Reason for rejection / new photo")
        self.reason.setMinimumWidth(80)
        self.reason.setMaxLength(MAX_DECISION_REASON)
        decision_row.addWidget(self.reason, 1)
        self.save = QPushButton("Save decision")
        self.save.setObjectName("primary")
        self.save.setAutoDefault(False)
        self.save.clicked.connect(self._save)
        decision_row.addWidget(self.save)
        box.addLayout(decision_row)
        self.actions.currentIndexChanged.connect(self._update_controls)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        close = QPushButton("Return to queue")
        self.return_button = close
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self.message, 1)
        footer.addWidget(close)
        box.addLayout(footer)
        self.details.hide()
        self.details.setVisible(bool(self.details.text()))
        self._run(self._load, self._show_case)

    def _set_tab_mark(self, tab, mark, detail=""):
        self._tab_marks[tab] = mark
        index = self.tabs.indexOf(tab)
        description = " · ".join(filter(None, (LABELS[mark], detail)))
        self.tabs.setTabIcon(index, status_icon(self.tabs, mark))
        self.tabs.setTabToolTip(index, description)
        self.tabs.tabBar().setAccessibleTabName(index, f"{self.tabs.tabText(index)}. {description}")

    def _load(self, cancel):
        try:
            case = self.repository.load_review(self.case_id)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not open the case. Return to the queue and retry.") from exc
        if DOCUMENT_PROFILES.require(case.profile, case.profile_revision) is not KTP_PROFILE:
            raise ValueError("This case does not belong to the KTP review workspace.")
        asset = None
        file_issue = None
        if case.image:
            try:
                loaded = decode_image(case.image, "ktp-el.jpg")
                if loaded.sha256 == case.image_sha256:
                    verify_image_container(case.image)
                    asset = loaded
            except ValueError:
                pass
        if asset is None:
            file_issue = inspect_file(case.image, case.image_sha256, stored_size=case.image_size)
        if asset is not None and case.forensics:
            report = case.forensics.get("models", {})
            if isinstance(report.get("results"), list):
                self.repository.restore_model_maps(
                    case, report["results"], (asset.height, asset.width)
                )
        return case, asset, file_issue

    def _show_case(self, result):
        case, asset, file_issue = result
        self.case = case if asset is not None else None
        self.file_case = case
        self.document_profile = DOCUMENT_PROFILES.require(case.profile, case.profile_revision)
        self.case_header.setText(f"{case.profile} · {case.status}\nCase ID: {case.case_id}")
        self.form.setRowCount(len(FIELDS))
        for row, field in enumerate(FIELDS):
            entry = case.fields.get(field.key)
            value = (entry.get("value") or entry.get("state")) if isinstance(entry, dict) else None
            if value is None and not field.required:
                value = "not supplied"
            self.form.setItem(row, 0, QTableWidgetItem(field.label))
            submitted = QTableWidgetItem(value if isinstance(value, str) else "—")
            submitted.setToolTip(submitted.text())
            self.form.setItem(row, 1, submitted)
        self.admin_result = case.admin_ocr
        self._submission_comparison, _ = select_ocr_report(case.ocr, case.image_sha256)
        self.result_source.blockSignals(True)
        self.result_source.clear()
        self.result_source.addItem("Submission OCR · original user-review evidence", "submission")
        if self.admin_result is not None:
            self.result_source.addItem("Admin OCR · independent recheck", "admin")
            self.result_source.setCurrentIndex(1)
        self.result_source.blockSignals(False)
        self._show_comparison(
            self.admin_result if self.admin_result is not None else case.ocr,
            admin_run=self.admin_result is not None,
        )
        if asset is None:
            self.card.scene().clear()
            self.card.scene().addText("Saved photo unavailable")
            reason = next(
                (evidence for _, status, evidence in file_issue["checks"] if status == "Review"),
                "The stored photo could not be displayed.",
            )
            self.details.setText(reason)
            self.details.show()
            self.preview_status.setText("Unavailable / integrity review")
            apply_label_help(
                self.preview_help,
                self.preview_status,
                "Document Preview",
                "Source image",
                self.preview_status.text(),
            )
            self._set_tab_mark(self.preview_tab, ReviewMark.RISK, reason)
            self._show_file_checks(file_issue)
        else:
            self.card.set_asset(asset)
            self.visual_image.set_asset(asset)
            self.preview_status.setText("Verified snapshot")
            apply_label_help(
                self.preview_help,
                self.preview_status,
                "Document Preview",
                "Source image",
                self.preview_status.text(),
            )
            self._set_tab_mark(self.preview_tab, ReviewMark.PASS, "Stored photo matches and opens.")
        if asset is None:
            self.visual_activity.setText(
                "Visual checks require a verified photo. See File checks for the saved photo issue."
            )
        self.forensics_view.set_results(asset, [])
        reports = case.forensics or {}
        if asset is not None:
            file_report = reports.get("file", {})
            if isinstance(file_report.get("checks"), list):
                self._show_file_checks(file_report, restored=True)
            self._show_visual(reports.get("visual"), restored=True)
            self._show_classical(reports.get("classical"), restored=True)
            model_report = reports.get("models", {})
            if isinstance(model_report.get("results"), list):
                self._show_models(
                    model_report["results"],
                    restored=True,
                    assessment=model_report.get("risk_assessment"),
                )
        if case.status == PENDING:
            if asset is not None:
                self.actions.addItem("Approve", APPROVED)
            self.actions.addItem("Reject", REJECTED)
            self.actions.addItem("Request a new photo", PHOTO_REQUESTED)
        elif case.decided_at:
            decision = f"Decision saved (UTC): {case.decided_at}\nReason: {case.reason or '—'}"
            self.details.setText("\n".join(filter(None, (self.details.text(), decision))))
            self.details.show()

        self._evidence_ready = True
        self._refresh_evidence()

    def _refresh_evidence(self):
        if not self._evidence_ready or self.file_case is None:
            return
        case = self.file_case
        self.evidence_note.setText(
            f"Revision {case.revision} | SHA-256: {case.image_sha256}\n"
            f"Rule profile: {self.document_profile.scope} | {self.document_profile.revision}\n"
            "Local observations only. No combined authenticity verdict. "
            "Double-click a row to inspect its source."
        )
        rows = aggregate_evidence(
            source_sha256=case.image_sha256,
            photo_verified=self.case is not None
            and getattr(self.card.asset, "sha256", None) == case.image_sha256,
            ocr=self.comparison,
            ocr_source=self._evidence_ocr_source,
            ocr_binding=self._ocr_binding,
            ocr_only_address_count=self._ocr_only_address_count,
            consistency=self._evidence_consistency,
            file_report=self._evidence_file,
            models=self._evidence_models,
            visual_report=self._visual_report,
            classical_report=self._classical_report,
            include_classical=True,
            image_width=getattr(self.card.asset, "width", None),
            image_height=getattr(self.card.asset, "height", None),
        )
        self._report_rows = rows
        self.evidence_table.setRowCount(len(rows))
        source_tabs = {
            "Upload snapshot": self.preview_tab,
            "File and provenance": self.file_tab,
            "Classical image analysis": self.classical_tab,
            "OCR comparison": self.ocr_tab,
            "Document consistency": self.consistency_tab,
            "Visual validation": self.visual_tab,
        }
        for row, finding in enumerate(rows):
            values = (
                finding.section,
                finding.source,
                finding.status,
                finding.observation,
                finding.limitation,
            )
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if col == 2:
                    tab = source_tabs.get(finding.section)
                    mark = (
                        self._tab_marks[tab]
                        if tab is not None
                        else {
                            "Consider retake": ReviewMark.REVIEW,
                            "Pilot checks available": ReviewMark.PASS,
                            "Experimental result": ReviewMark.COMPLETE,
                            "Descriptive only": ReviewMark.COMPLETE,
                        }.get(finding.status, ReviewMark.INFO)
                    )
                    mark_item(self.evidence_table, item, mark)
                self.evidence_table.setItem(row, col, item)
            apply_row_help(self.evidence_table, row, 2, "Evidence Overview")
        self.evidence_table.reflow()
        self.evidence_table.schedule_reflow()
        sources = [tab for tab in self._tab_marks if tab is not self.evidence_tab]
        marks = [self._tab_marks[tab] for tab in sources]
        highest = max(marks)
        detail_mark = highest
        if highest == ReviewMark.PASS and ReviewMark.INFO in marks:
            highest = ReviewMark.COMPLETE
            detail_mark = ReviewMark.INFO
        flagged = [
            self.tabs.tabText(self.tabs.indexOf(tab))
            for tab in sources
            if self._tab_marks[tab] == detail_mark
        ]
        detail = ", ".join(flagged)
        if highest != detail_mark:
            detail = f"Checks pending: {detail}"
        self._set_tab_mark(self.evidence_tab, highest, detail)
        self.review_summary.setText(
            f"Local sections: {len(marks)} | Passed: {marks.count(ReviewMark.PASS)} | "
            f"Discrepancies: {marks.count(ReviewMark.RISK)} | "
            f"Completed / limited: {marks.count(ReviewMark.COMPLETE)} | "
            f"Review: {marks.count(ReviewMark.REVIEW)} | "
            f"Informational / unchecked: {marks.count(ReviewMark.INFO)}. "
            "These counts are workflow observations, not an authenticity rating."
        )
        self.review_next.setEnabled(any(mark != ReviewMark.PASS for mark in marks))

    def _investigation_text(self):
        if not self._evidence_ready or self.file_case is None or self.worker is not None:
            raise ValueError("Finish loading or processing the case before preparing a report.")
        return build_investigation_report(
            self.file_case,
            self._report_rows,
            ocr_source=self._evidence_ocr_source,
            model_level=self._report_model_level,
        )

    def _open_investigation(self):
        try:
            report = self._investigation_text()
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        dialog = InvestigationReportDialog(report, self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _inspect_flagged_section(self):
        for mark in (ReviewMark.RISK, ReviewMark.REVIEW, ReviewMark.COMPLETE, ReviewMark.INFO):
            for index in range(self.tabs.count()):
                tab = self.tabs.widget(index)
                if tab is not self.evidence_tab and self._tab_marks.get(tab) == mark:
                    self.tabs.setCurrentWidget(tab)
                    return

    def _open_evidence_source(self, row, _column=0):
        item = self.evidence_table.item(row, 0)
        if item is None:
            return
        target = {
            "Upload snapshot": self.tabs.widget(0),
            "File and provenance": self.file_tab,
            "Photo quality": self.file_tab,
            "Card region quality": self.file_tab,
            "Classical image analysis": self.classical_tab,
            "OCR comparison": self.ocr_tab,
            "Document consistency": self.consistency_tab,
            "DiffNet": self.model_tab,
            "TruFor": self.model_tab,
            "Model comparison": self.model_tab,
            "Visual validation": self.visual_tab,
        }.get(item.text())
        if target is not None:
            self.tabs.setCurrentWidget(target)
            if item.text() in ("DiffNet", "TruFor"):
                self.forensics_view.model.setCurrentIndex(
                    self.forensics_view.model.findData(item.text())
                )

    def _change_result_source(self, index):
        if self.case is None or index < 0:
            return
        admin = self.result_source.itemData(index) == "admin"
        result = self.admin_result if admin else self.case.ocr
        self._show_comparison(result or {}, admin_run=admin)

    def _resize_table_rows(self, *args):
        self.form.resizeRowsToContents()

    def _show_comparison(self, comparison, *, admin_run):
        comparison, self._ocr_binding = select_ocr_report(
            comparison, self.file_case.image_sha256 if self.file_case else None
        )
        self.comparison = comparison
        self._evidence_ocr_source = "Admin OCR" if admin_run else "Submission OCR"
        checks = comparison.get("fields", {})
        marks = []
        missing_required = False
        self._show_consistency(checks if self.case is not None else {}, admin_run=admin_run)
        for row, field in enumerate(FIELDS):
            check = checks.get(field.key, {})
            read_value = str(check.get("display_value") or check.get("value") or "—")
            read_item = QTableWidgetItem(read_value)
            alternatives = check.get("candidates") or []
            if not check.get("value") and alternatives:
                read_item.setText(" / ".join(str(item["value"]) for item in alternatives))
                read_item.setToolTip("Conflicting OCR candidates; review the original photo.")
            else:
                read_item.setToolTip(read_value)
            self.form.setItem(row, 2, read_item)
            original = (
                self._submission_comparison.get("fields", {}).get(field.key, {})
                if self.case
                else {}
            )
            submitted_item = self.form.item(row, 1)
            if submitted_item is not None and "user_changed" in original:
                initial = original.get("initial_suggestion") or "—"
                changed = (
                    "Edited / marked by user"
                    if original["user_changed"]
                    else "Unchanged from suggestion"
                )
                submitted_item.setToolTip(
                    f"{submitted_item.text()}\nInitial OCR suggestion: {initial}\n{changed}"
                )
            status = check.get("status", "Not checked")
            result_item = QTableWidgetItem(status)
            mark = OCR_MARKS.get(status, ReviewMark.INFO) if self.case else ReviewMark.INFO
            if self.case and field.required and status == NO_VALUE:
                mark = ReviewMark.REVIEW
            submitted_entry = self.case.fields.get(field.key) if self.case else None
            optional_without_values = (
                self.case is not None
                and not field.required
                and status == UNCERTAIN
                and (
                    submitted_entry is None
                    or isinstance(submitted_entry, dict)
                    and submitted_entry.get("state") == "not supplied"
                )
                and not check.get("value")
                and not alternatives
                and check.get("reason") in (None, "No reliable value extracted")
            )
            if optional_without_values:
                mark = ReviewMark.INFO
                result_item.setText("No optional value to compare")
            missing_required |= field.required and mark == ReviewMark.INFO
            marks.append(mark)
            mark_item(self.form, result_item, mark)
            if status == OCR_ONLY:
                result_item.setText("Accepted OCR reading")
                result_item.setToolTip(
                    "OCR accepted the reading from the photo. No form value was available to compare."
                )
            elif status == FORMAT_MATCH:
                result_item.setToolTip(
                    "Letters and numbers agree after limited address-format normalization. Check the original for ambiguous word boundaries."
                )
            elif check.get("reason") and not optional_without_values:
                result_item.setToolTip(check["reason"])
            self.form.setItem(row, 3, result_item)
            apply_row_help(self.form, row, 3, "OCR Comparison")
            for column, score, tip in (
                (
                    4,
                    check.get("ocr_confidence"),
                    "Recognition score of the extracted text. Not document authenticity.",
                ),
                (
                    5,
                    check.get("decision_score", check.get("confidence")),
                    "Conservative decision score combining OCR and field assignment rules. Not a calibrated probability.",
                ),
            ):
                score_item = QTableWidgetItem(
                    f"{score:.2f}%" if isinstance(score, (int, float)) else "—"
                )
                score_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                score_item.setToolTip(tip)
                self.form.setItem(row, column, score_item)
        self.form.resizeRowsToContents()
        highest = max(marks, default=ReviewMark.INFO)
        if highest == ReviewMark.PASS and missing_required:
            highest = ReviewMark.REVIEW
        if self._ocr_binding == "Source mismatch":
            highest = ReviewMark.REVIEW
        self._set_tab_mark(self.ocr_tab, highest, self._evidence_ocr_source)
        note = comparison.get("note")
        if not note and checks:
            matched = sum(check.get("status") == MATCH for check in checks.values())
            different = sum(check.get("status") == MISMATCH for check in checks.values())
            uncertain = sum(check.get("status") == UNCERTAIN for check in checks.values())
            note = f"{matched} matched · {different} different · {uncertain} for manual review"
        self.ocr_details.setText(
            ("Admin OCR · " if admin_run else "")
            + (f"{comparison['engine']} · " if comparison.get("engine") else "")
            + (note or "No saved OCR result. Run OCR on the saved photo to compare fields.")
            + f" | {self._ocr_binding}"
        )
        self._refresh_evidence()

    def _show_consistency(self, checks, *, admin_run):
        inputs = select_validation_inputs(
            self.case.fields if self.case is not None else {},
            checks,
            (field.key for field in self.document_profile.fields),
        )
        matching_values = inputs.comparable
        address_candidates = inputs.provisional_address
        self._ocr_only_address_count = len(address_candidates)

        source = "Admin OCR" if admin_run else "Submission OCR"
        self.consistency_note.setText(
            f"{source} · Uses fields that agree with the submitted form. "
            "A unique match in the address reference passes the address check, "
            "including when a level comes from a reliable OCR-only reading. "
            f"Compared inputs: {len(matching_values)}; OCR-only address inputs: {len(address_candidates)}. "
            f"{self._ocr_binding}. Change the source in OCR Comparison."
        )
        findings = self.document_profile.assess_consistency(
            matching_values, address_candidates=address_candidates
        )
        self.consistency_table.setRowCount(len(findings))
        marks = []
        for row, finding in enumerate(findings):
            mark = CONSISTENCY_MARKS.get(finding[1], ReviewMark.INFO) if checks else ReviewMark.INFO
            marks.append(mark)
            for column, value in enumerate(finding):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 1:
                    mark_item(self.consistency_table, item, mark)
                self.consistency_table.setItem(row, column, item)
            apply_row_help(self.consistency_table, row, 1, "Document Consistency")
        self.consistency_table.resizeRowsToContents()
        self._set_tab_mark(
            self.consistency_tab, max(marks, default=ReviewMark.INFO), "Offline field rules"
        )
        self._evidence_consistency = findings

    def _open_field_details(self, row, _column=0):
        if not 0 <= row < len(FIELDS):
            return
        field = FIELDS[row]
        check = self.comparison.get("fields", {}).get(field.key, {})
        dialog = QDialog(self)
        dialog.setWindowTitle(f"OCR evidence · {field.label}")
        layout = dialog_workspace(dialog, 720, 530)
        summary = QPlainTextEdit()
        summary.setReadOnly(True)
        submitted = self.form.item(row, 1)
        lines = [
            f"Submitted: {submitted.text() if submitted else '—'}",
            f"Raw OCR: {check.get('value') or '—'}",
            f"Display value: {check.get('display_value') or check.get('value') or '—'}",
            f"OCR confidence: {check.get('ocr_confidence')}",
            f"Field score: {check.get('decision_score', check.get('confidence'))}",
            f"Normalized for comparison: {check.get('normalized') or '—'}",
            f"Result: {check.get('status', 'Not checked')}",
            f"Reason: {check.get('reason') or '—'}",
        ]
        if self.case:
            original = self._submission_comparison.get("fields", {}).get(field.key, {})
            if "user_changed" in original:
                lines.extend(
                    [
                        f"Initial suggestion: {original.get('initial_suggestion') or '—'}",
                        f"User edited or marked field: {'Yes' if original['user_changed'] else 'No'}",
                        f"Original OCR status: {original.get('initial_ocr_status') or '—'}",
                    ]
                )
        records = check.get("evidence") or []
        for item in records:
            score = item.get("confidence")
            score_text = f"{score:.2f}%" if isinstance(score, (int, float)) else "—"
            lines.append(
                f"{item.get('engine', 'OCR')} · {score_text} · {item.get('assignment', '—')} · {item.get('value', '—')}"
            )
        if not records:
            lines.append("No source coordinates stored. Run OCR again to collect evidence.")
        summary.setPlainText("\n".join(lines))
        layout.addWidget(summary, 1)
        choices = QComboBox()
        choices.setAccessibleName("OCR evidence reading")
        layout.addWidget(choices)
        image_label = QLabel("No source crop available for this reading.")
        image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image_label.setMinimumHeight(120)
        layout.addWidget(image_label, 1)

        def show_crop(index):
            image_label.clear()
            image_label.setText("No source crop available for this reading.")
            if not 0 <= index < len(records) or self.card.asset is None:
                return
            bounds = records[index].get("box")
            if not isinstance(bounds, list) or len(bounds) != 4:
                return
            if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in bounds):
                return
            asset = self.card.asset
            x0, y0, x1, y1 = bounds
            pad = max(4, (y1 - y0) * 0.35)
            x0, y0 = max(0, math.floor(x0 - pad)), max(0, math.floor(y0 - pad))
            x1, y1 = min(asset.width, math.ceil(x1 + pad)), min(asset.height, math.ceil(y1 + pad))
            if x1 <= x0 or y1 <= y0:
                return
            crop = asset.bgr[y0:y1, x0:x1].copy()
            h, w = crop.shape[:2]
            image = QImage(crop.data, w, h, crop.strides[0], QImage.Format.Format_BGR888).copy()
            pixmap = QPixmap.fromImage(image).scaled(
                650,
                210,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            image_label.setPixmap(pixmap)

        for index, item in enumerate(records, 1):
            choices.addItem(f"{index}. {item.get('engine', 'OCR')} · {item.get('assignment', '—')}")
        choices.currentIndexChanged.connect(show_crop)
        show_crop(choices.currentIndex())
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def _batch_steps(self):
        # Preview integrity is checked at load and again by File checks.
        # OCR recomputes document consistency using the newly saved comparison.
        return (
            ("OCR and document consistency", self.ocr_tab, self._batch_ocr),
            ("File and photo checks", self.file_tab, self._check_file),
            ("Classical image analysis", self.classical_tab, self._check_classical),
            ("AI model checks", self.model_tab, self._check_models),
            ("Visual geometry", self.visual_tab, self._check_visual),
        )

    def _run_all_checks(self):
        if self.worker is not None or self._batch_active or not self._evidence_ready:
            return
        self._batch_active = True
        self._batch_stop = False
        self._batch_index = 0
        self._batch_errors = []
        self._batch_skipped = []
        self.batch_progress.setValue(0)
        self.batch_progress.show()
        self.batch_status.show()
        self.stop_all_button.setEnabled(True)
        self.stop_all_button.show()
        self.tabs.setCurrentWidget(self.evidence_tab)
        self._advance_batch()

    def _batch_ocr(self):
        if self.case is not None:
            self._run(partial(self._run_ocr, self.case, None), self._ocr_saved, ocr=True)

    def _advance_batch(self):
        steps = self._batch_steps()
        while self._batch_index < len(steps) and not self._batch_stop:
            name, tab, start = steps[self._batch_index]
            self._batch_current = (name, tab)
            self.batch_status.setText(f"Stage {self._batch_index + 1} of {len(steps)}: {name}")
            start()
            if self.worker is not None:
                return
            self._batch_skipped.append(name)
            self._batch_index += 1
            self.batch_progress.setValue(self._batch_index)
        self._finish_batch()

    def _batch_failed(self, message):
        name, tab = self._batch_current
        self._batch_errors.append(f"{name}: {message}")
        self._set_tab_mark(tab, ReviewMark.REVIEW, "Latest check failed; prior evidence retained.")
        if tab is self.ocr_tab:
            self._set_tab_mark(
                self.consistency_tab,
                ReviewMark.REVIEW,
                "Latest OCR failed; consistency not refreshed.",
            )
        self._refresh_evidence()

    def _stop_all_checks(self):
        if self._batch_active:
            self._batch_stop = True
            self.stop_all_button.setEnabled(False)
            self.batch_status.setText("Stopping after the current check finishes.")

    def _finish_batch(self):
        self._batch_active = False
        self._batch_current = None
        self.stop_all_button.hide()
        self.tabs.setCurrentWidget(self.evidence_tab)
        self._refresh_evidence()
        summary = (
            f"Stopped after {self._batch_index} of {len(self._batch_steps())} stages."
            if self._batch_stop
            else "All available checks attempted."
        )
        if self._batch_errors:
            summary += " Failed: " + "; ".join(self._batch_errors) + "."
        if self._batch_skipped:
            summary += " Skipped: " + ", ".join(self._batch_skipped) + " (unavailable input)."
        if any(r.get("status") == "Not configured" for r in self._evidence_models):
            summary += " One or more AI models are not configured."
        summary += " Review the individual results; no decision was recorded."
        self.batch_status.setText(summary)
        self.message.clear()
        self._update_controls()

    def _check_models(self):
        if self.case is not None and self.worker is None:
            asset = self.card.asset
            self._run(
                partial(self._run_models, self.case, (asset.height, asset.width)),
                self._show_models,
                model_controls=True,
            )

    def _run_models(self, case, shape, cancel, progress, pause):
        results = run_models(
            case.image, case.image_sha256, cancel=cancel, progress=progress, pause=pause
        )
        assessment = assess_local_risk(results, case.image_sha256)
        if not cancel.is_set():
            report = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "risk_assessment": assessment,
                "results": [
                    {
                        key: r[key]
                        for key in (
                            "model",
                            "status",
                            "detail",
                            "score",
                            "source_sha256",
                            "checkpoint_sha256",
                        )
                        if key in r
                    }
                    for r in results
                ],
            }
            self.repository.save_forensics(case, "models", report, results=results, shape=shape)
        return results, assessment

    def _show_models(self, results, *, restored=False, assessment=None):
        if not restored:
            results, assessment = results
        source_hash = getattr(self.card.asset, "sha256", None)
        if restored:
            assessment = stored_assessment(results, source_hash, assessment)
        elif not isinstance(assessment, dict):
            assessment = assess_risk(results, source_hash)
        scores = summarize_scores(results, source_hash)["scores"]
        self.model_table.setRowCount(len(results))
        for row, result in enumerate(results):
            status = result["status"]
            model = result["model"]
            score = scores.get(model)
            detail = result["detail"]
            mark = ReviewMark.REVIEW
            if status == "Not configured":
                mark = ReviewMark.INFO
                detail = "Runtime or weights unavailable."
            elif status == "Experimental result":
                if score is not None:
                    status = "Scored"
                    mark = ReviewMark.COMPLETE
                    detail = (
                        "Map available" if result.get("localization") is not None else "Score only"
                    )
                else:
                    status = "Invalid score"
                    detail = "Score missing, duplicated, or from a different photo."
            for col, value in enumerate(
                (model, status, f"{score:.2f}/100" if score is not None else "—", detail)
            ):
                item = QTableWidgetItem(value)
                if col == 1:
                    mark_item(self.model_table, item, mark)
                if col == 3:
                    item.setToolTip(result["detail"] if score is not None else detail)
                self.model_table.setItem(row, col, item)
            apply_row_help(self.model_table, row, 1, "AI model results")
        self.model_table.setVisible(bool(results))
        self._resize_model_table()
        completed = len(scores)
        note = f"{completed} of 2 models returned valid scores."
        if restored:
            available = sum(
                r.get("model") in scores and r.get("localization") is not None for r in results
            )
            note += (
                f" {available}/{completed} saved maps available."
                if available
                else " Saved summary only. Run AI models to generate maps."
            )
        self.model_note.setText(note)
        self.forensics_view.set_results(
            self.card.asset,
            results,
            assessment=assessment,
            basis="saved model run" if restored else "current model run",
        )
        self._report_model_level = assessment.get("level", "Inconclusive")
        self._evidence_models = results
        self._mark_model_assessment(self._report_model_level)
        if not restored:
            self.model_progress.update_stage(100, "Model check attempt finished.")
            self.message.setText(f"Model check finished. {note}")

    def _resize_model_table(self, *_):
        self.model_table.resizeRowsToContents()
        height = (
            self.model_table.horizontalHeader().height()
            + 4
            + sum(self.model_table.rowHeight(row) for row in range(self.model_table.rowCount()))
        )
        self.model_table.setFixedHeight(min(180, max(62, height)))

    def _inspect_model_row(self, row, _column):
        name = self.model_table.item(row, 0).text()
        index = self.forensics_view.model.findData(name)
        if index >= 0:
            self.forensics_view.model.setCurrentIndex(index)

    def _check_calibration(self):
        if self.worker is not None or not self.calibration_button.isEnabled():
            return
        assessment = assess_local_risk(self._evidence_models, self.case.image_sha256)
        self.forensics_view.set_assessment(assessment, basis="current profile on saved scores")
        self._mark_model_assessment(assessment["level"])

    def _mark_model_assessment(self, level):
        attempted = any(result["status"] != "Not configured" for result in self._evidence_models)
        scores = summarize_scores(self._evidence_models, getattr(self.card.asset, "sha256", None))
        complete = scores["coverage"] == scores["expected"]
        if complete:
            mark = MODEL_RISK_MARKS.get(level, ReviewMark.COMPLETE)
        else:
            mark = ReviewMark.REVIEW if attempted else ReviewMark.INFO
        self._set_tab_mark(
            self.model_tab,
            mark,
            f"{scores['coverage']}/{scores['expected']} valid scores; AI assessment: {level}. "
            "Execution success is not authenticity confirmation.",
        )
        self._refresh_evidence()

    def _check_visual(self):
        if self.case is not None and self.worker is None and self.card.asset is not None:
            self.visual_activity.setText("Running geometry checks on the saved photo…")
            self.visual_busy.show()
            self._run(
                partial(self._run_visual, self.case, self.card.asset),
                self._show_visual,
                failed=self._visual_failed,
            )

    def _visual_failed(self, message):
        self.visual_busy.hide()
        self.visual_activity.setText(
            f"Geometry check failed: {message} Previous saved result retained."
        )

    def _run_visual(self, case, asset, cancel):
        if asset.sha256 != case.image_sha256:
            raise ValueError("Visual source does not match the reviewed photo.")
        report = inspect_geometry(asset)
        if not cancel.is_set():
            self.repository.save_forensics(case, "visual", report)
        return report

    def _visual_description(self):
        asset = self.card.asset
        return describe_geometry(
            self._visual_report,
            asset.sha256 if self.case is not None and asset is not None else None,
            getattr(asset, "width", None),
            getattr(asset, "height", None),
        )

    def _show_visual(self, report, *, restored=False):
        self._visual_report = report
        status, observation, points = self._visual_description()
        self.visual_note.setText(f"{status} | {observation}")
        apply_label_help(
            self.visual_help, self.visual_note, "Visual validation", "Visual geometry", status
        )
        mark = (
            ReviewMark.REVIEW if status in {"Candidate only", "No candidate"} else ReviewMark.INFO
        )
        self._set_tab_mark(self.visual_tab, mark, observation)
        self.visual_busy.hide()
        self.visual_overlay.setEnabled(bool(points))
        self.visual_preview.setEnabled(bool(points))
        self.visual_overlay.blockSignals(True)
        self.visual_overlay.setChecked(True)
        self.visual_overlay.blockSignals(False)
        self.visual_image.set_boundary(points)
        self.card.set_boundary()
        if status == "Not available":
            self.visual_activity.setText("No usable saved result. Run visual geometry checks.")
        else:
            timestamp = report.get("timestamp")
            try:
                checked = (
                    datetime.fromisoformat(timestamp)
                    .astimezone(timezone.utc)
                    .isoformat(timespec="seconds")
                )
            except (TypeError, ValueError, OverflowError, OSError):
                checked = "Unavailable"
            origin = "Saved result loaded" if restored else "Geometry check completed and saved"
            self.visual_activity.setText(f"{origin} | Last check (UTC): {checked}")
        if not restored:
            self.message.setText(f"Visual geometry check finished. {status}.")
        self._refresh_evidence()

    def _toggle_visual_outline(self, enabled):
        _, _, points = self._visual_description()
        self.visual_image.set_boundary(points if enabled else ())

    def _inspect_outline(self):
        _, _, points = self._visual_description()
        if points:
            self.card.set_boundary(points)
            self.tabs.setCurrentWidget(self.tabs.widget(0))

    def _current_classical_grid(self):
        asset = self.card.asset
        if asset is None:
            return None
        return diagnostic_grid(
            self._classical_report,
            asset.sha256,
            self.classical_table.currentRow(),
            asset.width,
            asset.height,
        )

    def _current_classical_details(self):
        asset = self.card.asset
        if asset is None:
            return None
        return diagnostic_details(
            self._classical_report,
            asset.sha256,
            self.classical_table.currentRow(),
            asset.width,
            asset.height,
        )

    def _update_classical_map(self, *_):
        self.classical_map_button.setEnabled(
            self.worker is None
            and (
                self._current_classical_grid() is not None
                or self._current_classical_details() is not None
            )
        )

    def _open_classical_map(self, *_):
        if self.worker is not None:
            return
        grid = self._current_classical_grid()
        details = self._current_classical_details()
        if grid is None and details is None:
            return
        index = self.classical_table.currentRow()
        result = self._classical_report["results"][index]
        if grid is not None:
            rect, values = grid
            dialog = ClassicalMapDialog(
                self.card.asset, result["tool"], rect, values, result["grid"]["unit"], self
            )
        else:
            dialog = ClassicalDetailsDialog(self.card.asset, result["tool"], details, self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _check_classical(self):
        if self.case is not None and self.worker is None and self.card.asset is not None:
            self._run(
                partial(self._run_classical, self.case, self.card.asset), self._show_classical
            )

    def _run_classical(self, case, asset, cancel):
        if asset.sha256 != case.image_sha256:
            raise ValueError("Image analysis source mismatch.")
        report = inspect_classical(case.image, asset, cancel)
        if not cancel.is_set():
            self.repository.save_forensics(case, "classical", report)
        return report

    def _show_classical(self, report, *, restored=False):
        self._classical_report = report
        rows = validated_rows(report, getattr(self.card.asset, "sha256", None))
        self.classical_table.setRowCount(len(rows))
        for index, result in enumerate(rows):
            for col, key in enumerate(("tool", "status", "observation", "limitation")):
                item = QTableWidgetItem(result[key])
                item.setToolTip(result[key])
                if key == "status":
                    mark_measurement_item(self.classical_table, item, result[key])
                self.classical_table.setItem(index, col, item)
            apply_row_help(self.classical_table, index, 1, "Image Forensics")
        self.classical_table.reflow()
        self.classical_table.schedule_reflow()
        count = sum(r["status"] == "Descriptive only" for r in rows)
        applicable = sum(r["status"] != "Not applicable" for r in rows)
        self._update_classical_map()
        self.classical_note.setText(
            f"{count}/{applicable or 6} applicable measurements; {len(rows) - applicable} not applicable. Manual review required; no validated fraud score. "
            + (
                "Saved report."
                if restored and rows
                else "Run on original photo; review limitations."
            )
        )
        self._set_tab_mark(
            self.classical_tab,
            ReviewMark.REVIEW if rows else ReviewMark.INFO,
            f"{count}/{applicable or 6} applicable measurements; manual review required. No authenticity conclusion.",
        )
        self._refresh_evidence()
        if not restored:
            self.message.setText("Classical analysis finished; review individual limitations.")

    def _check_file(self):
        if self.file_case is not None and self.worker is None:
            self._run(
                partial(self._inspect_file, self.file_case, self.card.asset),
                self._show_file_checks,
            )

    def _inspect_file(self, case, asset, cancel):
        result = inspect_file(
            case.image, case.image_sha256, stored_size=case.image_size, asset=asset
        )
        if not cancel.is_set():
            self.repository.save_forensics(
                case,
                "file",
                {
                    **result,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                },
            )
        return result

    def _show_file_checks(self, result, *, restored=False):
        # Older file reports include a placeholder for the separate AI analysis.
        checks = [check for check in result["checks"] if check[0] != "Learned tamper localization"]
        summary = summarize_file_checks(
            checks,
            version=result.get("version"),
            binding_mismatch=result.get("c2pa_binding_mismatch") is True,
        )
        self.file_summary.setText(f"{summary.priority} · C2PA: {summary.c2pa_status}")
        neutral_annotations = {
            "Consistent": "No alert",
            "Readable": "No alert",
            "Within pilot range": "No alert",
            "Valid signature": "No alert",
            "Not run": "Not checked",
            "Not verified": "Unverified",
        }
        self.forensics_table.setRowCount(len(checks))
        for row, (check, priority) in enumerate(zip(checks, summary.row_priorities, strict=True)):
            _, status, _ = check
            annotation = priority or neutral_annotations.get(status, "Informational")
            mark = ReviewMark.INFO
            if priority in {"Integrity blocked", "Replacement needed"}:
                mark = ReviewMark.RISK
            elif priority:
                mark = ReviewMark.REVIEW
            elif annotation == "No alert":
                mark = ReviewMark.PASS
            for col, value in enumerate((*check, annotation)):
                item = QTableWidgetItem(value)
                if col == 1:
                    mark_item(self.forensics_table, item, mark)
                self.forensics_table.setItem(row, col, item)
            apply_row_help(self.forensics_table, row, 1, "File checks")
        self.forensics_table.resizeRowsToContents()
        outcomes = {name: status for name, status, _ in checks}
        file_mark = ReviewMark.INFO
        if summary.priority in {"Integrity blocked", "Replacement needed"}:
            file_mark = ReviewMark.RISK
        elif summary.priority != "No file alerts":
            file_mark = ReviewMark.REVIEW
        elif checks:
            file_mark = ReviewMark.REVIEW
            if (
                self.case is not None
                and outcomes.get("Stored file integrity") == "Consistent"
                and outcomes.get("File structure") == "Readable"
            ):
                file_mark = ReviewMark.COMPLETE
                if (
                    result.get("version") == FILE_CHECK_VERSION
                    and summary.c2pa_status in {"Unsigned", "Valid signature"}
                    and all(
                        outcomes.get(name) == "Within pilot range"
                        for name in ("Sharpness", "Lighting", "Contrast")
                    )
                ):
                    file_mark = ReviewMark.PASS
        detail = self.file_summary.text()
        if file_mark == ReviewMark.COMPLETE:
            detail += " | Some checks incomplete or older; refresh the report."
        self._set_tab_mark(self.file_tab, file_mark, detail)
        notes = self._file_check_explanation(checks, summary.priority, summary.c2pa_status)
        if restored:
            notes.append("Saved report.")
            if result.get("version") != FILE_CHECK_VERSION:
                notes.append("Rerun to refresh this older file report.")
        else:
            self.message.setText("Local file checks complete.")
        self.file_note.setText(" ".join(notes))
        self.file_note.setVisible(bool(notes))
        self._evidence_file = result
        self._refresh_evidence()

    @staticmethod
    def _file_check_explanation(checks, priority, c2pa_status):
        outcomes = {name: status for name, status, _ in checks}
        guidance = {
            "Integrity blocked": "Investigate the upload snapshot before using the stored photo.",
            "High provenance alert": "Review the mismatch and ask for the original photo if available.",
            "Replacement needed": "Request a usable copy of the photo.",
            "Provenance review": "Review the C2PA error and ask for the original photo if available.",
        }
        notes = []
        usable = (
            outcomes.get("Stored file integrity") == "Consistent"
            and outcomes.get("File structure") == "Readable"
        )
        if priority == "No file alerts":
            if usable:
                notes.append("The saved photo matches the upload and opens correctly.")
            else:
                notes.append(
                    "The available checks found no alert. Run the file checks to refresh the evidence."
                )
            if all(
                outcomes.get(name) == "Within pilot range"
                for name in ("Sharpness", "Lighting", "Contrast")
            ):
                notes.append("Sharpness, lighting, and contrast are within the pilot ranges.")
        elif priority in guidance:
            notes.append(guidance[priority])

        c2pa_explanation = {
            "Unsigned": "The photo has no embedded C2PA signature. This is informational for this intake.",
            "Signer untrusted": "The signer is outside the local trust list. This is informational for this intake.",
            "Not run": "The C2PA check did not run for this report.",
            "Not verified": "C2PA could not be verified. See the reason in the C2PA row.",
            "Valid signature": "C2PA verified that the signature matches the photo and the signer is trusted.",
        }.get(c2pa_status)
        if c2pa_explanation:
            notes.append(c2pa_explanation)
        if any(
            outcomes.get(name) == "Not available"
            for name in ("EXIF metadata", "Image orientation", "Capture time", "Software metadata")
        ):
            notes.append("Missing metadata is informational.")
        if PHOTO_QUALITY_RETAKE in outcomes.values():
            notes.append("If card details are hard to read, consider requesting a new photo.")
        if "Sharpness" in outcomes:
            notes.append("Quality estimates use the whole photo, including its background.")
        if priority == "No file alerts" and usable:
            notes.append(
                "Continue with Document Preview and OCR Comparison before deciding the case."
            )
        return notes

    def _check_saved_photo(self):
        if self.case is not None and self.worker is None:
            self._run(
                partial(self._run_ocr, self.case, self.card.region), self._ocr_saved, ocr=True
            )

    def _run_ocr(self, case: CaseReview, region, cancel, progress):
        result = assess_saved_card(
            case.image, case.fields, region=region, use_rapid=True, progress=progress
        )
        result = dict(result)
        result.setdefault("source_image_sha256", case.image_sha256)
        progress(97, "Saving OCR comparison…")
        try:
            self.repository.save_admin_ocr(case, result)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not save the OCR comparison. You can retry.") from exc
        return result

    def _ocr_saved(self, result):
        self.admin_result = result
        self.result_source.blockSignals(True)
        if self.result_source.findData("admin") < 0:
            self.result_source.addItem("Admin OCR · independent recheck", "admin")
        self.result_source.setCurrentIndex(self.result_source.findData("admin"))
        self.result_source.blockSignals(False)
        self._show_comparison(result, admin_run=True)
        if not self._batch_active:
            self.tabs.setCurrentWidget(self.ocr_tab)
        self.ocr_progress.update_stage(100, "OCR comparison saved.")
        self.message.setText("OCR comparison saved.")

    def _save(self):
        status = self.actions.currentData()
        if status is None or self.worker is not None or self._batch_active:
            return
        reason = self.reason.text().strip()
        if status != APPROVED and not reason:
            self.message.setText("Enter a reason for this decision.")
            self.reason.setFocus()
            return
        self._run(partial(self._record, status, reason), self._saved)

    def _record(self, status, reason, cancel):
        try:
            decided_at = self.repository.record_decision(self.case_id, status, reason)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Could not save the decision. You can retry.") from exc
        return status, reason, decided_at

    def _saved(self, result):
        status, reason, decided_at = result
        self.file_case = replace(
            self.file_case, status=status, reason=reason, decided_at=decided_at
        )
        if self.case is not None:
            self.case = self.file_case
        self.case_header.setText(f"Case ID: {self.case_id} · {status}")
        self.details.setText(f"Decision recorded · {status}\nReason: {reason or '—'}")
        self.details.show()
        self.actions.clear()
        self.reason.clear()
        self.message.clear()

    def _toggle_model_pause(self):
        worker = self.worker
        if worker is None or not worker.reports_control or worker.cancel_event.is_set():
            return
        if worker.pause_event.is_set():
            worker.pause_event.clear()
            self.pause_button.setText("Pause")
            self.message.setText("Resume requested…")
        else:
            worker.pause_event.set()
            self.pause_button.setText("Resume")
            self.message.setText("Pause requested…")

    def _cancel_models(self):
        worker = self.worker
        if worker is None or not worker.reports_control:
            return
        worker.cancel_event.set()
        worker.pause_event.clear()
        self.pause_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.message.setText("Cancelling AI analysis…")
        self.model_progress.status.setText("Stopping AI engine…")

    def _model_progress(self, percent, stage):
        if self.worker is None or self.worker.cancel_event.is_set():
            return
        self.model_progress.update_stage(percent, stage)
        if stage.startswith("Paused"):
            self.model_progress.busy.hide()
            self.message.setText(stage)
        elif stage.startswith("Running"):
            self.model_progress.busy.show()
            self.message.setText("Working…")
        if percent >= 95:
            self.pause_button.setEnabled(False)
            self.cancel_button.setEnabled(False)

    def _run(self, job, done, *, ocr=False, model_controls=False, failed=None):
        self.message.setText("Working…")
        self.worker = Worker(
            job, self, reports_progress=ocr or model_controls, reports_control=model_controls
        )
        if model_controls:
            self.model_progress.begin("Starting AI analysis…")
            self.worker.progress.connect(self._model_progress, Qt.ConnectionType.QueuedConnection)
            self.pause_button.setText("Pause")
            self.pause_button.setEnabled(True)
            self.cancel_button.setEnabled(True)
            self.model_controls.show()
        elif ocr:
            self.ocr_progress.begin()
            self.worker.progress.connect(
                self.ocr_progress.update_stage, Qt.ConnectionType.QueuedConnection
            )
        self._update_controls()
        self.worker.succeeded.connect(done, Qt.ConnectionType.QueuedConnection)
        self.worker.failed.connect(self.message.setText, Qt.ConnectionType.QueuedConnection)
        if failed is not None:
            self.worker.failed.connect(failed, Qt.ConnectionType.QueuedConnection)
        if self._batch_active:
            self.worker.failed.connect(self._batch_failed, Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.worker.start()

    def _finished(self):
        self.worker.wait()
        cancelled = self.worker.reports_control and self.worker.cancel_event.is_set()
        self.worker.deleteLater()
        self.worker = None
        self.ocr_progress.finish()
        self.model_progress.finish()
        self.model_controls.hide()
        if cancelled:
            self.message.setText("AI analysis cancelled. Previous saved results retained.")
        if self.message.text() == "Working…":
            self.message.clear()
        if self._batch_active:
            if cancelled:
                self._batch_stop = True
                name, _ = self._batch_current
                self._batch_errors.append(f"{name}: cancelled; previous evidence retained")
            self._batch_index += 1
            self.batch_progress.setValue(self._batch_index)
            self._advance_batch()
            return
        self._update_controls()

    def _update_controls(self):
        self.run_all_button.setEnabled(
            self.worker is None and not self._batch_active and self._evidence_ready
        )
        self.result_source.setEnabled(not self._batch_active)
        self.ocr_button.setEnabled(self.worker is None and self.case is not None)
        self.preview_ocr.setEnabled(self.worker is None and self.case is not None)
        self.forensics_button.setEnabled(self.worker is None and self.file_case is not None)
        self.model_button.setEnabled(self.worker is None and self.case is not None)
        self.classical_button.setEnabled(self.worker is None and self.case is not None)
        self._update_classical_map()
        model_scores = summarize_scores(
            self._evidence_models, getattr(self.card.asset, "sha256", None)
        )
        self.calibration_button.setEnabled(
            self.worker is None
            and self.case is not None
            and model_scores["coverage"] == model_scores["expected"]
        )
        visual_ready = self.case is not None and self.card.asset is not None
        self.visual_button.setEnabled(self.worker is None and visual_ready)
        if not visual_ready or self.worker is None:
            self.visual_button.setText("Run visual geometry checks")
        elif self.visual_busy.isHidden():
            self.visual_button.setText("Another check is running")
        else:
            self.visual_button.setText("Checking geometry…")
        self.report_button.setEnabled(self.worker is None and self._evidence_ready)
        active = self.worker is None and self.actions.count() > 1
        self.actions.setEnabled(active)
        self.reason.setEnabled(active)
        self.save.setEnabled(active and self.actions.currentData() is not None)

    def done(self, result):
        if self.worker is None and not self._batch_active:
            super().done(result)
