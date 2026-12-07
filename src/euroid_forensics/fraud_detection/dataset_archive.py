"""Verify and safely extract the public FantasyID research archive, locally."""

import argparse
import hashlib
import json
import shutil
import tarfile
from collections import Counter
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory

PUBLIC_SIZE = 2554330167
PUBLIC_MD5 = "5a6e608762f640db026ac122b4400a72"
MAX_TOTAL = 30_000_000_000
MAX_MEMBERS = 200_000
MAX_MEMBER = 500_000_000


def verify_archive(path):
    path = Path(path)
    if path.stat().st_size != PUBLIC_SIZE:
        raise ValueError("Incomplete or unexpected public FantasyID archive size.")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "md5").hexdigest() != PUBLIC_MD5:
            raise ValueError("Archive does not match the published Zenodo checksum.")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_member(member):
    path = PurePosixPath(member.name)
    if member.name in {".", "./"} and member.isdir():
        return None
    if (
        path.is_absolute()
        or not path.parts
        or ".." in path.parts
        or any(":" in part or "\\" in part or part.endswith((".", " ")) for part in path.parts)
        or any(PureWindowsPath(part).is_reserved() for part in path.parts)
        or not (member.isdir() or member.isfile())
        or not 0 <= member.size <= MAX_MEMBER
    ):
        raise ValueError("Unsafe or unsupported archive member.")
    return Path(*path.parts)


def extract_verified(archive, destination, *, verifier=verify_archive):
    archive = Path(archive).resolve(strict=True)
    destination = Path(destination).resolve()
    if destination.exists() or not destination.parent.is_dir():
        raise ValueError("Choose a new extraction directory inside an existing parent.")
    digest = verifier(archive)
    if shutil.disk_usage(destination.parent).free < MAX_TOTAL:
        raise ValueError("Less than 30 GB available for safe extraction.")
    count = total = 0
    suffixes = Counter()
    top = Counter()
    seen = set()
    with TemporaryDirectory(prefix=".fantasyid-", dir=destination.parent) as stage:
        root = Path(stage) / "dataset"
        root.mkdir()
        with tarfile.open(archive, "r|gz") as tar:
            for member in tar:
                count += 1
                total += member.size
                if count > MAX_MEMBERS or total > MAX_TOTAL:
                    raise ValueError("Archive exceeds extraction limits.")
                rel = safe_member(member)
                if rel is None:
                    continue
                key = str(rel).casefold()
                target = root / rel
                if not target.resolve().is_relative_to(root):
                    raise ValueError("Archive path escapes extraction root.")
                if key in seen:
                    raise ValueError("Duplicate archive member.")
                seen.add(key)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                suffixes[target.suffix.lower()] += 1
                top[rel.parts[0]] += 1
        if destination.exists():
            raise ValueError("Destination already exists.")
        root.rename(destination)
    return {
        "sha256": digest,
        "members": count,
        "uncompressed_bytes": total,
        "file_extensions": dict(suffixes),
        "top_level_file_counts": dict(top),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    report = extract_verified(args.archive, args.destination)
    print(json.dumps(report, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
