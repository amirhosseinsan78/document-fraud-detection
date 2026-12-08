"""Build reproducible, disjoint research manifests from the publisher's public CSVs."""

import argparse
import csv
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path

from PIL import Image

from euroid_forensics.fraud_detection.dataset_lab import read_manifest

SEED = 20261207
PER_CLASS = 50


def source_rows(root, split):
    groups = defaultdict(lambda: defaultdict(list))
    with (root / (split + ".csv")).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            relative = Path(row["path"])
            parts = relative.parts
            if (
                len(parts) < 4
                or parts[0] != split
                or relative.is_absolute()
                or ".." in parts
                or relative.suffix.lower() != ".jpg"
                or row["is_attack"] not in {"True", "False"}
            ):
                raise ValueError("Unexpected official CSV row.")
            label = int(row["is_attack"] == "True")
            if parts[1] != ("attack" if label else "bonafide"):
                raise ValueError("Publisher label and directory disagree.")
            if split == "test" and label and parts[2] == "digital_3":
                continue
            path = (root / relative).resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError("Missing or unsafe image.")
            groups[relative.stem.casefold()][label].append(relative.as_posix())
    return groups


def supported(root, path):
    with (root / path).open("rb") as stream:
        try:
            with Image.open(stream) as image:
                if (
                    image.format != "JPEG"
                    or image.width * image.height > 24_000_000
                    or image.getexif().get(274, 1) != 1
                ):
                    return False
                # JPEG headers can be intact even when the pixel data is truncated.
                image.load()
        except Image.DecompressionBombError:
            return False
        except OSError as exc:
            if exc.errno is not None:
                raise
            return False
    return True


def build_pilots(root, output, *, per_class=PER_CLASS, seed=SEED):
    root, output = Path(root).resolve(strict=True), Path(output)
    rng = random.Random(seed)
    train, test = (source_rows(root, name) for name in ("train", "test"))
    if set(train) & set(test):
        raise ValueError("Official development and retained test groups overlap.")
    selected = {}
    used_digests = set()
    for split, groups in (("train", train), ("test", test)):
        eligible = sorted(group for group, rows in groups.items() if set(rows) == {0, 1})
        rng.shuffle(eligible)
        rows = []
        for label in (0, 1):
            count = 0
            for group in eligible[:]:
                options = sorted(groups[group][label])
                rng.shuffle(options)
                for relative in options:
                    if not supported(root, relative):
                        continue
                    digest = hashlib.sha256((root / relative).read_bytes()).hexdigest()
                    if digest in used_digests:
                        continue
                    rows.append({"path": relative, "group": group, "label": label})
                    used_digests.add(digest)
                    eligible.remove(group)
                    count += 1
                    break
                if count == per_class:
                    break
            if count != per_class:
                raise ValueError(f"Insufficient independent compatible {split} groups.")
        # Alternate labels so a small smoke subset contains both classes.
        rows = [item for pair in zip(rows[:per_class], rows[per_class:]) for item in pair]
        selected[split] = rows
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in [*selected.items(), ("smoke", selected["train"][:2])]:
        file = output / (name + "-manifest.csv")
        with file.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=("path", "group", "label"))
            writer.writeheader()
            writer.writerows(rows)
        read_manifest(root, file)
    report = {
        "seed": seed,
        "development": len(selected["train"]),
        "held_out": len(selected["test"]),
        "class_counts_per_partition": {0: per_class, 1: per_class},
        "group_overlap": 0,
        "duplicate_image_digests": 0,
        "excluded": "test/digital_3 (shares source domain/groups with train)",
        "scope": "FantasyID research; independence approximated by publisher source filename",
        "smoke": "Two development rows; not a separate independent evaluation",
    }
    (output / "selection.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build_pilots(args.root, args.output), indent=2))


if __name__ == "__main__":
    main()
