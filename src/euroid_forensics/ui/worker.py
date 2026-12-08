"""Qt worker for the desktop application's bounded operations."""

from threading import Event

from PySide6.QtCore import QThread, Signal

from euroid_forensics.services import AnalysisCancelled, check_cancelled


class Worker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)
    progress = Signal(int, str)

    def __init__(self, job, parent=None, *, reports_progress=False, reports_control=False):
        super().__init__(parent)
        self.cancel_event = Event()
        self.pause_event = Event()
        self.reports_control = reports_control
        self.job = job
        self.reports_progress = reports_progress

    def run(self):
        try:
            check_cancelled(self.cancel_event)
            if self.reports_control:
                result = self.job(self.cancel_event, self.progress.emit, self.pause_event)
            elif self.reports_progress:
                result = self.job(self.cancel_event, self.progress.emit)
            else:
                result = self.job(self.cancel_event)
            check_cancelled(self.cancel_event)
            self.succeeded.emit(result)
        except AnalysisCancelled:
            pass
        except (ValueError, OSError) as exc:
            self.failed.emit(
                str(exc)
                if isinstance(exc, ValueError)
                else "Could not read the image. Check file access and try again."
            )
        except Exception:
            self.failed.emit("Processing failed. Try a different image or a smaller file.")
