#!/usr/bin/env python3
"""Validate, execute, reconcile, and verify a recoverable quarantine manifest."""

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


def sha256_file(path: Path, chunk_size: int = 8 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb", buffering=0) as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def expected_identity(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "size": row["size"], "mtime_ns": row["expected_mtime_ns"],
        "device": row["expected_device"], "inode": row["expected_inode"],
    }


def roots_and_rows(manifest: dict[str, Any]) -> tuple[Path, Path, list[dict[str, Any]]]:
    source = Path(manifest["source_root"]).resolve()
    quarantine = Path(manifest["quarantine_root"]).resolve()
    if source.stat().st_dev != int(manifest["source_device"]):
        raise RuntimeError("source filesystem identity differs from manifest")
    if quarantine.stat().st_dev != int(manifest["quarantine_device"]):
        raise RuntimeError("quarantine filesystem identity differs from manifest")
    if source.stat().st_dev != quarantine.stat().st_dev:
        raise RuntimeError("source and quarantine are not on the same filesystem")
    expected_classes = {"Safe_To_Delete", "Keep_For_Later"}
    actual_classes = {path.name for path in quarantine.iterdir() if path.is_dir()}
    if actual_classes != expected_classes:
        raise RuntimeError(f"unexpected quarantine classes: {sorted(actual_classes)}")
    rows = manifest["rows"]
    ensure_unique_rows(rows)
    return source, quarantine, rows


def validate_row_paths(row: dict[str, Any], source_root: Path, quarantine_root: Path) -> tuple[Path, Path]:
    source_rel = safe_relative(row["source_relative_path"])
    destination_rel = safe_relative(row["destination_relative_path"])
    if destination_rel.parts[0] != row["quarantine_class"]:
        raise RuntimeError(f"class/destination mismatch in {row['row_id']}")
    source = source_root / source_rel
    destination = quarantine_root / destination_rel
    if str(source) != row["source_absolute_path"] or str(destination) != row["destination_absolute_path"]:
        raise RuntimeError(f"runtime absolute path mismatch in {row['row_id']}")
    return source, destination


def validate_survivors(manifest: dict[str, Any], source_root: Path,
                       survivor_id: str | None = None) -> None:
    survivors = manifest.get("survivors", [])
    if not survivors:
        # Backward-compatible fixture validation; governed manifests include
        # full member identities in the survivors collection.
        relatives = sorted({row["selected_survivor_path"] for row in manifest["rows"]})
        for relative in relatives:
            survivor = source_root / safe_relative(relative)
            if not survivor.is_file() or not os.access(survivor, os.R_OK):
                raise RuntimeError(f"selected survivor is missing or unreadable: {relative}")
        return
    selected = [item for item in survivors if survivor_id is None or item["inventory_id"] == survivor_id]
    if survivor_id is not None and not selected:
        raise RuntimeError(f"manifest lacks selected survivor identity: {survivor_id}")
    for item in selected:
        survivor = source_root / safe_relative(item["relative_path"])
        expected = {key: item[key] for key in ("size", "mtime_ns", "device", "inode")}
        if not survivor.is_file() or not os.access(survivor, os.R_OK):
            raise RuntimeError(f"selected survivor is missing or unreadable: {item['relative_path']}")
        if not same_identity(path_identity(survivor), expected):
            raise RuntimeError(f"selected survivor identity changed: {item['relative_path']}")


def validate_pending(row: dict[str, Any], source: Path, destination: Path, verify_hash: bool) -> None:
    if not source.exists():
        raise RuntimeError(f"manifest source missing: {source}")
    if destination.exists():
        raise RuntimeError(f"destination collision: {destination}")
    actual = path_identity(source)
    if not same_identity(actual, expected_identity(row)):
        raise RuntimeError(f"source identity changed: {source}")
    if verify_hash and row.get("sha256"):
        actual_hash = sha256_file(source)
        if actual_hash != row["sha256"]:
            raise RuntimeError(f"source SHA-256 changed: {source}")


def execute(manifest_path: Path, journal_path: Path, *, dry_run: bool, resume: bool,
            verify_hash: bool, stop_after: int | None) -> dict[str, Any]:
    manifest = load_manifest(manifest_path, "duplicate-quarantine")
    source_root, quarantine_root, rows = roots_and_rows(manifest)
    validate_survivors(manifest, source_root)
    events = read_journal(journal_path)
    completed = {event["row_id"]: event for event in events if event.get("event") == "move-complete"}
    unknown = set(completed) - {row["row_id"] for row in rows}
    if unknown:
        raise RuntimeError(f"journal contains rows absent from manifest: {sorted(unknown)}")
    if events and not resume:
        raise RuntimeError("journal already contains moves; use --resume")
    if not dry_run and not os.access(quarantine_root, os.W_OK):
        raise RuntimeError(f"quarantine filesystem is not writable: {quarantine_root}")

    moved_now = 0
    recovered = 0
    for row in rows:
        validate_survivors(manifest, source_root, row["selected_survivor_id"])
        source, destination = validate_row_paths(row, source_root, quarantine_root)
        prior = completed.get(row["row_id"])
        if prior:
            if source.exists() or not destination.exists():
                raise RuntimeError(f"completed row filesystem state mismatch: {row['row_id']}")
            if not same_identity(path_identity(destination), expected_identity(row), after_rename=True):
                raise RuntimeError(f"completed destination identity mismatch: {destination}")
            continue
        if destination.exists() and not source.exists():
            if not resume:
                raise RuntimeError(f"unjournaled moved destination requires --resume: {destination}")
            if not same_identity(path_identity(destination), expected_identity(row), after_rename=True):
                raise RuntimeError(f"unjournaled destination identity mismatch: {destination}")
            if not dry_run:
                append_journal(journal_path, {
                    "event": "move-complete", "reconciled": True, "operation_id": manifest["operation_id"],
                    "row_id": row["row_id"], "source": str(source), "destination": str(destination),
                    "expected_identity": expected_identity(row), "post_identity": path_identity(destination),
                })
            recovered += 1
            continue
        validate_pending(row, source, destination, verify_hash)
        if dry_run:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        fsync_directory(destination.parent)
        rename_noreplace(source, destination)
        fsync_directory(source.parent)
        fsync_directory(destination.parent)
        after = path_identity(destination)
        if source.exists() or not same_identity(after, expected_identity(row), after_rename=True):
            raise RuntimeError(f"post-move verification failed: {row['row_id']}")
        append_journal(journal_path, {
            "event": "move-complete", "reconciled": False, "operation_id": manifest["operation_id"],
            "row_id": row["row_id"], "source": str(source), "destination": str(destination),
            "expected_identity": expected_identity(row), "post_identity": after,
        })
        moved_now += 1
        if stop_after is not None and moved_now >= stop_after:
            raise RuntimeError("deliberate interruption after journaled move")

    final_events = read_journal(journal_path) if journal_path.exists() else []
    final_completed = {event["row_id"] for event in final_events if event.get("event") == "move-complete"}
    if not dry_run:
        if final_completed != {row["row_id"] for row in rows}:
            raise RuntimeError("final journal/manifest reconciliation failed")
        for row in rows:
            source, destination = validate_row_paths(row, source_root, quarantine_root)
            if source.exists() or not destination.exists():
                raise RuntimeError(f"final filesystem reconciliation failed: {row['row_id']}")
    return {
        "mode": "dry-run" if dry_run else "execute", "manifest_rows": len(rows),
        "manifest_bytes": sum(int(row["size"]) for row in rows),
        "already_completed": len(completed), "moved_now": moved_now, "reconciled": recovered,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--skip-hash-revalidation", action="store_true",
                        help="fixture/testing only; governed execution must not use this")
    parser.add_argument("--stop-after", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        result = execute(args.manifest, args.journal, dry_run=args.dry_run, resume=args.resume,
                         verify_hash=not args.skip_hash_revalidation, stop_after=args.stop_after)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
