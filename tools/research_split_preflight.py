"""Review a metadata-only research split without opening images or running a detector."""

import argparse
import csv
import json
import re
from pathlib import Path

FIELDS = ["sample_id", "partition", "label", "source_ids", "sha256"]
PARTITIONS = ("development", "validation", "test")
TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}")
DIGEST = re.compile(r"[0-9a-fA-F]{64}")
MAX_BYTES = 1_000_000


def check_split(path: Path, dataset: str, version: str) -> dict:
    if not TOKEN.fullmatch(dataset) or not TOKEN.fullmatch(version):
        raise ValueError("Use short dataset and version identifiers.")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Metadata manifest is too large.")
    counts = {partition: {"unaltered": 0, "altered": 0} for partition in PARTITIONS}
    sample_ids, digests = set(), set()
    sources = {}

    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, strict=True)
        if next(rows, None) != FIELDS:
            raise ValueError("Expected columns: " + ", ".join(FIELDS) + ".")
        for row in rows:
            line = rows.line_num
            if len(row) != len(FIELDS):
                raise ValueError(f"Line {line}: incorrect number of columns.")
            sample, partition, label, source_ids, digest = map(str.strip, row)
            family = source_ids.split(";")
            if not TOKEN.fullmatch(sample) or not all(TOKEN.fullmatch(key) for key in family):
                raise ValueError(f"Line {line}: use opaque sample and source identifiers.")
            if partition not in counts or label not in {"0", "1"}:
                raise ValueError(f"Line {line}: invalid partition or reference label.")
            if not DIGEST.fullmatch(digest):
                raise ValueError(f"Line {line}: expected a SHA-256 digest.")
            digest = digest.lower()
            if sample in sample_ids or digest in digests:
                raise ValueError(f"Line {line}: duplicate sample ID or digest.")
            if any(key in sources and sources[key] != partition for key in family):
                raise ValueError(f"Line {line}: source family crosses partitions.")
            if len(set(family)) != len(family) or any(key in sources for key in family):
                raise ValueError(f"Line {line}: keep one representative per source family.")
            sample_ids.add(sample)
            digests.add(digest)
            sources.update(dict.fromkeys(family, partition))
            counts[partition]["unaltered" if label == "0" else "altered"] += 1

    for partition, classes in counts.items():
        if (partition != "development" or any(classes.values())) and not all(classes.values()):
            raise ValueError(f"Both reference classes are required in {partition}.")
    return {
        "kind": "research_split_preflight",
        "dataset": dataset,
        "dataset_version": version,
        "partitions": counts,
        "limitation": "Checks declared metadata only. No images or detector outputs verified.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    try:
        report = check_split(args.manifest, args.dataset, args.version)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"Preflight failed: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
