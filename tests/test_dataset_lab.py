import builtins
import csv
from functools import partial
from io import BytesIO
from threading import Event

import pytest
from PIL import Image
from PySide6.QtWidgets import QFileDialog, QPushButton

from euroid_forensics.fraud_detection.dataset_lab import benchmark, read_manifest
from euroid_forensics.services import AnalysisCancelled
from euroid_forensics.ui.dataset_lab import DatasetLab
from euroid_forensics.ui.main_window import MainWindow


def samples(tmp_path):
    for name, color in (("a.png", "white"), ("b.png", "black")):
        Image.new("RGB", (32, 32), color).save(tmp_path / name)
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("path,group,label\na.png,a,0\nb.png,b,1\n", encoding="utf-8")
    return manifest


@pytest.fixture
def without_calibration(monkeypatch):
    original_import = builtins.__import__

    def import_without_sklearn(name, *args, **kwargs):
        if name == "sklearn" or name.startswith("sklearn."):
            raise ModuleNotFoundError("No module named 'sklearn'", name="sklearn")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_sklearn)


@pytest.fixture
def open_lab(qtbot, tmp_path, monkeypatch):
    def open_from_header(manifest, output):
        dialogs = []

        def show_dialog(dialog):
            qtbot.addWidget(dialog)
            dialog.show()
            dialogs.append(dialog)

        monkeypatch.setattr(DatasetLab, "exec", show_dialog)
        window = MainWindow(tmp_path / "reports.sqlite3")
        qtbot.addWidget(window)
        window.show()
        window.dataset_button.click()
        (dialog,) = dialogs
        dialog.root.setText(str(tmp_path))
        dialog.manifest.setText(str(manifest))
        dialog.output.setText(str(output))
        return dialog

    return open_from_header


def test_benchmark_requires_calibration_before_writing(tmp_path, without_calibration):
    records = read_manifest(tmp_path, samples(tmp_path))
    output = tmp_path / "scores.csv"

    def unexpected_work(*args, **kwargs):
        pytest.fail("Benchmark started without calibration")

    with pytest.raises(ValueError, match=r'uv pip install .*"\.\[calibration\]"'):
        benchmark(records, output, Event(), unexpected_work, Event(), runner=unexpected_work)
    assert not output.exists()


def test_lab_shows_install_hint_before_creating_worker(tmp_path, without_calibration, open_lab):
    output = tmp_path / "scores.csv"
    dialog = open_lab(samples(tmp_path), output)
    dialog.confirm.setChecked(True)
    dialog.run_button.click()

    install_command = 'uv pip install --python .venv/Scripts/python.exe -e ".[calibration]"'
    assert install_command in dialog.status.text()
    assert dialog.worker is None
    assert dialog.run_button.isEnabled()
    assert not output.exists()


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("path,group,label\na.png\nb.png,b,1\n", "line 2"),
        ("path,group,label\na.png,a,0,extra\nb.png,b,1\n", "line 2"),
        ("path,group,label,label\na.png,a,0,0\nb.png,b,1,1\n", "must be unique"),
    ],
)
def test_manifest_reports_malformed_rows_before_benchmark(tmp_path, contents, message):
    manifest = samples(tmp_path)
    manifest.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        read_manifest(tmp_path, manifest)


def test_lab_explains_truncated_manifest_before_creating_worker(tmp_path, open_lab):
    manifest = samples(tmp_path)
    manifest.write_text("path,group,label\na.png\nb.png,b,1\n", encoding="utf-8")
    output = tmp_path / "scores.csv"
    dialog = open_lab(manifest, output)
    dialog.confirm.setChecked(True)
    dialog.run_button.click()
    assert "line 2" in dialog.status.text()
    assert dialog.worker is None
    assert not output.exists()


def test_manifest_and_batch_synthetic(tmp_path):
    manifest = samples(tmp_path)
    records = read_manifest(tmp_path, manifest)

    def runner(data, digest, **kwargs):
        return [
            {
                "model": name,
                "score": 0.5,
                "status": "Experimental result",
                "source_sha256": digest,
                "checkpoint_sha256": "a" * 64,
            }
            for name in ("DiffNet", "TruFor")
        ]

    output = tmp_path / "scores.csv"
    report = benchmark(records, output, Event(), lambda *a: None, Event(), runner=runner)
    assert report["complete"] == 2
    assert report["models"]["TruFor"]["auc"] == 0.5
    assert report["models"]["TruFor"]["unscored"] == 0
    rows = list(csv.DictReader(output.open(encoding="utf-8")))
    assert all(r["scope"] == "FantasyID research" for r in rows)
    assert "path" not in rows[0] and "group" not in rows[0]
    with pytest.raises(FileExistsError):
        benchmark(records, output, Event(), lambda *a: None, Event(), runner=runner)


def test_reject_duplicate_group_and_escape(tmp_path):
    manifest = samples(tmp_path)
    manifest.write_text("path,group,label\na.png,a,0\nb.png,a,1\n")
    with pytest.raises(ValueError, match="independent"):
        read_manifest(tmp_path, manifest)
    manifest.write_text("path,group,label\na.png,a,0\n../b.png,b,1\n")
    with pytest.raises(ValueError, match="relative"):
        read_manifest(tmp_path, manifest)


def test_cancel_keeps_completed_rows(tmp_path):
    records = read_manifest(tmp_path, samples(tmp_path))
    cancel = Event()
    calls = []

    def runner(data, digest, **kwargs):
        calls.append(digest)
        if len(calls) == 2:
            cancel.set()
        return []

    output = tmp_path / "partial.csv"
    with pytest.raises(AnalysisCancelled):
        benchmark(records, output, cancel, lambda *a: None, Event(), runner=runner)
    assert len(list(csv.DictReader(output.open(encoding="utf-8")))) == 1


def test_lab_ui_requires_confirmation_and_shows_report(qtbot, tmp_path, monkeypatch, open_lab):
    manifest = samples(tmp_path)
    Image.new("RGB", (32, 32), "gray").save(tmp_path / "c.png")
    with manifest.open("a", encoding="utf-8") as stream:
        stream.write("c.png,c,1\n")
    output = tmp_path / "scores.csv"

    def runner(data, digest, **kwargs):
        with Image.open(BytesIO(data)) as image:
            pixel = image.getpixel((0, 0))
        if pixel == (128, 128, 128):
            return []
        white = pixel == (255, 255, 255)
        result = {
            "score": 0.1 if white else 0.9,
            "status": "Experimental result",
            "source_sha256": digest,
            "checkpoint_sha256": "a" * 64,
        }
        engines = ("DiffNet", "TruFor") if white else ("DiffNet",)
        return [{"model": name, **result} for name in engines]

    monkeypatch.setattr(
        "euroid_forensics.ui.dataset_lab.benchmark", partial(benchmark, runner=runner)
    )
    dialog = open_lab(manifest, output)
    assert not dialog.run_button.isEnabled()
    dialog.confirm.setChecked(True)
    dialog.run_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    summary = dialog.results.toPlainText()
    assert "Completed both engines: 1/3" in summary
    assert "DiffNet: 2/3 scored · 1 unscored · ROC-AUC 1.0000" in summary
    assert "TruFor: 1/3 scored · 2 unscored · ROC-AUC Unavailable" in summary
    assert "ranking across labeled samples with scores" in summary
    assert "does not give an authenticity percentage" in summary
    assert dialog.run_button.isEnabled()
    assert output.exists()


@pytest.mark.parametrize(
    ("outcome", "expected_status"),
    [
        ("success", "Benchmark completed."),
        ("failure", "Synthetic benchmark failed."),
        ("cancel", "Cancelled."),
    ],
)
def test_lab_locks_browse_paths_during_benchmark(
    qtbot, tmp_path, monkeypatch, open_lab, outcome, expected_status
):
    manifest = samples(tmp_path)
    output = tmp_path / "scores.csv"
    replacement = tmp_path / "replacement.csv"
    selection = output
    started = Event()
    finish = Event()
    worker_outputs = []

    def slow_benchmark(records, path, cancel, progress, pause):
        worker_outputs.append(path)
        started.set()
        if not finish.wait(timeout=10):
            raise RuntimeError("Test did not release the benchmark.")
        if outcome == "failure":
            raise ValueError(expected_status)
        return {"attempted": len(records), "complete": 0, "models": {}}

    monkeypatch.setattr("euroid_forensics.ui.dataset_lab.benchmark", slow_benchmark)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path / "other"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(replacement), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(selection), ""))

    dialog = open_lab(manifest, tmp_path / "initial.csv")
    buttons = [button for button in dialog.findChildren(QPushButton) if button.text() == "Browse…"]
    assert len(buttons) == 3
    assert all(button.isEnabled() for button in buttons)
    buttons[-1].click()
    assert dialog.output.text() == str(output)
    dialog.confirm.setChecked(True)
    dialog.run_button.click()

    try:
        qtbot.waitUntil(started.is_set, timeout=5000)
        selection = replacement
        for button in buttons:
            button.click()
        assert worker_outputs == [output]
        assert dialog.output.text() == str(output)
        assert dialog.root.text() == str(tmp_path)
        assert dialog.manifest.text() == str(manifest)
        assert all(not button.isEnabled() for button in buttons)
        assert not dialog.mode.isEnabled()
        assert dialog.pause_button.isEnabled()
        dialog.pause_button.click()
        assert dialog.pause_button.text() == "Resume"
        assert all(not button.isEnabled() for button in buttons)
        dialog.pause_button.click()
        assert dialog.pause_button.text() == "Pause"
        if outcome == "cancel":
            dialog.cancel_button.click()
            assert all(not button.isEnabled() for button in buttons)
    finally:
        finish.set()
        qtbot.waitUntil(lambda: dialog.worker is None, timeout=5000)

    assert expected_status in dialog.status.text()
    assert dialog.mode.isEnabled()
    assert not dialog.pause_button.isEnabled()
    assert all(button.isEnabled() for button in buttons)
    buttons[-1].click()
    assert dialog.output.text() == str(replacement)


def test_benchmark_preserves_failure_diagnostics(tmp_path):
    records = read_manifest(tmp_path, samples(tmp_path))

    def runner(data, digest, **kwargs):
        assert kwargs["active_timeout"] == 1200
        return [
            {
                "model": "DiffNet",
                "status": "Not completed",
                "detail": "Model exceeded 1200 seconds of active processing.",
                "elapsed_seconds": 1201.2,
            },
            {
                "model": "TruFor",
                "status": "Not completed",
                "detail": "Model process failed (exit code 1).",
                "elapsed_seconds": 7.2,
            },
        ]

    output = tmp_path / "diagnostics.csv"
    report = benchmark(records, output, Event(), lambda *a: None, Event(), runner=runner)
    assert report["complete"] == 0
    assert all(row["unscored"] == 2 and row["auc"] is None for row in report["models"].values())
    with output.open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert all(row["DiffNet_status"] == "Timeout" for row in rows)
    assert all(row["TruFor_status"] == "Model process failed (exit code 1)." for row in rows)
    assert all(row["DiffNet_seconds"] == "1201.2" for row in rows)
    assert all(row["DiffNet"] == row["TruFor"] == "" for row in rows)
