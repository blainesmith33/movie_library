#!/usr/bin/env python3
"""Build a collision-checked canonical rename manifest after quarantine."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from analyze_identity import PART_RE, codec_label, resolution_label, safe_component
from library_common import atomic_csv, atomic_json, movie_root, repo_root

OPERATION_ID = "movie-library-canonical-rename-20260818"
ARTWORK_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
STANDARD_ARTWORK_STEMS = {
    "poster", "folder", "cover", "fanart", "backdrop", "landscape", "logo",
    "clearlogo", "disc", "banner", "movie",
}
CSV_FIELDS = [
    "row_id", "operation_id", "inventory_id", "stable_identity", "path_role",
    "old_relative_path", "new_relative_path", "size", "expected_mtime_ns",
    "expected_device", "expected_inode", "sha256", "verified_title", "verified_year",
    "edition", "resolution", "video_codec", "sidecar_association", "collision_status",
    "rollback_path",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def sidecar_suffix(sidecar: Path, media_paths: list[Path]) -> str:
    for media in media_paths:
        if sidecar.stem == media.stem:
            return sidecar.suffix
        prefix = media.stem + "."
        if sidecar.name.startswith(prefix):
            return sidecar.name[len(media.stem):]
    return sidecar.suffix


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--inventory", type=Path, default=repo_root() / "inventory/movie_inventory.csv")
    parser.add_argument("--identities", type=Path, default=repo_root() / "inventory/movie_identity_verification.csv")
    parser.add_argument("--decisions", type=Path, default=repo_root() / "analysis/same_movie_distinct_versions.csv")
    parser.add_argument("--hashes", type=Path, default=repo_root() / "analysis/exact_duplicate_hashes.csv")
    parser.add_argument("--manual-duplicates", type=Path, default=repo_root() / "analysis/manual_duplicate_review.csv")
    parser.add_argument("--output-json", type=Path, default=repo_root() / "plans/canonical_rename_manifest.json")
    parser.add_argument("--output-csv", type=Path, default=repo_root() / "plans/canonical_rename_manifest.csv")
    args = parser.parse_args()
    root = args.source_root.resolve() if args.source_root else movie_root()
    inventory_rows = read_csv(args.inventory)
    inventory = {row["inventory_id"]: row for row in inventory_rows}
    identities = read_csv(args.identities)
    quarantined = {row["inventory_id"] for row in read_csv(args.decisions) if row["quarantine_class"]}
    hashes = {row["inventory_id"]: row["sha256"] for row in read_csv(args.hashes)}
    manual_duplicate_rows = read_csv(args.manual_duplicates)
    manual_duplicate_ids = {row["inventory_id"] for row in manual_duplicate_rows}
    manual_duplicate_reason = {row["inventory_id"]: row["reason"] for row in manual_duplicate_rows}
    active_folder_owners: dict[Path, set[str]] = defaultdict(set)
    active_media_paths: set[str] = set()
    for row in inventory_rows:
        if row["inventory_id"] in quarantined:
            continue
        media = [row["primary_media_path"]] + [p for p in row.get("additional_media_paths", "").split(";") if p]
        for rel in media:
            active_media_paths.add(rel)
            active_folder_owners[Path(rel).parent].add(row["inventory_id"])

    candidates: list[dict[str, Any]] = []
    manual: list[dict[str, str]] = []
    manual_sidecars: list[dict[str, str]] = []
    assigned_sources: set[str] = set()
    already_canonical = 0
    active_verified_ids: dict[str, list[str]] = defaultdict(list)
    for identity in identities:
        inventory_id = identity["inventory_id"]
        if inventory_id in quarantined:
            continue
        if inventory_id in manual_duplicate_ids:
            manual.append({"inventory_id": inventory_id, "path": identity["primary_media_path"],
                           "reason": manual_duplicate_reason[inventory_id]})
            continue
        if identity["identity_status"] != "verified" or not identity["imdb_id"]:
            manual.append({"inventory_id": inventory_id, "path": identity["primary_media_path"],
                           "reason": f"identity status {identity['identity_status']} is not automatically renameable"})
            continue
        active_verified_ids[identity["imdb_id"]].append(inventory_id)
        row = inventory[inventory_id]
        title = identity["official_title"]
        year = identity["official_year"]
        if not title or not year:
            raise RuntimeError(f"verified identity lacks official title/year: {inventory_id}")
        folder = safe_component(f"{title} ({year})")
        resolution = resolution_label(row.get("resolution", ""))
        codec = codec_label(row.get("video_codec", ""))
        media_rels = [row["primary_media_path"]] + [p for p in row.get("additional_media_paths", "").split(";") if p]
        media_paths = [Path(rel) for rel in media_rels]
        planned_for_unit: list[tuple[str, str, str]] = []
        for rel in media_rels:
            current = Path(rel)
            qualifiers = []
            edition = row.get("edition_indicators", "").strip()
            if edition:
                qualifiers.append(edition.title())
            part = PART_RE.search(current.stem)
            if part:
                qualifiers.append(f"{part.group(1).title()} {part.group(2)}")
            if resolution:
                qualifiers.append(resolution)
            if codec:
                qualifiers.append(codec)
            brackets = "".join(f" [{safe_component(value)}]" for value in qualifiers)
            target = f"{folder}/{safe_component(f'{title} ({year})')}{brackets}{current.suffix}"
            planned_for_unit.append((rel, target, "media"))
        for field in ("subtitle_paths", "local_metadata_paths"):
            for rel in filter(None, row.get(field, "").split(";")):
                suffix = sidecar_suffix(Path(rel), media_paths)
                target = f"{folder}/{safe_component(f'{title} ({year})')}{suffix}"
                planned_for_unit.append((rel, target, "associated_sidecar"))
        known_sidecars = {old for old, _, role in planned_for_unit if role == "associated_sidecar"}
        for directory in sorted({path.parent for path in media_paths}, key=lambda value: value.as_posix()):
            if active_folder_owners.get(directory) != {inventory_id}:
                continue
            for path in sorted((root / directory).iterdir(), key=lambda value: value.name.casefold()):
                if not path.is_file():
                    continue
                rel = path.relative_to(root).as_posix()
                if rel in active_media_paths or rel in known_sidecars:
                    continue
                stem = path.stem.casefold()
                same_stem = any(path.stem == media.stem or path.name.startswith(media.stem + ".") for media in media_paths)
                if same_stem:
                    suffix = sidecar_suffix(Path(rel), media_paths)
                    target = f"{folder}/{safe_component(f'{title} ({year})')}{suffix}"
                    planned_for_unit.append((rel, target, "associated_sidecar"))
                    known_sidecars.add(rel)
                elif path.suffix.casefold() in ARTWORK_EXTENSIONS and stem in STANDARD_ARTWORK_STEMS:
                    marker = "" if stem == "movie" else f"-{safe_component(path.stem)}"
                    target = f"{folder}/{safe_component(f'{title} ({year})')}{marker}{path.suffix}"
                    planned_for_unit.append((rel, target, "associated_sidecar"))
                    known_sidecars.add(rel)
                else:
                    manual_sidecars.append({
                        "inventory_id": inventory_id, "path": rel,
                        "reason": "file in a single-unit movie folder is not a reliably recognized sidecar",
                    })

        for old_rel, new_rel, role in planned_for_unit:
            if old_rel in assigned_sources:
                raise RuntimeError(f"source assigned to multiple canonical rows: {old_rel}")
            assigned_sources.add(old_rel)
            old_path = root / old_rel
            if not old_path.is_file() or not os.access(old_path, os.R_OK):
                raise RuntimeError(f"active verified source missing/unreadable: {old_rel}")
            if old_rel == new_rel:
                already_canonical += 1
                continue
            info = old_path.stat()
            row_id = "R-" + hashlib.sha256(f"{inventory_id}\0{old_rel}\0{new_rel}".encode()).hexdigest()[:16].upper()
            candidates.append({
                "row_id": row_id, "operation_id": OPERATION_ID, "inventory_id": inventory_id,
                "stable_identity": f"IMDb:{identity['imdb_id']}", "path_role": role,
                "old_relative_path": old_rel, "new_relative_path": new_rel,
                "size": info.st_size, "expected_mtime_ns": info.st_mtime_ns,
                "expected_device": info.st_dev, "expected_inode": info.st_ino,
                "sha256": hashes.get(inventory_id, "") if role == "media" and len(media_rels) == 1 else "",
                "verified_title": title, "verified_year": year,
                "edition": row.get("edition_indicators", ""), "resolution": resolution,
                "video_codec": codec,
                "sidecar_association": "reliable inventory stem association" if role != "media" else "",
                "collision_status": "pending", "rollback_path": old_rel,
            })

    duplicate_active = {provider: ids for provider, ids in active_verified_ids.items() if len(ids) > 1}
    if duplicate_active:
        raise RuntimeError(f"post-quarantine one-copy invariant failed for {len(duplicate_active)} verified identities")

    sources = {row["old_relative_path"] for row in candidates}
    by_destination: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in candidates:
        by_destination[row["new_relative_path"]].append(row)
    blockers = []
    executable = []
    for destination, rows in sorted(by_destination.items()):
        collision = len(rows) > 1 or ((root / destination).exists() and destination not in sources)
        if collision:
            for row in rows:
                row["collision_status"] = "blocked collision"
                blockers.append({"row_id": row["row_id"], "old": row["old_relative_path"],
                                 "new": destination, "reason": "duplicate target or occupied unlisted target"})
        else:
            rows[0]["collision_status"] = "clear"
            executable.append(rows[0])

    planned_sources = {row["old_relative_path"] for row in executable}
    target_directories = {str(Path(row["new_relative_path"]).parent) for row in executable}
    remaining_files = []
    all_directories = []
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        all_directories.append(current_path.relative_to(root).as_posix())
        for name in files:
            rel = (current_path / name).relative_to(root).as_posix()
            if rel not in planned_sources:
                remaining_files.append(rel)
    cleanup = []
    for directory in sorted((d for d in all_directories if d != "."), key=lambda d: (-len(Path(d).parts), d)):
        prefix = directory.rstrip("/") + "/"
        if directory in target_directories or any(target.startswith(prefix) for target in target_directories):
            continue
        if any(path.startswith(prefix) for path in remaining_files):
            continue
        if any(row["new_relative_path"].startswith(prefix) for row in executable):
            continue
        info = (root / directory).stat()
        cleanup.append({"path": directory, "mode": info.st_mode, "mtime_ns": info.st_mtime_ns})

    manifest = {
        "schema_version": 1, "manifest_kind": "canonical-rename", "operation_id": OPERATION_ID,
        "source_root": str(root), "source_device": root.stat().st_dev,
        "row_count": len(executable), "total_bytes": sum(int(row["size"]) for row in executable),
        "already_canonical": already_canonical, "manual_review": manual,
        "manual_sidecars": manual_sidecars, "blockers": blockers,
        "cleanup_directories": cleanup, "rows": executable,
    }
    atomic_json(args.output_json, manifest)
    atomic_csv(args.output_csv, CSV_FIELDS, executable)
    print(json.dumps({"rows": len(executable), "already_canonical": already_canonical,
                      "manual_review": len(manual), "blockers": len(blockers)}, sort_keys=True))


if __name__ == "__main__":
    main()
