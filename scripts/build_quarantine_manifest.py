#!/usr/bin/env python3
"""Build the complete dry-run quarantine transaction manifest."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from library_common import atomic_csv, atomic_json, movie_root, repo_root

OPERATION_ID = "movie-library-duplicate-quarantine-continuation-20260818"
CSV_FIELDS = [
    "row_id", "operation_id", "quarantine_class", "inventory_id", "movie_identity",
    "source_relative_path", "source_absolute_path", "destination_relative_path",
    "destination_absolute_path", "path_role", "size", "expected_mtime_ns", "expected_inode",
    "expected_device", "sha256", "byte_comparison", "identity_evidence",
    "logical_unit_sha256",
    "selected_survivor_id", "selected_survivor_path", "reason", "associated_sidecars",
    "rollback_destination",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def discover_classes(root: Path) -> dict[str, Path]:
    directories = {path.name: path for path in root.iterdir() if path.is_dir()}
    required = {"Safe_To_Delete", "Keep_For_Later"}
    if set(directories) != required:
        raise RuntimeError(f"quarantine class directories must be exactly {sorted(required)}; found {sorted(directories)}")
    return directories


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--quarantine-root", type=Path, default=Path("/run/media/deck/20_TB/media_library/Quarantine"))
    parser.add_argument("--inventory", type=Path, default=repo_root() / "inventory/movie_inventory.csv")
    parser.add_argument("--identities", type=Path, default=repo_root() / "inventory/movie_identity_verification.csv")
    parser.add_argument("--decisions", type=Path, default=repo_root() / "analysis/same_movie_distinct_versions.csv")
    parser.add_argument("--hashes", type=Path, default=repo_root() / "analysis/exact_duplicate_hashes.csv")
    parser.add_argument("--output-json", type=Path, default=repo_root() / "plans/duplicate_quarantine_manifest.json")
    parser.add_argument("--output-csv", type=Path, default=repo_root() / "plans/duplicate_quarantine_manifest.csv")
    args = parser.parse_args()
    source = args.source_root.resolve() if args.source_root else movie_root()
    quarantine = args.quarantine_root.resolve()
    classes = discover_classes(quarantine)
    if source.stat().st_dev != quarantine.stat().st_dev:
        raise RuntimeError("source and quarantine are on different filesystems")

    inventory = {row["inventory_id"]: row for row in read_csv(args.inventory)}
    identities = {row["inventory_id"]: row for row in read_csv(args.identities)}
    hashes = {row["inventory_id"]: row["sha256"] for row in read_csv(args.hashes)}
    decisions = [row for row in read_csv(args.decisions) if row["quarantine_class"]]
    rows: list[dict[str, Any]] = []
    seen_sources: set[str] = set()
    seen_destinations: set[str] = set()
    for decision in sorted(decisions, key=lambda row: (row["quarantine_class"], row["primary_media_path"])):
        unit = inventory[decision["inventory_id"]]
        media = [unit["primary_media_path"]] + [p for p in unit.get("additional_media_paths", "").split(";") if p]
        sidecars = [p for field in ("subtitle_paths", "local_metadata_paths") for p in unit.get(field, "").split(";") if p]
        paths = [(path, "media") for path in media] + [(path, "associated_sidecar") for path in sidecars]
        for rel, role in paths:
            if rel in seen_sources:
                raise RuntimeError(f"source path assigned more than once: {rel}")
            source_path = source / rel
            info = source_path.stat()
            destination_rel = f"{decision['quarantine_class']}/{OPERATION_ID}/{decision['inventory_id']}/{rel}"
            destination = quarantine / destination_rel
            if destination_rel in seen_destinations or destination.exists():
                raise RuntimeError(f"quarantine destination collision: {destination}")
            logical_digest = hashes.get(decision["inventory_id"], "") if role == "media" else ""
            digest = logical_digest if role == "media" and len(media) == 1 else ""
            row_id = "Q-" + hashlib.sha256(f"{decision['inventory_id']}\0{rel}\0{destination_rel}".encode()).hexdigest()[:16].upper()
            rows.append({
                "row_id": row_id, "operation_id": OPERATION_ID,
                "quarantine_class": decision["quarantine_class"], "inventory_id": decision["inventory_id"],
                "movie_identity": decision["movie_identity"], "source_relative_path": rel,
                "source_absolute_path": str(source_path), "destination_relative_path": destination_rel,
                "destination_absolute_path": str(destination), "path_role": role, "size": info.st_size,
                "expected_mtime_ns": info.st_mtime_ns, "expected_inode": info.st_ino,
                "expected_device": info.st_dev, "sha256": digest,
                "logical_unit_sha256": logical_digest,
                "byte_comparison": "equal" if decision["relationship"] == "byte-identical extra copy" else "not applicable",
                "identity_evidence": decision["movie_identity"],
                "selected_survivor_id": decision["selected_survivor_id"],
                "selected_survivor_path": decision["selected_survivor_path"], "reason": decision["relationship"],
                "associated_sidecars": ";".join(sidecars), "rollback_destination": str(source_path),
            })
            seen_sources.add(rel)
            seen_destinations.add(destination_rel)

    survivor_rows = []
    for survivor_id in sorted({row["selected_survivor_id"] for row in decisions}):
        unit = inventory[survivor_id]
        media = [unit["primary_media_path"]] + [p for p in unit.get("additional_media_paths", "").split(";") if p]
        for rel in media:
            path = source / rel
            info = path.stat()
            survivor_rows.append({
                "inventory_id": survivor_id, "relative_path": rel, "size": info.st_size,
                "mtime_ns": info.st_mtime_ns, "device": info.st_dev, "inode": info.st_ino,
                "sha256": hashes.get(survivor_id, "") if len(media) == 1 else "",
            })
    manifest = {
        "schema_version": 1, "manifest_kind": "duplicate-quarantine",
        "operation_id": OPERATION_ID, "source_root": str(source), "source_device": source.stat().st_dev,
        "quarantine_root": str(quarantine), "quarantine_device": quarantine.stat().st_dev,
        "quarantine_classes": {name: str(path) for name, path in sorted(classes.items())},
        "row_count": len(rows), "total_bytes": sum(int(row["size"]) for row in rows),
        "survivors": survivor_rows, "rows": rows,
    }
    atomic_json(args.output_json, manifest)
    atomic_csv(args.output_csv, CSV_FIELDS, rows)
    print(json.dumps({"rows": len(rows), "bytes": manifest["total_bytes"]}, sort_keys=True))


if __name__ == "__main__":
    main()
