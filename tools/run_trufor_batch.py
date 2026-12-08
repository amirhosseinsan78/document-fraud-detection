"""Resumable local research batch; does not enable an operational profile."""

import argparse
import ctypes
import hashlib
import json
import msvcrt
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Event

from euroid_forensics.fraud_detection import model_runner as models
from euroid_forensics.fraud_detection.dataset_lab import MAX_BYTES, _valid_result, read_manifest

ENGINE = "TruFor"


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def save_json(path, value):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, allow_nan=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    models._replace_control_file(tmp, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("pilot", type=Path)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--passes", type=int, default=3, choices=range(1, 4))
    args = parser.parse_args()
    root = args.dataset.resolve(strict=True)
    base = args.pilot.resolve(strict=True)
    runtime = args.runtime.resolve(strict=True)
    out = base / "trufor-gpu-batch-v1"
    repository = Path(__file__).resolve().parents[1]
    if base.is_relative_to(repository) or root.is_relative_to(repository):
        raise ValueError("Keep research data and outputs outside the repository.")
    settings = models._model_settings(ENGINE)
    settings.update(PYTHON=str(runtime), GPU="0")
    for k, v in settings.items():
        os.environ["EUROID_TRUFOR_" + k] = v
    config = models._config(ENGINE)
    if config is None:
        raise ValueError("Configure an authorized TruFor checkpoint before running.")
    _, upstream, _, checkpoint = config
    files = [("development", base / "train-manifest.csv"), ("heldout", base / "test-manifest.csv")]
    records, groups, digests = [], set(), set()
    for split, manifest in files:
        for path, group, label in read_manifest(root, manifest):
            if path.stat().st_size > MAX_BYTES:
                raise ValueError("Image exceeds maximum file size")
            digest = fingerprint(path.read_bytes())
            if group in groups or digest in digests:
                raise ValueError("Dataset overlap")
            groups.add(group)
            digests.add(digest)
            records.append((split, path, group, label, digest))
    if len(records) != 200:
        raise ValueError("Expected exactly 200 selected research samples")
    for split, _ in files:
        if [sum(s == split and y == label for s, _, _, y, _ in records) for label in (0, 1)] != [
            50,
            50,
        ]:
            raise ValueError("Each partition must contain 50 images per class.")
    meta = {
        "scope": "FantasyID research",
        "engine": ENGINE,
        "checkpoint_sha256": checkpoint,
        "runtime": str(runtime),
        "torch": subprocess.check_output(
            [
                str(runtime),
                "-c",
                "import torch; assert torch.cuda.is_available(); print(torch.__version__)",
            ],
            text=True,
        ).strip(),
        "driver": subprocess.check_output(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"], text=True
        ).strip(),
        "gpu": "0",
        "cpu_threads": 8,
        "input": "original bytes, upstream default precision",
        "upstream_entry_sha256": fingerprint((upstream / "TruFor_train_test/test.py").read_bytes()),
        "manifests": {s: fingerprint(p.read_bytes()) for s, p in files},
    }
    print(
        "Preflight: 200 distinct source-card groups and image digests; 100 per class; CUDA available.",
        flush=True,
    )
    if args.preflight:
        return
    out.mkdir(exist_ok=True)
    scratch = base / "scratch"
    scratch.mkdir(exist_ok=True)
    tempfile.tempdir = str(scratch)
    os.environ["TEMP"] = os.environ["TMP"] = str(scratch)
    with (base / "gpu-batch.lock").open("a+b") as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        metadata = out / "run.json"
        if metadata.exists():
            if json.loads(metadata.read_text(encoding="utf-8")) != meta:
                raise ValueError("Runtime or manifest changed; use a new output directory.")
        else:
            save_json(metadata, meta)
        models.MODELS = (ENGINE,)
        history = out / "attempts.jsonl"

        def log_attempt(row):
            with history.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, allow_nan=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

        def identity_for(record):
            split, _, group, label, digest = record
            return {
                "split": split,
                "group_sha256": group,
                "source_sha256": digest,
                "label": label,
                "model": ENGINE,
                "checkpoint_sha256": checkpoint,
                "scope": meta["scope"],
            }

        def existing_for(record):
            target = out / (record[2] + ".json")
            if not target.exists():
                return None
            row = json.loads(target.read_text(encoding="utf-8"))
            if any(row.get(k) != val for k, val in identity_for(record).items()):
                raise ValueError("Existing result identity mismatch.")
            return row

        def count_valid():
            return sum(
                bool(_valid_result(row, rec[4]))
                for rec in records
                if (row := existing_for(rec)) is not None
            )

        for pass_number in range(1, args.passes + 1):
            done = count_valid()
            if done == len(records):
                break
            print(f"Pass {pass_number}/{args.passes}, valid={done}/200", flush=True)
            consecutive = 0
            for index, record in enumerate(records, 1):
                split, path, group, label, digest = record
                target = out / (group + ".json")
                existing = existing_for(record)
                if existing is not None and _valid_result(existing, digest):
                    continue
                if (out / "STOP").exists():
                    print("Stopped by request; completed results retained.", flush=True)
                    return
                if shutil.disk_usage(scratch).free < 2_000_000_000:
                    raise RuntimeError("Insufficient scratch disk space; safe stop.")
                data = path.read_bytes()
                if fingerprint(data) != digest:
                    raise ValueError("Source changed after preflight")
                print(
                    f"Pass {pass_number}, attempting {index}/200 ({split}); {done} valid",
                    flush=True,
                )
                result = models.run_models(
                    data,
                    digest,
                    cancel=Event(),
                    pause=Event(),
                    active_timeout=1200,
                    cpu_threads=8,
                    progress=lambda p, s: print(p, s, flush=True),
                )[0]
                row = {
                    **identity_for(record),
                    "status": result["status"],
                    "elapsed_seconds": result.get("elapsed_seconds"),
                }
                valid = _valid_result(result, digest) and result["checkpoint_sha256"] == checkpoint
                if valid:
                    row["score"] = result["score"]
                    consecutive = 0
                    done += 1
                else:
                    row["status"] = "Not completed"
                    row["detail"] = result.get("detail", "No valid score")
                    print(f"Diagnostic: {row['detail']}", flush=True)
                    consecutive += 1
                log_attempt({**row, "pass": pass_number})
                save_json(target, row)
                del result
                save_json(
                    out / "progress.json",
                    {
                        "valid": done,
                        "total": len(records),
                        "pass": pass_number,
                        "last_attempt": index,
                        "status": "running",
                    },
                )
                print(f"Saved {index}/200; valid={done}; status={row['status']}", flush=True)
                if consecutive >= 8:
                    print(
                        "Eight consecutive failures; checking CUDA before continuing.", flush=True
                    )
                    time.sleep(10)
                    try:
                        subprocess.run(
                            [
                                str(runtime),
                                "-c",
                                "import torch; assert torch.cuda.is_available(); x=torch.ones(1,device='cuda'); torch.cuda.synchronize()",
                            ],
                            check=True,
                            timeout=60,
                            capture_output=True,
                        )
                    except (subprocess.SubprocessError, OSError):
                        save_json(
                            out / "progress.json",
                            {
                                "valid": done,
                                "total": len(records),
                                "pass": pass_number,
                                "status": "GPU unavailable",
                            },
                        )
                        print("CUDA health check failed; safe stop, results retained.", flush=True)
                        return
                    consecutive = 0
            print(f"Pass finished: {count_valid()}/200 valid", flush=True)
        done = count_valid()
        save_json(
            out / "progress.json",
            {
                "valid": done,
                "total": len(records),
                "status": "complete" if done == len(records) else "retry limit reached",
            },
        )
        print(f"Finished: {done}/200 valid; unresolved={200 - done}", flush=True)


if __name__ == "__main__":
    # Prevent automatic idle sleep only during this local batch.
    previous = ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    try:
        if not previous:
            print("Warning: could not request idle-sleep prevention.", flush=True)
        main()
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
