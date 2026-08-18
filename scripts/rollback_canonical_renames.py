#!/usr/bin/env python3
"""Rollback a completed canonical rename using a two-phase no-overwrite journal."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from transaction_common import (
    append_journal, fsync_directory, load_manifest, path_identity, read_journal,
    rename_noreplace, same_identity,
)


def safe_relative(value: str) -> Path:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise RuntimeError(f"unsafe relative path: {value}")
    return path


def expected(row: dict[str, Any]) -> dict[str, Any]:
    return {"size": row["size"], "mtime_ns": row["expected_mtime_ns"],
            "device": row["expected_device"], "inode": row["expected_inode"]}


def rollback(manifest_path: Path, apply_journal: Path, rollback_journal: Path, *,
             dry_run: bool, resume: bool, stop_after: int | None) -> dict[str, Any]:
    manifest = load_manifest(manifest_path, "canonical-rename")
    root = Path(manifest["source_root"]).resolve()
    rows = manifest["rows"]
    applied = {event["row_id"] for event in read_journal(apply_journal) if event.get("event") == "rename-complete"}
    if applied != {row["row_id"] for row in rows}:
        raise RuntimeError("canonical apply journal is incomplete; reconcile apply before rollback")
    events = read_journal(rollback_journal)
    if events and not resume:
        raise RuntimeError("rollback journal already exists; use --resume")
    staged = {event["row_id"] for event in events if event.get("event") == "rollback-stage-complete"}
    completed = {event["row_id"] for event in events if event.get("event") == "rollback-complete"}
    temp_root = root / f".gacp-{manifest['operation_id']}-rollback"
    operations_now = 0

    for row in rows:
        final = root / safe_relative(row["new_relative_path"])
        old = root / safe_relative(row["old_relative_path"])
        temp = temp_root / row["row_id"] / final.name
        if row["row_id"] in completed:
            if not old.exists() or temp.exists():
                raise RuntimeError(f"completed rollback state mismatch: {row['row_id']}")
            continue
        if row["row_id"] in staged:
            if not temp.exists() or final.exists():
                raise RuntimeError(f"rollback staged state mismatch: {row['row_id']}")
            continue
        if not final.exists() or not same_identity(path_identity(final), expected(row), after_rename=True):
            raise RuntimeError(f"canonical source missing or changed: {final}")
        if temp.exists():
            raise RuntimeError(f"rollback staging collision: {temp}")
        if old.exists() and row["old_relative_path"] not in {r["new_relative_path"] for r in rows}:
            raise RuntimeError(f"rollback destination collision: {old}")

    if dry_run:
        return {"mode": "dry-run", "rows": len(rows), "staged": len(staged), "completed": len(completed)}

    for row in rows:
        row_id = row["row_id"]
        if row_id in staged or row_id in completed:
            continue
        final = root / safe_relative(row["new_relative_path"])
        temp = temp_root / row_id / final.name
        temp.parent.mkdir(parents=True, exist_ok=True)
        rename_noreplace(final, temp)
        fsync_directory(final.parent)
        fsync_directory(temp.parent)
        append_journal(rollback_journal, {"event": "rollback-stage-complete", "operation_id": manifest["operation_id"],
                       "row_id": row_id, "source": str(final), "destination": str(temp),
                       "expected_identity": expected(row), "post_identity": path_identity(temp)})
        operations_now += 1
        if stop_after is not None and operations_now >= stop_after:
            raise RuntimeError("deliberate interruption after journaled rollback operation")

    for row in rows:
        row_id = row["row_id"]
        if row_id in completed:
            continue
        old = root / safe_relative(row["old_relative_path"])
        final = root / safe_relative(row["new_relative_path"])
        temp = temp_root / row_id / final.name
        old.parent.mkdir(parents=True, exist_ok=True)
        if old.exists() and not temp.exists() and resume:
            if not same_identity(path_identity(old), expected(row), after_rename=True):
                raise RuntimeError(f"unjournaled rollback destination changed: {old}")
            append_journal(rollback_journal, {"event": "rollback-complete", "reconciled": True,
                           "operation_id": manifest["operation_id"], "row_id": row_id,
                           "source": str(temp), "destination": str(old),
                           "expected_identity": expected(row), "post_identity": path_identity(old)})
        else:
            if old.exists() or not temp.exists():
                raise RuntimeError(f"rollback final state mismatch: {row_id}")
            rename_noreplace(temp, old)
            fsync_directory(temp.parent)
            fsync_directory(old.parent)
            append_journal(rollback_journal, {"event": "rollback-complete", "reconciled": False,
                           "operation_id": manifest["operation_id"], "row_id": row_id,
                           "source": str(temp), "destination": str(old),
                           "expected_identity": expected(row), "post_identity": path_identity(old)})
        operations_now += 1
        if stop_after is not None and operations_now >= stop_after:
            raise RuntimeError("deliberate interruption after journaled rollback operation")

    for item in sorted(manifest.get("cleanup_directories", []),
                       key=lambda value: len(Path(value["path"] if isinstance(value, dict) else value).parts)):
        relative = item["path"] if isinstance(item, dict) else item
        directory = root / safe_relative(relative)
        directory.mkdir(parents=True, exist_ok=True)
        if isinstance(item, dict):
            os.chmod(directory, int(item["mode"]) & 0o7777)
            os.utime(directory, ns=(int(item["mtime_ns"]), int(item["mtime_ns"])))

    if temp_root.exists():
        for path in sorted(temp_root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir():
                path.rmdir()
        temp_root.rmdir()
    # Remove newly created canonical directories only when now empty.
    target_dirs = sorted({(root / safe_relative(row["new_relative_path"])).parent for row in rows},
                         key=lambda p: len(p.parts), reverse=True)
    for directory in target_dirs:
        if directory.exists():
            try:
                directory.rmdir()
            except OSError:
                pass
    for row in rows:
        old = root / safe_relative(row["old_relative_path"])
        if not old.exists() or not same_identity(path_identity(old), expected(row), after_rename=True):
            raise RuntimeError(f"final rollback verification failed: {row['row_id']}")
    return {"mode": "rollback", "rows": len(rows), "operations_now": operations_now, "completed": len(rows)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--rollback-journal", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--stop-after", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        result = rollback(args.manifest, args.journal, args.rollback_journal,
                          dry_run=args.dry_run, resume=args.resume, stop_after=args.stop_after)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
