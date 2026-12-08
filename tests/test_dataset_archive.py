import io
import tarfile
from types import SimpleNamespace

import pytest

from euroid_forensics.fraud_detection.dataset_archive import extract_verified, verify_archive


def make_archive(path, name, *, link=False):
    with tarfile.open(path, "w:gz") as tar:
        info = tarfile.TarInfo(name)
        if link:
            info.type = tarfile.SYMTYPE
            info.linkname = "../outside"
            tar.addfile(info)
        else:
            data = b"synthetic metadata"
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def test_small_archive_refuses_official_verification(tmp_path):
    archive = tmp_path / "partial.tgz"
    archive.write_bytes(b"partial")
    with pytest.raises(ValueError, match="Incomplete"):
        verify_archive(archive)


@pytest.mark.parametrize(
    ("name", "link"),
    [("../escape", False), ("/escape", False), ("C:/escape", False), ("inside/link", True)],
)
def test_reject_unsafe_members(tmp_path, monkeypatch, name, link):
    monkeypatch.setattr(
        "euroid_forensics.fraud_detection.dataset_archive.shutil.disk_usage",
        lambda _: SimpleNamespace(free=40_000_000_000),
    )
    archive = tmp_path / "test.tgz"
    make_archive(archive, name, link=link)
    with pytest.raises(ValueError, match="Unsafe"):
        extract_verified(archive, tmp_path / "output", verifier=lambda _: "synthetic")
    assert not (tmp_path / "output").exists()


def test_extract_and_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "euroid_forensics.fraud_detection.dataset_archive.shutil.disk_usage",
        lambda _: SimpleNamespace(free=40_000_000_000),
    )
    archive = tmp_path / "test.tgz"
    make_archive(archive, "demo/README.txt")
    output = tmp_path / "output"
    result = extract_verified(archive, output, verifier=lambda _: "synthetic")
    assert result["file_extensions"] == {".txt": 1}
    assert (output / "demo" / "README.txt").read_bytes() == b"synthetic metadata"
    with pytest.raises(ValueError):
        extract_verified(archive, output, verifier=lambda _: "synthetic")
