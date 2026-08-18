#!/usr/bin/env python3
"""Apply a canonical rename manifest with journaled two-phase atomic moves."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from transaction_common import (
    append_journal, ensure_unique_rows, fsync_directory, load_manifest, path_identity,
    read_journal, rename_noreplace, same_identity,
)


def safe_relative(value: str) -> Path:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise RuntimeError(f"unsafe relative path: {value}")
    return path


def expected(row: dict[str, Any]) -> dict[str, Any]:
    return {"size": row["size"], "mtime_ns": row["expected_mtime_ns"],
            "device": row["expected_device"], "inode": row["expected_inode"]}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb", buffering=0) as handle:
        while chunk := handle.read(8 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def apply(manifest_path: Path, journal_path: Path, *, dry_run: bool, resume: bool,
          verify_hash: bool, stop_after: int | None) -> dict[str, Any]:
    manifest = load_manifest(manifest_path, "canonical-rename")
    if manifest.get("blockers"):
        raise RuntimeError(f"rename manifest has {len(manifest['blockers'])} collision blockers")
    root = Path(manifest["source_root"]).resolve()
    if root.stat().st_dev != int(manifest["source_device"]):
        raise RuntimeError("source filesystem identity differs from rename manifest")
    rows = manifest["rows"]
    ensure_unique_rows(rows)
    events = read_journal(journal_path)
    if events and not resume:
        raise RuntimeError("rename journal already exists; use --resume")
    staged = {event["row_id"]: event for event in events if event.get("event") == "stage-complete"}
    completed = {event["row_id"]: event for event in events if event.get("event") == "rename-complete"}
    known = {row["row_id"] for row in rows}
    if (set(staged) | set(completed)) - known:
        raise RuntimeError("rename journal contains rows absent from manifest")
    if not dry_run and not os.access(root, os.W_OK):
        raise RuntimeError(f"active library filesystem is not writable: {root}")
    temp_root = root / f".gacp-{manifest['operation_id']}-staging"
    operations_now = 0

    # Preflight every row before creating or moving anything.
    source_set = {row["old_relative_path"] for row in rows}
    for row in rows:
        source = root / safe_relative(row["old_relative_path"])
        destination = root / safe_relative(row["new_relative_path"])
        temp = temp_root / row["row_id"] / source.name
        if row["row_id"] in completed:
            if not destination.exists() or temp.exists():
                raise RuntimeError(f"completed rename state mismatch: {row['row_id']}")
            if not same_identity(path_identity(destination), expected(row), after_rename=True):
                raise RuntimeError(f"completed destination identity mismatch: {destination}")
            continue
        if row["row_id"] in staged:
            if not temp.exists() or source.exists():
                raise RuntimeError(f"staged rename state mismatch: {row['row_id']}")
            if not same_identity(path_identity(temp), expected(row), after_rename=True):
                raise RuntimeError(f"staged source identity mismatch: {temp}")
            continue
        if not source.exists():
            raise RuntimeError(f"rename source missing: {source}")
        if not same_identity(path_identity(source), expected(row)):
            raise RuntimeError(f"rename source identity changed: {source}")
        if verify_hash and row.get("sha256") and sha256_file(source) != row["sha256"]:
            raise RuntimeError(f"rename source SHA-256 changed: {source}")
        if destination.exists() and row["new_relative_path"] not in source_set:
            raise RuntimeError(f"rename destination collision: {destination}")
        if temp.exists():
            raise RuntimeError(f"rename staging collision: {temp}")

    if dry_run:
        return {"mode": "dry-run", "rows": len(rows), "bytes": sum(int(r["size"]) for r in rows),
                "staged": len(staged), "completed": len(completed)}

    # Phase one vacates every old name, which safely resolves cycles and case-only changes.
    for row in rows:
        row_id = row["row_id"]
        if row_id in staged or row_id in completed:
            continue
        source = root / safe_relative(row["old_relative_path"])
        temp = temp_root / row_id / source.name
        if temp.exists() and not source.exists() and resume:
            if not same_identity(path_identity(temp), expected(row), after_rename=True):
                raise RuntimeError(f"unjournaled staged identity mismatch: {temp}")
            append_journal(journal_path, {"event": "stage-complete", "reconciled": True,
                           "operation_id": manifest["operation_id"], "row_id": row_id,
                           "source": str(source), "destination": str(temp),
                           "expected_identity": expected(row), "post_identity": path_identity(temp)})
        else:
            temp.parent.mkdir(parents=True, exist_ok=True)
            fsync_directory(temp.parent)
            rename_noreplace(source, temp)
            fsync_directory(source.parent)
            fsync_directory(temp.parent)
            append_journal(journal_path, {"event": "stage-complete", "reconciled": False,
                           "operation_id": manifest["operation_id"], "row_id": row_id,
                           "source": str(source), "destination": str(temp),
                           "expected_identity": expected(row), "post_identity": path_identity(temp)})
        operations_now += 1
        if stop_after is not None and operations_now >= stop_after:
            raise RuntimeError("deliberate interruption after journaled rename operation")

    # Phase two assigns canonical destinations only after all old names are vacant.
    events = read_journal(journal_path)
    completed = {event["row_id"]: event for event in events if event.get("event") == "rename-complete"}
    for row in rows:
        row_id = row["row_id"]
        if row_id in completed:
            continue
        source = root / safe_relative(row["old_relative_path"])
        destination = root / safe_relative(row["new_relative_path"])
        temp = temp_root / row_id / source.name
        if destination.exists() and not temp.exists() and resume:
            if not same_identity(path_identity(destination), expected(row), after_rename=True):
                raise RuntimeError(f"unjournaled canonical destination mismatch: {destination}")
            append_journal(journal_path, {"event": "rename-complete", "reconciled": True,
                           "operation_id": manifest["operation_id"], "row_id": row_id,
                           "source": str(temp), "destination": str(destination),
                           "expected_identity": expected(row), "post_identity": path_identity(destination)})
        else:
            if not temp.exists() or destination.exists():
                raise RuntimeError(f"canonical phase state mismatch: {row_id}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            fsync_directory(destination.parent)
            rename_noreplace(temp, destination)
            fsync_directory(temp.parent)
            fsync_directory(destination.parent)
            append_journal(journal_path, {"event": "rename-complete", "reconciled": False,
                           "operation_id": manifest["operation_id"], "row_id": row_id,
                           "source": str(temp), "destination": str(destination),
                           "expected_identity": expected(row), "post_identity": path_identity(destination)})
        operations_now += 1
        if stop_after is not None and operations_now >= stop_after:
            raise RuntimeError("deliberate interruption after journaled rename operation")

    removed = {event["path"] for event in read_journal(journal_path) if event.get("event") == "directory-removed"}
    for item in manifest.get("cleanup_directories", []):
        relative = item["path"] if isinstance(item, dict) else item
        directory = root / safe_relative(relative)
        if relative in removed:
            if directory.exists():
                raise RuntimeError(f"journaled removed directory exists: {relative}")
            continue
        if not directory.exists():
            if resume:
                append_journal(journal_path, {"event": "directory-removed", "reconciled": True,
                               "operation_id": manifest["operation_id"], "path": relative})
                continue
            raise RuntimeError(f"cleanup directory disappeared before journaling: {relative}")
        try:
            directory.rmdir()
        except OSError:
            continue  # It contains preserved unlisted content and is intentionally retained.
        fsync_directory(directory.parent)
        append_journal(journal_path, {"event": "directory-removed", "reconciled": False,
                       "operation_id": manifest["operation_id"], "path": relative})

    # Remove only empty transaction scaffolding.
    if temp_root.exists():
        for path in sorted(temp_root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir():
                path.rmdir()
        temp_root.rmdir()
    for row in rows:
        destination = root / safe_relative(row["new_relative_path"])
        if not destination.exists() or not same_identity(path_identity(destination), expected(row), after_rename=True):
            raise RuntimeError(f"final canonical verification failed: {row['row_id']}")
    return {"mode": "execute", "rows": len(rows), "bytes": sum(int(r["size"]) for r in rows),
            "operations_now": operations_now, "completed": len(rows)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--skip-hash-revalidation", action="store_true", help="fixture/testing only")
    parser.add_argument("--stop-after", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        result = apply(args.manifest, args.journal, dry_run=args.dry_run, resume=args.resume,
                       verify_hash=not args.skip_hash_revalidation, stop_after=args.stop_after)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
