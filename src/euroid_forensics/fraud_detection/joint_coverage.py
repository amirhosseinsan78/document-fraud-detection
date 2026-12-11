"""Read-only audit of paired research cache coverage, without exposing scores."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from euroid_forensics.fraud_detection.classical_validation import split_records
from euroid_forensics.fraud_detection.dataset_lab import _valid_result, read_manifest
from euroid_forensics.image_processing.loading import read_image_bytes

ENGINES = ("DiffNet", "TruFor")
SPLITS = ("train", "validation", "retained", "excluded", "unused_development", "unused_retained")
STATUSES = ("valid", "missing", "invalid", "unscored")
CLASSES = {0: "unaltered", 1: "altered"}
SCOPE = "FantasyID research only"
LIMIT = 64_000


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Research cache record too large.")
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Invalid research cache record.")
    return value


def check_metadata(meta, engine, manifests):
    if (
        meta.get("scope") != "FantasyID research"
        or meta.get("engine") != engine
        or not isinstance(meta.get("checkpoint_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", meta["checkpoint_sha256"])
        or meta.get("manifests") != manifests
    ):
        raise ValueError("Cache metadata does not match the reviewed manifests.")


def record_status(path, *, engine, meta, group, source, label, split):
    try:
        row = read_json(path)
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError, RecursionError):
        return "invalid"
    if (
        row.get("group_sha256") != group
        or row.get("source_sha256") != source
        or row.get("model") != engine
        or row.get("checkpoint_sha256") != meta["checkpoint_sha256"]
        or row.get("scope") != "FantasyID research"
        or type(row.get("label")) is not int
        or row["label"] != label
        or row.get("split") != split
    ):
        return "invalid"
    return "valid" if _valid_result(row, source) else "unscored"


def audit(root, development, retained, diffnet_dir, trufor_dir):
    manifests = {
        "development": digest(Path(development).read_bytes()),
        "heldout": digest(Path(retained).read_bytes()),
    }
    paths = dict(zip(ENGINES, map(Path, (diffnet_dir, trufor_dir)), strict=True))
    meta = {e: read_json(d / "run.json") for e, d in paths.items()}
    for e in ENGINES:
        check_metadata(meta[e], e, manifests)
    dev_rows, retained_rows = read_manifest(root, development), read_manifest(root, retained)
    core = split_records(dev_rows, retained_rows)
    used = {r[1] for part in core for r in part}
    all_groups = [r[1] for r in dev_rows + retained_rows]
    if len(all_groups) != len(set(all_groups)):
        raise ValueError("Duplicate source groups in manifests.")
    parts = (
        *core,
        [r for r in dev_rows if r[1] not in used],
        [r for r in retained_rows if r[1] not in used],
    )
    seen = set()
    reports = {}
    for name, rows in zip(SPLITS, parts, strict=True):
        selected = Counter()
        counts = {label: {e: Counter() for e in ENGINES} for label in CLASSES}
        paired = Counter()
        for path, group, label in rows:
            source = digest(read_image_bytes(path))
            if source in seen:
                raise ValueError("Duplicate source bytes across research partitions.")
            seen.add(source)
            selected[label] += 1
            statuses = {
                e: record_status(
                    paths[e] / (group + ".json"),
                    engine=e,
                    meta=meta[e],
                    group=group,
                    source=source,
                    label=label,
                    split="development"
                    if name in ("train", "validation", "unused_development")
                    else "heldout",
                )
                for e in ENGINES
            }
            for e, status in statuses.items():
                counts[label][e][status] += 1
            if all(s == "valid" for s in statuses.values()):
                paired[label] += 1
        reports[name] = {
            "selected": len(rows),
            "engines": {
                e: {s: sum(counts[label][e][s] for label in CLASSES) for s in STATUSES}
                for e in ENGINES
            },
            "paired": sum(paired.values()),
            "classes": {
                class_name: {
                    "selected": selected[label],
                    "engines": {e: {s: counts[label][e][s] for s in STATUSES} for e in ENGINES},
                    "paired": paired[label],
                }
                for label, class_name in CLASSES.items()
            },
        }
    # Full coverage is a conservative prerequisite, not a guarantee of independent validation.
    ready = all(reports[s]["paired"] == reports[s]["selected"] for s in SPLITS[:3])
    return {
        "kind": "joint_cache_coverage",
        "scope": SCOPE,
        "analysis_version": 3,
        "partitions": reports,
        "ai_cache_complete": ready,
        "limitations": "AI cache audit only. Classical outputs and joint performance not evaluated. Prior retained samples have been inspected. No operational profile.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "development", "retained", "diffnet_dir", "trufor_dir", "output"):
        parser.add_argument(name)
    a = parser.parse_args()
    out = Path(a.output)
    if out.exists():
        raise FileExistsError(out)
    report = audit(a.root, a.development, a.retained, a.diffnet_dir, a.trufor_dir)
    with out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
