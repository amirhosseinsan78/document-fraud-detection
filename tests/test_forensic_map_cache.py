import hashlib
import io
import sqlite3
import time
from contextlib import closing

import numpy as np
import pytest
from PIL import Image

from euroid_forensics.fraud_detection.map_cache import pack_map, unpack_map
from euroid_forensics.services import AnalysisCancelled
from euroid_forensics.storage.case_repository import CaseRepository
from euroid_forensics.ui.ktp_admin import CaseReviewDialog


def test_cache_roundtrip_and_corruption():
    values = np.linspace(0, 1, 600).reshape(20, 30)
    blob, digest = pack_map(values, values.shape)
    assert np.max(np.abs(unpack_map(blob, digest, values.shape) - values)) <= 1 / 255
    with pytest.raises(ValueError):
        unpack_map(blob, "wrong", values.shape)
    with pytest.raises(ValueError):
        unpack_map(blob, digest, (10, 10))


def test_saved_maps_reopen_in_admin(qtbot, tmp_path, monkeypatch):
    repo = CaseRepository(tmp_path / "cases.sqlite3")
    photo = io.BytesIO()
    Image.new("RGB", (80, 60), "white").save(photo, format="JPEG")
    data = photo.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    fields = {
        "nik": "0000000000000000",
        "name": "TEST",
        "birth_place": "Test City",
        "birth_date": "01-01-2000",
        "gender": "Perempuan",
        "address": "Synthetic Lane",
        "province": "Test Province",
        "city": "Test City",
        "district": "Test District",
        "village": "Test Village",
        "rt": "001",
        "rw": "002",
    }
    repo.submit("test", fields, {}, data, sha)
    results = [
        {
            "model": name,
            "status": "Experimental result",
            "detail": "Test only",
            "score": 0.4,
            "source_sha256": sha,
            "checkpoint_sha256": "a" * 64,
            "localization": np.full((60, 80), 0.4),
            "confidence_map": np.full((60, 80), 0.8) if name == "TruFor" else None,
        }
        for name in ("DiffNet", "TruFor")
    ]
    monkeypatch.setattr("euroid_forensics.ui.ktp_admin.run_models", lambda *a, **kw: results)
    dialog = CaseReviewDialog(repo, "test")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None)
    dialog.tabs.setCurrentWidget(dialog.model_tab)
    dialog.model_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.model_table.rowCount() == 2)
    dialog.close()
    reopened = CaseReviewDialog(repo, "test")
    qtbot.addWidget(reopened)
    reopened.show()
    qtbot.waitUntil(lambda: reopened.worker is None)
    assert "2/2 saved maps available" in reopened.model_note.text()
    view = reopened.forensics_view
    assert reopened.model_table.item(0, 2).text() == "40.00/100"
    assert "2 of 2 models returned valid scores" in reopened.model_note.text()
    assert "Raw score gap: 0.00 points" in view.comparison_note.text()
    assert "uncalibrated" in view.risk_note.text()
    assert view.model.itemText(0) == "DiffNet"
    assert view.model.itemText(1) == "TruFor"
    reopened.model_table.cellClicked.emit(1, 0)
    assert view.model.currentData() == "TruFor"
    view.mode.setCurrentIndex(view.mode.findData("confidence"))
    assert np.all(view.viewer.asset.bgr == 204)
    assert not view.opacity.isEnabled()
    view.mode.setCurrentIndex(view.mode.findData("overlay"))
    assert view.opacity.isEnabled()
    previous = repo.load_review("test").forensics
    saved_risk = previous["models"]["risk_assessment"]
    assert saved_risk["source_sha256"] == sha
    assert saved_risk["level"] == "Inconclusive"
    assert "Risk: Inconclusive" in view.risk_note.text()

    def cancellable(*args, cancel, progress, pause, **kwargs):
        progress(15, "Running DiffNet…")
        was_paused = False
        while not cancel.is_set():
            if pause.is_set() != was_paused:
                was_paused = pause.is_set()
                progress(15, "Paused · DiffNet" if was_paused else "Running DiffNet…")
            time.sleep(0.02)
        raise AnalysisCancelled()

    monkeypatch.setattr("euroid_forensics.ui.ktp_admin.run_models", cancellable)
    reopened.tabs.setCurrentWidget(reopened.model_tab)
    reopened.model_button.click()
    qtbot.waitUntil(
        lambda: (
            reopened.pause_button.isVisible()
            and reopened.model_progress.status.text().startswith("Running")
        )
    )
    reopened.tabs.setCurrentWidget(reopened.file_tab)
    assert not reopened.model_progress.isVisible()
    assert not reopened.pause_button.isVisible()
    reopened.tabs.setCurrentWidget(reopened.model_tab)
    reopened.pause_button.click()
    qtbot.waitUntil(lambda: reopened.model_progress.status.text().startswith("Paused"))
    assert reopened.pause_button.text() == "Resume"
    reopened.pause_button.click()
    qtbot.waitUntil(lambda: reopened.model_progress.status.text().startswith("Running"))
    reopened.pause_button.click()
    qtbot.waitUntil(lambda: reopened.model_progress.status.text().startswith("Paused"))
    reopened.cancel_button.click()
    qtbot.waitUntil(lambda: reopened.worker is None)
    assert not reopened.model_controls.isVisible()
    assert reopened.model_button.isEnabled()
    assert "cancelled" in reopened.message.text()
    assert repo.load_review("test").forensics == previous

    with closing(sqlite3.connect(repo.path)) as conn, conn:
        conn.execute("UPDATE ktp_forensic_maps SET digest='bad' WHERE model='TruFor'")
    case = repo.load_review("test")
    restored = repo.restore_model_maps(case, case.forensics["models"]["results"], (60, 80))
    assert "localization" not in restored[1]
    assert "localization" in restored[0]
