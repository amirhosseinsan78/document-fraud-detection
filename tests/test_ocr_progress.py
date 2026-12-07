from threading import Event

from euroid_forensics.ui.ocr_progress import OcrProgress
from euroid_forensics.ui.worker import Worker


def test_progress_widget_tracks_monotonic_stages(qtbot):
    widget = OcrProgress()
    qtbot.addWidget(widget)
    assert widget.isHidden()
    widget.begin()
    assert not widget.isHidden()
    assert widget.bar.value() == 0
    widget.update_stage(20, "Preparing")
    assert widget.bar.value() == 20
    widget.update_stage(55, "Recognizing")
    widget.update_stage(40, "Checking")
    assert widget.bar.value() == 55
    widget.update_stage(100, "Done")
    assert widget.bar.value() == 100
    widget.finish()
    assert widget.isHidden()
    widget.begin()
    assert widget.bar.value() == 0


def test_worker_reports_progress_without_blocking_ui(qtbot):
    gate = Event()
    widget = OcrProgress()
    qtbot.addWidget(widget)
    widget.begin()

    def job(cancel, progress):
        progress(20, "Recognizing")
        if not gate.wait(3):
            raise ValueError("Test timed out")
        progress(95, "Ready")
        return "ok"

    worker = Worker(job, reports_progress=True)
    worker.progress.connect(widget.update_stage)
    worker.finished.connect(widget.finish)
    worker.start()
    try:
        qtbot.waitUntil(lambda: widget.bar.value() == 20)
        assert not widget.isHidden()
        assert widget.status.text() == "Recognizing"
    finally:
        gate.set()
        worker.wait(4000)
    qtbot.waitUntil(widget.isHidden)
    assert widget.bar.value() == 95
