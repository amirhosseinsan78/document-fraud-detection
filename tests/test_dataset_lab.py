import csv
from threading import Event

import pytest
from PIL import Image

from euroid_forensics.fraud_detection.dataset_lab import benchmark, read_manifest
from euroid_forensics.services import AnalysisCancelled
from euroid_forensics.ui.dataset_lab import DatasetLab


def samples(tmp_path):
    for name, color in (("a.png", "white"), ("b.png", "black")):
        Image.new("RGB", (32, 32), color).save(tmp_path / name)
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("path,group,label\na.png,a,0\nb.png,b,1\n", encoding="utf-8")
    return manifest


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


def test_lab_ui_requires_confirmation_and_shows_report(qtbot, tmp_path, monkeypatch):
    manifest = samples(tmp_path)
    dialog = DatasetLab()
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.run_button.isEnabled()
    dialog.root.setText(str(tmp_path))
    dialog.manifest.setText(str(manifest))
    dialog.output.setText(str(tmp_path / "scores.csv"))
    monkeypatch.setattr(
        "euroid_forensics.ui.dataset_lab.benchmark",
        lambda *a: {
            "complete": 2,
            "attempted": 2,
            "models": {"DiffNet": {"coverage": 2, "auc": 0.8, "unaltered": 1, "altered": 1}},
        },
    )
    dialog.confirm.setChecked(True)
    dialog.run_button.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "0.8000" in dialog.results.toPlainText()
    assert dialog.run_button.isEnabled()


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
    with output.open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert all(row["DiffNet_status"] == "Timeout" for row in rows)
    assert all(row["TruFor_status"] == "Model process failed (exit code 1)." for row in rows)
    assert all(row["DiffNet_seconds"] == "1201.2" for row in rows)
    assert all(row["DiffNet"] == row["TruFor"] == "" for row in rows)
