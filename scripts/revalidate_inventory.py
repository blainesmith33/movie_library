#!/usr/bin/env python3
"""Revalidate the committed inventory against the selected live source."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
from pathlib import Path

from library_common import MEDIA_EXTENSIONS, atomic_json, is_extra, is_pruned_dir, movie_root, repo_root


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def mount_evidence(root: Path) -> dict:
    result = subprocess.run(
        ["findmnt", "--json", "-T", str(root), "-o", "TARGET,SOURCE,FSTYPE,OPTIONS,MAJ:MIN"],
        capture_output=True, text=True, check=True,
    )
    filesystems = json.loads(result.stdout).get("filesystems", [])
    if len(filesystems) != 1:
        raise RuntimeError(f"expected one mount for source, found {len(filesystems)}")
    return filesystems[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--inventory", type=Path, default=repo_root() / "inventory/movie_inventory.csv")
    parser.add_argument("--identities", type=Path, default=repo_root() / "inventory/movie_identity_verification.csv")
    parser.add_argument("--output", type=Path, default=repo_root() / "reports/inventory_revalidation.json")
    args = parser.parse_args()
    root = args.source_root.resolve() if args.source_root else movie_root()
    with args.inventory.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    expected: dict[str, tuple[str, int]] = {}
    missing = []
    unreadable = []
    size_mismatch = []
    zero_byte_units = []
    for row in rows:
        members = [row["primary_media_path"]] + [p for p in row["additional_media_paths"].split(";") if p]
        actual_total = 0
        if int(row["size_bytes"]) == 0:
            zero_byte_units.append({"inventory_id": row["inventory_id"], "primary_media_path": row["primary_media_path"]})
        for rel in members:
            expected[rel] = (row["inventory_id"], int(row["size_bytes"]))
            path = root / rel
            try:
                info = path.stat()
            except FileNotFoundError:
                missing.append(rel)
                continue
            except OSError as exc:
                unreadable.append({"path": rel, "error": str(exc)})
                continue
            actual_total += info.st_size
            if not path.is_file() or not os.access(path, os.R_OK):
                unreadable.append({"path": rel, "error": "not a readable regular file"})
        if actual_total != int(row["size_bytes"]):
            size_mismatch.append({"inventory_id": row["inventory_id"], "expected": int(row["size_bytes"]),
                                  "actual": actual_total})

    actual = set()
    excluded = set()
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(directory for directory in dirs if not is_pruned_dir(directory))
        base = Path(current)
        for name in files:
            path = base / name
            if path.suffix.casefold() not in MEDIA_EXTENSIONS:
                continue
            rel = path.relative_to(root)
            (excluded if is_extra(rel) else actual).add(rel.as_posix())

    source_info = root.stat()
    mount = mount_evidence(root)
    options = set(mount.get("options", "").split(","))
    report = {
        "schema_version": 1,
        "source": {
            "runtime_path": str(root), "device": source_info.st_dev, "inode": source_info.st_ino,
            "readable": os.access(root, os.R_OK), "writable": os.access(root, os.W_OK),
            "mount": mount, "directly_mounted": mount.get("source", "").startswith("/dev/"),
            "mount_read_only": "ro" in options,
        },
        "committed_inputs": {
            "inventory_path": args.inventory.relative_to(repo_root()).as_posix(),
            "inventory_sha256": file_sha256(args.inventory),
            "identity_path": args.identities.relative_to(repo_root()).as_posix(),
            "identity_sha256": file_sha256(args.identities),
        },
        "inventory": {
            "movie_units": len(rows), "expected_media_paths": len(expected),
            "expected_logical_bytes": sum(int(row["size_bytes"]) for row in rows),
            "actual_probable_media_paths": len(actual), "explicit_extras": len(excluded),
            "missing": sorted(missing), "unexpected": sorted(actual - set(expected)),
            "unreadable": unreadable, "size_mismatches": size_mismatch,
            "zero_byte_units": zero_byte_units,
        },
        "result": "match" if not (missing or unreadable or size_mismatch or actual - set(expected) or set(expected) - actual) else "mismatch",
    }
    atomic_json(args.output, report)
    print(json.dumps({"result": report["result"], "movie_units": len(rows), "media_paths": len(actual),
                      "bytes": report["inventory"]["expected_logical_bytes"],
                      "zero_byte_units": len(zero_byte_units), "mount_read_only": report["source"]["mount_read_only"]},
                     sort_keys=True))


if __name__ == "__main__":
    main()
