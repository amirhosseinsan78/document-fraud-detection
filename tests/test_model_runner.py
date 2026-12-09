import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from euroid_forensics.fraud_detection import model_runner as models


@pytest.fixture(autouse=True)
def isolated_runtime_profile(monkeypatch, tmp_path):
    for name in models.MODELS:
        for key in models._RUNTIME_KEYS:
            monkeypatch.delenv("EUROID_" + name.upper() + "_" + key, raising=False)
    monkeypatch.setattr(models, "_local_settings_path", lambda: tmp_path / "runtime.json")


def _photo():
    stream = io.BytesIO()
    Image.new("RGB", (64, 48), "blue").save(stream, format="JPEG")
    return stream.getvalue()


def test_missing_runtime_is_not_a_negative_detection(monkeypatch):
    for name in models.MODELS:
        monkeypatch.delenv("EUROID_" + name.upper() + "_PYTHON", raising=False)
    data = _photo()
    results = models.run_models(data, hashlib.sha256(data).hexdigest())
    assert [r["status"] for r in results] == ["Not configured", "Not configured"]
    assert all("score" not in r for r in results)


def test_config_requires_checkpoint_integrity_and_permission(tmp_path, monkeypatch):
    python = tmp_path / "python"
    python.touch()
    weights = tmp_path / "test.safetensors"
    weights.write_bytes(b"synthetic checkpoint placeholder")
    for key, value in {
        "PYTHON": python,
        "ROOT": tmp_path,
        "WEIGHTS": weights,
        "SHA256": hashlib.sha256(weights.read_bytes()).hexdigest(),
    }.items():
        monkeypatch.setenv("EUROID_DIFFNET_" + key, str(value))
    monkeypatch.delenv("EUROID_DIFFNET_AUTHORIZED", raising=False)
    with pytest.raises(ValueError, match="usage rights"):
        models._config("DiffNet")
    monkeypatch.setenv("EUROID_DIFFNET_AUTHORIZED", "1")
    assert models._config("DiffNet")[2] == weights
    weights.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        models._config("DiffNet")


def test_upstream_output_contracts_without_real_model(tmp_path, monkeypatch):
    data = _photo()
    digest = hashlib.sha256(data).hexdigest()
    configured = (Path("python"), tmp_path, Path("test.safetensors"), "a" * 64)
    monkeypatch.setattr(models, "_config", lambda _: configured)
    seen = []

    def invoke(command, cwd):
        if "--output-dir" in command:
            src = Path(command[command.index("--input") + 1])
            out = Path(command[command.index("--output-dir") + 1])
            Image.new("L", (64, 48), 128).save(out / "source_prob.png")
            result = SimpleNamespace(stdout="image_prob=0.5000")
        else:
            src = Path(command[command.index("-in") + 1])
            target = Path(command[command.index("-out") + 1])
            np.savez(target, map=np.full((48, 64), 0.25), conf=np.full((48, 64), 0.75), score=0.3)
            result = SimpleNamespace(stdout="")
        assert src.read_bytes() == data
        seen.append(src)
        return result

    monkeypatch.setattr(models, "_invoke", invoke)
    results = models.run_models(data, digest)
    assert [r["status"] for r in results] == ["Experimental result", "Experimental result"]
    assert results[0]["score"] == 0.5
    assert results[1]["score"] == 0.3
    assert results[0]["localization"].shape == (48, 64)
    assert results[1]["confidence_map"].shape == (48, 64)
    assert all(not path.exists() for path in seen)
    assert all(r["source_sha256"] == digest for r in results)


def test_bad_outputs_and_changed_input_fail_closed():
    for bad in (np.ones((3, 4)), np.full((48, 64), np.nan), np.full((48, 64), 2)):
        with pytest.raises(ValueError):
            models._validate_map(bad, (48, 64))
    with pytest.raises(ValueError, match="integrity"):
        models.run_models(_photo(), "0" * 64)


def test_wsl_path_only_accepts_local_absolute_drive_paths():
    assert (
        models._wsl_path(r"D:\euroid-models\DiffNet\training")
        == "/mnt/d/euroid-models/DiffNet/training"
    )
    with pytest.raises(ValueError):
        models._wsl_path("relative/path")
    with pytest.raises(ValueError):
        models._wsl_path(r"\\server\share\image.jpg")


def test_local_profile_loads_without_environment_and_explicit_settings_win(tmp_path, monkeypatch):
    python = tmp_path / "python.exe"
    python.touch()
    weights = tmp_path / "checkpoint.pth.tar"
    weights.write_bytes(b"synthetic")
    settings = {
        "PYTHON": str(python),
        "ROOT": str(tmp_path),
        "WEIGHTS": str(weights),
        "SHA256": hashlib.sha256(weights.read_bytes()).hexdigest(),
        "AUTHORIZED": "1",
        "GPU": "-1",
    }
    models._local_settings_path().write_text(json.dumps({"TruFor": settings}), encoding="utf-8")
    assert models._config("TruFor")[2] == weights
    assert models._model_settings("TruFor")["GPU"] == "-1"
    assert models._config("DiffNet") is None
    monkeypatch.setenv("EUROID_TRUFOR_PYTHON", str(python))
    assert models._config("TruFor") is None


def test_invalid_local_profile_fails_closed():
    models._local_settings_path().write_text('{"TruFor":{"AUTHORIZED":true}}', encoding="utf-8")
    with pytest.raises(ValueError, match="profile is invalid"):
        models._config("TruFor")


def test_custom_timeout_requires_supervised_execution():
    data = _photo()
    digest = hashlib.sha256(data).hexdigest()
    for timeout in (0, 1801, True, 1.5):
        with pytest.raises(ValueError, match="Active timeout"):
            models.run_models(data, digest, active_timeout=timeout)
    with pytest.raises(ValueError, match="supervised"):
        models.run_models(data, digest, active_timeout=1200)


def test_control_file_sharing_violation_retries(tmp_path, monkeypatch):
    source = tmp_path / "control.next"
    destination = tmp_path / "control"
    source.write_text("run:1")
    destination.write_text("run:0")
    real_replace = models.os.replace
    calls = []

    def transient_replace(src, dst):
        calls.append(1)
        if len(calls) <= 2:
            exc = PermissionError("synthetic sharing violation")
            exc.winerror = 32
            raise exc
        real_replace(src, dst)

    monkeypatch.setattr(models.os, "replace", transient_replace)
    models._replace_control_file(source, destination)
    assert len(calls) == 3
    assert destination.read_text() == "run:1"


def test_control_file_does_not_hide_unrelated_permission_error(tmp_path, monkeypatch):
    def fail(src, dst):
        raise PermissionError("synthetic permanent failure")

    monkeypatch.setattr(models.os, "replace", fail)
    with pytest.raises(PermissionError):
        models._replace_control_file(tmp_path / "a", tmp_path / "b")


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        ("", "CUDA out of memory. Private local path", "GPU memory allocation failed"),
        (
            "Traceback (most recent call last)\nRuntimeError: CUDA error: synthetic",
            "",
            "CUDA backend execution failed",
        ),
        ("", "RuntimeError: CUBLAS_STATUS_EXECUTION_FAILED", "CUDA backend execution failed"),
        ("", "OSError: The paging file is too small", "host memory allocation failed"),
        ("Traceback (most recent call last)", "", "upstream exception"),
        ("", "", "expected output archive"),
    ],
)
def test_trufor_exit_zero_without_output_reports_fixed_reason(
    monkeypatch, tmp_path, stdout, stderr, expected
):
    data = _photo()
    monkeypatch.setattr(models, "MODELS", ("TruFor",))
    monkeypatch.setattr(
        models, "_config", lambda _: (Path("python"), tmp_path, Path("weights"), "a" * 64)
    )
    monkeypatch.setattr(
        models, "_invoke", lambda *a, **kw: SimpleNamespace(stdout=stdout, stderr=stderr)
    )
    (result,) = models.run_models(data, hashlib.sha256(data).hexdigest())
    assert result["status"] == "Not completed"
    assert expected in result["detail"]
    assert "Private local path" not in result["detail"]
    assert "score" not in result


def test_explicit_unlimited_requires_supervision(monkeypatch):
    from threading import Event

    data = _photo()
    digest = hashlib.sha256(data).hexdigest()
    with pytest.raises(ValueError, match="supervised"):
        models.run_models(data, digest, active_timeout=None)
    monkeypatch.setattr(models, "_config", lambda _: None)
    results = models.run_models(data, digest, cancel=Event(), pause=Event(), active_timeout=None)
    assert all(r["status"] == "Not configured" for r in results)


def test_unlimited_supervisor_preserves_manual_cancel(tmp_path, monkeypatch):
    import sys

    from euroid_forensics.fraud_detection import process_supervisor as supervisor

    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace())
    (tmp_path / "timeout").write_text("unlimited")
    (tmp_path / "control").write_text("cancel:0")
    assert supervisor.supervise(tmp_path, [sys.executable, "-c", "raise RuntimeError()"]) == 125

@pytest.mark.parametrize("command", ["", "resume:1", "run", "run:", "run:-1", "pause:x", "run:1:2"])
def test_supervisor_rejects_malformed_initial_control(tmp_path, monkeypatch, command):
    import sys

    from euroid_forensics.fraud_detection import process_supervisor as supervisor

    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace())
    (tmp_path / "control").write_text(command, encoding="ascii")

    def unexpected_start(*args, **kwargs):
        pytest.fail("Malformed commands must not launch a child process.")

    monkeypatch.setattr(supervisor.subprocess, "Popen", unexpected_start)
    assert supervisor.supervise(tmp_path, []) == 125


@pytest.mark.parametrize("command", ["run:0", "pause:2", "cancel:42"])
def test_supervisor_accepts_known_control_actions(command):
    from euroid_forensics.fraud_detection import process_supervisor as supervisor

    assert supervisor._control_action(command) == command.split(":")[0]


def test_supervisor_stops_on_malformed_runtime_control(tmp_path, monkeypatch):
    import sys

    from euroid_forensics.fraud_detection import process_supervisor as supervisor

    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace())
    control = tmp_path / "control"
    control.write_text("run:0", encoding="ascii")
    (tmp_path / "timeout").write_text("unlimited", encoding="ascii")
    stopped = []

    def start(*args, **kwargs):
        control.write_text("invalid:1", encoding="ascii")
        return SimpleNamespace(poll=lambda: 125 if stopped else None)

    monkeypatch.setattr(supervisor.subprocess, "Popen", start)
    monkeypatch.setattr(supervisor, "_kill", lambda child: stopped.append(child))
    assert supervisor.supervise(tmp_path, []) == 125
    assert len(stopped) == 1
