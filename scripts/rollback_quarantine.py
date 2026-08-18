#!/usr/bin/env python3
"""Rollback completed quarantine moves in deterministic reverse order."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from transaction_common import (
    append_journal, fsync_directory, load_manifest, path_identity, read_journal,
    rename_noreplace, same_identity,
)


def rollback(manifest_path: Path, journal_path: Path, rollback_journal: Path, *,
             dry_run: bool, resume: bool, stop_after: int | None) -> dict[str, Any]:
    manifest = load_manifest(manifest_path, "duplicate-quarantine")
    rows = {row["row_id"]: row for row in manifest["rows"]}
    moves = [event for event in read_journal(journal_path) if event.get("event") == "move-complete"]
    rollback_events = read_journal(rollback_journal)
    completed = {event["row_id"] for event in rollback_events if event.get("event") == "rollback-complete"}
    if rollback_events and not resume:
        raise RuntimeError("rollback journal already exists; use --resume")
    moved_now = 0
    recovered = 0
    for event in reversed(moves):
        row_id = event["row_id"]
        if row_id not in rows:
            raise RuntimeError(f"move journal row absent from manifest: {row_id}")
        original = Path(event["source"])
        quarantined = Path(event["destination"])
        expected = event["expected_identity"]
        if row_id in completed:
            if not original.exists() or quarantined.exists():
                raise RuntimeError(f"completed rollback state mismatch: {row_id}")
            continue
        if original.exists() and not quarantined.exists():
            if not resume:
                raise RuntimeError(f"unjournaled rollback requires --resume: {row_id}")
            if not same_identity(path_identity(original), expected, after_rename=True):
                raise RuntimeError(f"recovered original identity mismatch: {original}")
            if not dry_run:
                append_journal(rollback_journal, {
                    "event": "rollback-complete", "reconciled": True,
                    "operation_id": manifest["operation_id"], "row_id": row_id,
                    "source": str(quarantined), "destination": str(original),
                    "expected_identity": expected, "post_identity": path_identity(original),
                })
            recovered += 1
            continue
        if original.exists() or not quarantined.exists():
            raise RuntimeError(f"rollback collision or missing quarantined source: {row_id}")
        if not same_identity(path_identity(quarantined), expected, after_rename=True):
            raise RuntimeError(f"quarantined source identity mismatch: {quarantined}")
        if dry_run:
            continue
        original.parent.mkdir(parents=True, exist_ok=True)
        fsync_directory(original.parent)
        rename_noreplace(quarantined, original)
        fsync_directory(quarantined.parent)
        fsync_directory(original.parent)
        if quarantined.exists() or not same_identity(path_identity(original), expected, after_rename=True):
            raise RuntimeError(f"rollback verification failed: {row_id}")
        append_journal(rollback_journal, {
            "event": "rollback-complete", "reconciled": False,
            "operation_id": manifest["operation_id"], "row_id": row_id,
            "source": str(quarantined), "destination": str(original),
            "expected_identity": expected, "post_identity": path_identity(original),
        })
        moved_now += 1
        if stop_after is not None and moved_now >= stop_after:
            raise RuntimeError("deliberate interruption after journaled rollback")
    return {"mode": "dry-run" if dry_run else "rollback", "rows": len(moves),
            "already_completed": len(completed), "restored_now": moved_now, "reconciled": recovered}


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
