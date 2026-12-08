import csv

import pytest
from PIL import Image

from euroid_forensics.fraud_detection.fantasyid_pilot import build_pilots


def make_dataset(root):
    for split, start in (("train", 0), ("test", 4)):
        rows = []
        for i in range(start, start + 4):
            for label in (0, 1):
                sub = "attack/facedancer" if label else "bonafide"
                rel = f"{split}/{sub}/camera/card-{i}.jpg"
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (32, 32), (i * 20, label * 100, 50)).save(path)
                rows.append({"path": rel, "is_attack": str(bool(label))})
        with (root / (split + ".csv")).open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=("path", "is_attack"))
            writer.writeheader()
            writer.writerows(rows)


def test_disjoint_balanced_deterministic_pilot(tmp_path):
    root = tmp_path / "dataset"
    root.mkdir()
    make_dataset(root)
    first, second = tmp_path / "first", tmp_path / "second"
    report = build_pilots(root, first, per_class=2)
    build_pilots(root, second, per_class=2)
    assert report["development"] == report["held_out"] == 4
    groups = []
    for name in ("train", "test"):
        file = name + "-manifest.csv"
        assert (first / file).read_bytes() == (second / file).read_bytes()
        with (first / file).open() as stream:
            rows = list(csv.DictReader(stream))
        assert [row["label"] for row in rows] == ["0", "1", "0", "1"]
        groups.append({row["group"] for row in rows})
    assert not groups[0] & groups[1]
    with pytest.raises(FileExistsError):
        build_pilots(root, first, per_class=2)


def test_overlap_is_rejected(tmp_path):
    root = tmp_path / "dataset"
    root.mkdir()
    make_dataset(root)
    file = root / "test.csv"
    rows = file.read_text().replace("card-4", "card-0")
    for path in (root / "test").rglob("card-4.jpg"):
        path.rename(path.with_name("card-0.jpg"))
    file.write_text(rows)
    with pytest.raises(ValueError, match="overlap"):
        build_pilots(root, tmp_path / "output", per_class=2)


def test_truncated_jpegs_do_not_fill_pilot_slots(tmp_path):
    root = tmp_path / "dataset"
    root.mkdir()
    make_dataset(root)
    kept = "train/bonafide/camera/card-3.jpg"
    for path in (root / "train" / "bonafide").rglob("*.jpg"):
        if path != root / kept:
            path.write_bytes(path.read_bytes()[:-16])
            with Image.open(path) as truncated:
                assert truncated.format == "JPEG"
                with pytest.raises(OSError):
                    truncated.load()

    output = tmp_path / "output"
    build_pilots(root, output, per_class=1, seed=0)
    with (output / "train-manifest.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert [row["label"] for row in rows] == ["0", "1"]
    assert rows[0]["path"] == kept
