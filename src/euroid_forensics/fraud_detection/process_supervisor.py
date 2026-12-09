"""Run an upstream model in its own OS, with pause/cancel and a parent lease.

Executed as a standalone script by the model interpreter (including inside WSL).
Only a private, per-run directory is used for the control channel.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def atomic_text(path, value):
    temp = path.with_suffix(".next")
    temp.write_text(value, encoding="ascii")
    for attempt in range(25):
        try:
            os.replace(temp, path)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 24:
                raise
            time.sleep(0.04)


def _tree(process):
    import psutil

    root = psutil.Process(process.pid)
    return root, root.children(recursive=True)


def _pause(process, paused):
    if os.name != "nt":
        os.killpg(process.pid, signal.SIGSTOP if paused else signal.SIGCONT)
        return
    import psutil

    root, children = _tree(process)
    # Suspend the root first, so it cannot create further workers.
    targets = [root, *children] if paused else [*children, root]
    for target in targets:
        try:
            if paused:
                target.suspend()
            else:
                target.resume()
        except psutil.NoSuchProcess:
            pass


def _kill(process):
    if os.name != "nt":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        import psutil

        try:
            root, children = _tree(process)
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
            root.kill()
        except psutil.NoSuchProcess:
            pass
    process.wait(timeout=10)


def _control_action(value):
    action, separator, sequence = value.partition(":")
    if (
        not separator
        or action not in {"run", "pause", "cancel"}
        or not sequence
        or not sequence.isascii()
        or not sequence.isdecimal()
    ):
        return None
    return action


def supervise(folder, args):
    if os.name == "nt":
        import psutil  # noqa: F401 -- fail before starting if unavailable

    folder = Path(folder)
    control = folder / "control"
    status = folder / "status"
    timeout_file = folder / "timeout"
    timeout_value = timeout_file.read_text(encoding="ascii") if timeout_file.is_file() else "300"
    timeout = None if timeout_value == "unlimited" else int(timeout_value)
    if timeout is not None and not 1 <= timeout <= 1800:
        raise ValueError("Invalid active timeout.")
    last = control.read_text(encoding="ascii")
    if _control_action(last) not in {"run", "pause"}:
        return 125
    process = subprocess.Popen([sys.executable, *args], start_new_session=os.name != "nt")
    paused = False
    last_tick = last_update = time.monotonic()
    active = 0.0
    try:
        atomic_text(status, "running")
        while process.poll() is None:
            now = time.monotonic()
            if not paused:
                active += now - last_tick
            last_tick = now
            try:
                command = control.read_text(encoding="ascii")
            except OSError:
                command = last
            if command != last:
                last_update = now
                last = command
            requested = _control_action(last)
            if requested in {None, "cancel"} or now - last_update > 20:
                _kill(process)
                return 125
            if timeout is not None and active >= timeout:
                _kill(process)
                return 124
            if (requested == "pause") != paused:
                _pause(process, requested == "pause")
                paused = requested == "pause"
                atomic_text(status, "paused" if paused else "running")
            time.sleep(0.15)
        return process.returncode
    finally:
        if process.poll() is None:
            _kill(process)


if __name__ == "__main__":
    sys.exit(supervise(sys.argv[1], sys.argv[2:]))
