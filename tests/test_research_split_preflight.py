import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "research_split_preflight.py"
HEADER = ["sample_id", "partition", "label", "source_ids", "sha256"]


def manifest(tmp_path, alter=lambda rows: None, *, header=HEADER):
    rows = [
        [f"sample-{i}", partition, label, f"source-{i}", f"{i:064x}"]
        for i, (partition, label) in enumerate(
            [("validation", "0"), ("validation", "1"), ("test", "0"), ("test", "1")],
            start=1,
        )
    ]
    alter(rows)
    path = tmp_path / "split.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows([header, *rows])
    return path


def run(path, dataset="FictionalCards", version="1.0"):
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(path), "--dataset", dataset, "--version", version],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_preflight_reports_dataset_and_class_counts_only(tmp_path):
    result = run(manifest(tmp_path))
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert (data["dataset"], data["dataset_version"]) == ("FictionalCards", "1.0")
    assert data["partitions"] == {
        "development": {"unaltered": 0, "altered": 0},
        "validation": {"unaltered": 1, "altered": 1},
        "test": {"unaltered": 1, "altered": 1},
    }
    assert not any(word in result.stdout for word in ("sample-1", "source-1", str(tmp_path)))


@pytest.mark.parametrize(
    ("row", "column", "value", "message"),
    [
        (3, 3, "source-4;source-1", "source family crosses partitions"),
        (1, 3, "source-1", "keep one representative"),
        (3, 0, "sample-1", "duplicate sample ID or digest"),
        (3, 4, f"{1:064x}", "duplicate sample ID or digest"),
        (3, 4, "not-a-digest", "expected a SHA-256 digest"),
        (3, 2, "0", "Both reference classes are required in test"),
        (0, 3, "", "use opaque sample and source identifiers"),
    ],
)
def test_preflight_rejects_bad_metadata_without_partial_report(
    tmp_path, row, column, value, message
):
    def alter(rows):
        rows[row][column] = value

    result = run(manifest(tmp_path, alter))
    assert result.returncode == 2
    assert not result.stdout
    assert message in result.stderr


def test_preflight_rejects_wrong_schema_and_blank_version(tmp_path):
    bad_header = [*HEADER[:-1], "sample_id"]
    assert "Expected columns" in run(manifest(tmp_path, header=bad_header)).stderr
    assert "dataset and version" in run(manifest(tmp_path), version="").stderr
