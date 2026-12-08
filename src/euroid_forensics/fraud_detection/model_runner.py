"""Optional upstream model adapters. No model weights or third-party code bundled."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path, PureWindowsPath

import numpy as np
from PIL import Image

from euroid_forensics.services import check_cancelled

MODELS = ("DiffNet", "TruFor")
_RUNTIME_KEYS = frozenset(
    {
        "PYTHON",
        "ROOT",
        "WEIGHTS",
        "SHA256",
        "AUTHORIZED",
        "DEVICE",
        "INPUT_SIZE",
        "WSL_DISTRO",
        "WSL_PYTHON",
        "GPU",
    }
)


def _local_settings_path():
    root = os.environ.get("LOCALAPPDATA")
    if root:
        return Path(root) / "EuroID Forensics" / "model-runtime.json"
    return Path.home() / ".config" / "euroid-forensics" / "model-runtime.json"


def _model_settings(name):
    """Explicit environment settings take precedence over this user's local profile."""
    prefix = "EUROID_" + name.upper() + "_"
    explicit = {
        key: os.environ[prefix + key] for key in _RUNTIME_KEYS if prefix + key in os.environ
    }
    if explicit:
        return explicit
    path = _local_settings_path()
    if not path.exists():
        return {}
    try:
        if path.stat().st_size > 32768:
            raise ValueError("Runtime profile is too large.")
        profile = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(profile, dict):
            raise ValueError("Runtime profile must be an object.")
        settings = profile.get(name, {})
        if not isinstance(settings, dict) or any(
            key not in _RUNTIME_KEYS or not isinstance(value, str)
            for key, value in settings.items()
        ):
            raise ValueError("Invalid model runtime profile.")
        return settings
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(
            "Local model runtime profile is invalid; review administrator settings."
        ) from exc


def _sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _config(name):
    settings = _model_settings(name)
    values = [settings.get(key) for key in ("PYTHON", "ROOT", "WEIGHTS", "SHA256")]
    if not all(values):
        return None
    python, root, weights = (Path(value).resolve() for value in values[:3])
    if not (python.is_file() and root.is_dir() and weights.is_file()):
        raise ValueError("Configured runtime, source or weights are missing.")
    digest = values[3].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or _sha256(weights) != digest:
        raise ValueError("Checkpoint SHA-256 is missing or does not match.")
    if settings.get("AUTHORIZED") != "1":
        raise ValueError("Model and checkpoint usage rights have not been confirmed.")
    if name == "DiffNet" and weights.suffix != ".safetensors":
        raise ValueError("DiffNet requires a reviewed safetensors checkpoint.")
    return python, root, weights, digest


def _validate_map(value, shape):
    value = np.asarray(value)
    if value.shape != shape or not np.issubdtype(value.dtype, np.number):
        raise ValueError("Model output does not match original image dimensions.")
    if not np.isfinite(value).all() or np.min(value) < 0 or np.max(value) > 1:
        raise ValueError("Model returned an invalid map.")
    return value.astype(np.float32)


def _score(value):
    value = float(value)
    if not np.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Invalid model score.")
    return value


def _wsl_path(path):
    """Translate only absolute local drive paths; do not invoke a shell."""
    value = PureWindowsPath(path)
    if not value.is_absolute() or not re.fullmatch(r"[A-Za-z]:", value.drive):
        raise ValueError("WSL runtime requires an absolute local drive path.")
    return "/mnt/" + value.drive[0].lower() + "/" + "/".join(value.parts[1:])


def _diffnet(python, root, weights, source, out, shape, *, control=None):
    script = root / "training" / "infer.py"
    settings = _model_settings("DiffNet")
    size = settings.get("INPUT_SIZE", "1536")
    if size not in {"512", "768", "1536"}:
        raise ValueError("Unsupported checkpoint input size.")
    device = settings.get("DEVICE", "cuda")
    if not re.fullmatch(r"cpu|cuda(?::[0-9]+)?", device):
        raise ValueError("Invalid device.")
    command = [
        str(python),
        str(script),
        "--weights",
        str(weights),
        "--input",
        str(source),
        "--output-dir",
        str(out),
        "--input-size",
        size,
        "--device",
        device,
    ]
    distro = settings.get("WSL_DISTRO")
    if distro:
        linux_python = settings.get("WSL_PYTHON", "")
        if python.name.lower() != "wsl.exe" or not linux_python.startswith("/"):
            raise ValueError("WSL runtime requires wsl.exe and an absolute Linux interpreter path.")
        if not script.is_file():
            raise ValueError("Upstream inference entrypoint not found.")
        command = [
            str(python),
            "--distribution",
            distro,
            "--cd",
            _wsl_path(script.parent),
            "--exec",
            linux_python,
            _wsl_path(script),
            "--weights",
            _wsl_path(weights),
            "--input",
            _wsl_path(source),
            "--output-dir",
            _wsl_path(out),
            "--input-size",
            size,
            "--device",
            device,
        ]
        run = _invoke(command, script.parent, wsl=True, **({"control": control} if control else {}))
    else:
        run = _invoke(command, script.parent, **({"control": control} if control else {}))
    match = re.search(r"\bimage_prob=([0-9.]+)", run.stdout)
    if not match:
        raise ValueError("DiffNet did not report an image score.")
    with Image.open(out / "source_prob.png") as image:
        if image.mode != "L" or image.size != (shape[1], shape[0]):
            raise ValueError("Unexpected DiffNet probability image.")
        localization = _validate_map(np.asarray(image, dtype=np.float32) / 255, shape)
    return _score(match.group(1)), localization, None


def _trufor(python, root, weights, source, out, shape, *, control=None):
    script = root / "TruFor_train_test" / "test.py"
    target = out / "result.npz"
    gpu = _model_settings("TruFor").get("GPU", "0")
    if not re.fullmatch(r"-1|[0-9]+", gpu):
        raise ValueError("Invalid TruFor GPU setting.")
    command = [
        str(python),
        str(script),
        "-g",
        gpu,
        "-in",
        str(source),
        "-out",
        str(target),
        "-exp",
        "trufor_ph3",
        "TEST.MODEL_FILE",
        str(weights),
    ]
    run = _invoke(command, script.parent, **({"control": control} if control else {}))
    if not target.is_file():
        # Upstream may catch inference exceptions and exit zero without producing an archive.
        # Keep only fixed diagnostic categories; logs can contain local paths.
        log = "\n".join(getattr(run, field, "") or "" for field in ("stdout", "stderr"))
        if re.search(r"out of memory|OutOfMemoryError|CUDNN_STATUS_ALLOC_FAILED", log, re.I):
            raise ValueError(
                "TruFor inference did not produce output: GPU memory allocation failed."
            )
        if re.search(r"CUDA error|CUBLAS_STATUS_|CUDNN_STATUS_|CUDA driver error", log, re.I):
            raise ValueError(
                "TruFor inference did not produce output: CUDA backend execution failed."
            )
        if re.search(r"paging file|not enough memory|cannot allocate memory", log, re.I):
            raise ValueError(
                "TruFor inference did not produce output: host memory allocation failed."
            )
        if re.search(r"Traceback \(most recent call last\)", log):
            raise ValueError("TruFor inference did not produce output: upstream exception.")
        raise ValueError("TruFor inference did not produce the expected output archive.")
    if target.stat().st_size > 250_000_000:
        raise ValueError("Model output exceeds size limit.")
    with np.load(target, allow_pickle=False) as result:
        localization = _validate_map(result["map"], shape)
        confidence = _validate_map(result["conf"], shape)
        score = _score(result["score"].item())
    return score, localization, confidence


def _invoke(command, cwd, *, wsl=False, control=None):
    if not wsl and not Path(command[1]).is_file():
        raise ValueError("Upstream inference entrypoint not found.")
    env = dict(os.environ)
    env["TORCH_FORCE_WEIGHTS_ONLY_LOAD"] = "1"
    env.setdefault("OMP_NUM_THREADS", "4")
    env.setdefault("MKL_NUM_THREADS", "4")
    if control is not None:
        threads = control[5]
        if threads is not None:
            env["OMP_NUM_THREADS"] = env["MKL_NUM_THREADS"] = str(threads)
            if wsl:
                entries = [
                    entry
                    for entry in env.get("WSLENV", "").split(":")
                    if entry and entry.split("/")[0] not in {"OMP_NUM_THREADS", "MKL_NUM_THREADS"}
                ]
                env["WSLENV"] = ":".join([*entries, "OMP_NUM_THREADS", "MKL_NUM_THREADS"])
        return _controlled_invoke(command, cwd, env, wsl, control)
    return subprocess.run(
        command,
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=300,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _replace_control_file(source, destination):
    """Retry transient Windows sharing violations while the supervisor reads."""
    for attempt in range(25):
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 24:
                raise
            time.sleep(0.04)


def _controlled_invoke(command, cwd, env, wsl, control):
    cancel, pause, progress, stage, timeout, _threads = control
    supervisor = Path(__file__).with_name("process_supervisor.py").resolve()
    with tempfile.TemporaryDirectory(prefix="euroid-control-") as directory:
        folder = Path(directory)
        control_file = folder / "control"
        status_file = folder / "status"
        control_file.write_text("run:0", encoding="ascii")
        (folder / "timeout").write_text(
            "unlimited" if timeout is None else str(timeout), encoding="ascii"
        )
        if wsl:
            index = command.index("--exec") + 2
            wrapped = [*command[:index], _wsl_path(supervisor), _wsl_path(folder), *command[index:]]
        else:
            wrapped = [command[0], str(supervisor), str(folder), *command[1:]]
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen(
                wrapped,
                cwd=cwd,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            last_status = None
            last_command = None
            counter = 0
            cancel_started = None
            try:
                while process.poll() is None:
                    now = time.monotonic()
                    requested = (
                        "cancel" if cancel.is_set() else "pause" if pause.is_set() else "run"
                    )
                    if requested == "cancel" and cancel_started is None:
                        cancel_started = now
                    if requested != last_command or counter % 5 == 0:
                        temporary = folder / "control.next"
                        temporary.write_text(f"{requested}:{counter}", encoding="ascii")
                        _replace_control_file(temporary, control_file)
                        last_command = requested
                    try:
                        status = status_file.read_text(encoding="ascii")
                    except OSError:
                        status = None
                    if status != last_status and requested != "cancel" and progress:
                        if status == "paused":
                            progress(0, f"Paused · {stage}")
                        elif status == "running":
                            progress(0, f"Running {stage}…")
                        last_status = status
                    if cancel_started is not None and now - cancel_started > 35:
                        raise ValueError("Model supervisor did not acknowledge cancellation.")
                    time.sleep(0.2)
                    counter += 1
                check_cancelled(cancel)
                if process.returncode == 124:
                    raise ValueError(f"Model exceeded {timeout} seconds of active processing.")
                if process.returncode:
                    raise ValueError(f"Model process failed (exit code {process.returncode}).")
                log.seek(0)
                return subprocess.CompletedProcess(
                    command, 0, stdout=log.read().decode("utf-8", errors="replace")
                )
            finally:
                if process.poll() is None:
                    # Stop lease renewal and request cancellation before closing the WSL launcher.
                    try:
                        temporary = folder / "control.next"
                        temporary.write_text("cancel:final", encoding="ascii")
                        _replace_control_file(temporary, control_file)
                        process.wait(timeout=30)
                    except (OSError, subprocess.TimeoutExpired):
                        process.kill()
                        process.wait()


def _pause_between_models(cancel, pause, progress, stage):
    if pause is None:
        return
    while pause.is_set():
        check_cancelled(cancel)
        if progress:
            progress(0, f"Paused · {stage}")
        cancel.wait(0.2)
    check_cancelled(cancel)


def run_models(
    data,
    expected_sha256,
    *,
    cancel=None,
    progress=None,
    pause=None,
    active_timeout=300,
    cpu_threads=None,
):
    """Run explicitly configured local models on original file bytes.

    Maps stay in process memory. Scores are uncalibrated model observations.
    Explicit active_timeout=None requires supervised execution and preserves cancellation.
    """
    if active_timeout is not None and (
        type(active_timeout) is not int or not 1 <= active_timeout <= 1800
    ):
        raise ValueError("Active timeout must be between 1 and 1800 seconds.")
    if cpu_threads is not None and (
        type(cpu_threads) is not int or not 1 <= cpu_threads <= (os.cpu_count() or 1)
    ):
        raise ValueError("Invalid CPU thread budget.")
    if pause is None and (active_timeout != 300 or cpu_threads is not None):
        raise ValueError("Custom active timeout requires supervised execution.")
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ValueError("Original file integrity check failed.")
    with Image.open(io.BytesIO(data)) as image:
        if image.format not in {"JPEG", "PNG"} or image.width * image.height > 24_000_000:
            raise ValueError("Unsupported image format or dimensions.")
        if image.getexif().get(274, 1) != 1:
            raise ValueError("Nonstandard EXIF orientation requires independent review.")
        shape = (image.height, image.width)
        extension = ".jpg" if image.format == "JPEG" else ".png"
    results = []
    for index, name in enumerate(MODELS):
        if cancel is not None and cancel.is_set():
            break
        _pause_between_models(cancel, pause, progress, name)
        if progress:
            progress(10 + index * 45, f"Checking {name} runtime…")
        started = time.monotonic()
        try:
            cfg = _config(name)
            if cfg is None:
                results.append(
                    {
                        "model": name,
                        "status": "Not configured",
                        "detail": "Install an authorized runtime and verified checkpoint.",
                    }
                )
                continue
            python, root, weights, digest = cfg
            if progress:
                progress(15 + index * 45, f"Running {name}…")
            with tempfile.TemporaryDirectory(prefix="euroid-model-") as directory:
                temp = Path(directory)
                source = temp / ("source" + extension)
                source.write_bytes(data)
                out = temp / "out"
                out.mkdir()
                runner = _diffnet if name == "DiffNet" else _trufor
                control = (
                    (cancel, pause, progress, name, active_timeout, cpu_threads)
                    if pause is not None
                    else None
                )
                score, localization, confidence = runner(
                    python,
                    root,
                    weights,
                    source,
                    out,
                    shape,
                    **({"control": control} if control else {}),
                )
            results.append(
                {
                    "model": name,
                    "status": "Experimental result",
                    "detail": "Uncalibrated model output; not an authenticity decision.",
                    "score": score,
                    "localization": localization,
                    "confidence_map": confidence,
                    "checkpoint_sha256": digest,
                    "source_sha256": expected_sha256,
                    "elapsed_seconds": round(time.monotonic() - started, 2),
                }
            )
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            # Never include subprocess logs or personal file contents in the UI.
            detail = (
                str(exc)
                if isinstance(exc, ValueError)
                else "Runtime or output error; inspect authorized deployment logs."
            )
            if isinstance(exc, OSError):
                detail = f"Local runtime I/O error ({type(exc).__name__}; errno={exc.errno}; winerror={getattr(exc, 'winerror', None)})."
            results.append(
                {
                    "model": name,
                    "status": "Not completed",
                    "detail": detail,
                    "elapsed_seconds": round(time.monotonic() - started, 2),
                }
            )
    _pause_between_models(cancel, pause, progress, "Finalizing")
    if progress:
        progress(95, "Model review results ready.")
    return results
