#!/usr/bin/env python3
"""Checkpointed exact-byte and confirmed same-movie duplicate analysis."""

from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import os
import signal
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from library_common import atomic_csv, atomic_json, movie_root, repo_root, title_key

SCHEMA_VERSION = 1
ANALYZER_VERSION = "1.0"
DEFAULT_CHECKPOINT = ".runtime/duplicate-analysis/checkpoint.json"
DEFAULT_BYTE_THRESHOLD = 1 << 30
DEFAULT_INTERVAL = 60.0
DEFAULT_CHUNK = 8 << 20

CANDIDATE_FIELDS = [
    "candidate_group", "inventory_id", "primary_media_path", "logical_size_bytes",
    "member_paths", "device_inode", "reason",
]
HASH_FIELDS = [
    "candidate_group", "inventory_id", "primary_media_path", "logical_size_bytes",
    "sha256", "hash_kind", "member_count", "device_inode", "hard_link_group",
]
VERSION_FIELDS = [
    "movie_identity", "inventory_id", "primary_media_path", "logical_size_bytes",
    "sha256", "selected_survivor_id", "selected_survivor_path", "relationship",
    "quarantine_class", "selection_reason",
]
MANUAL_FIELDS = [
    "review_group", "inventory_id", "primary_media_path", "local_title", "local_year",
    "identity_status", "candidate_provider_id", "reason",
]


class Interrupted(RuntimeError):
    """A deliberate or signalled interruption after a durable boundary."""


@dataclass(frozen=True)
class Unit:
    inventory_id: str
    primary_path: str
    member_paths: tuple[str, ...]
    logical_size: int
    row: dict[str, str]


class CheckpointStore:
    def __init__(self, path: Path, interval: float, byte_threshold: int):
        self.path = path
        self.lock_path = path.with_suffix(path.suffix + ".lock")
        self.interval = interval
        self.byte_threshold = byte_threshold
        self.last_save = time.monotonic()
        self.bytes_since_save = 0
        self.lock_fd: int | None = None

    def __enter__(self) -> "CheckpointStore":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_fd = os.open(self.lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(self.lock_fd)
            self.lock_fd = None
            raise SystemExit(f"checkpoint is locked by another analyzer: {self.lock_path}") from exc
        os.ftruncate(self.lock_fd, 0)
        os.write(self.lock_fd, f"pid={os.getpid()}\n".encode())
        os.fsync(self.lock_fd)
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self.lock_fd is not None:
            fcntl.flock(self.lock_fd, fcntl.LOCK_UN)
            os.close(self.lock_fd)

    def load(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            preserved = self.path.with_name(f"{self.path.name}.invalid-{int(time.time())}")
            self.path.replace(preserved)
            raise SystemExit(f"invalid checkpoint preserved at {preserved}: {exc}") from exc
        if value.get("checkpoint_schema") != SCHEMA_VERSION or value.get("analyzer_version") != ANALYZER_VERSION:
            preserved = self.path.with_name(f"{self.path.name}.incompatible-{int(time.time())}")
            self.path.replace(preserved)
            raise SystemExit(f"incompatible checkpoint preserved at {preserved}")
        return value

    def save(self, state: dict[str, Any]) -> None:
        state["checkpoint_timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, self.path)
        dir_fd = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        self.last_save = time.monotonic()
        self.bytes_since_save = 0

    def account(self, count: int) -> bool:
        self.bytes_since_save += count
        return self.bytes_since_save >= self.byte_threshold or time.monotonic() - self.last_save >= self.interval


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def units_from_inventory(rows: Iterable[dict[str, str]]) -> list[Unit]:
    units = []
    for row in rows:
        members = (row["primary_media_path"],) + tuple(p for p in row.get("additional_media_paths", "").split(";") if p)
        units.append(Unit(row["inventory_id"], row["primary_media_path"], members, int(row["size_bytes"]), row))
    return sorted(units, key=lambda item: (item.primary_path, item.inventory_id))


def stat_identity(root: Path, unit: Unit) -> list[dict[str, Any]]:
    result = []
    total = 0
    for rel in unit.member_paths:
        path = root / rel
        info = path.stat()
        if not path.is_file() or not os.access(path, os.R_OK):
            raise RuntimeError(f"unreadable or non-file media path: {rel}")
        total += info.st_size
        result.append({
            "path": rel, "size": info.st_size, "mtime_ns": info.st_mtime_ns,
            "device": info.st_dev, "inode": info.st_ino,
        })
    if total != unit.logical_size:
        raise RuntimeError(f"inventory size mismatch for {unit.inventory_id}: expected {unit.logical_size}, found {total}")
    return result


def inventory_fingerprint(units: list[Unit], identities: dict[str, list[dict[str, Any]]]) -> str:
    digest = hashlib.sha256()
    for unit in units:
        payload = {
            "inventory_id": unit.inventory_id, "logical_size": unit.logical_size,
            "members": identities[unit.inventory_id],
        }
        digest.update(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def source_identifier(root: Path) -> dict[str, Any]:
    info = root.stat()
    return {"resolved_path": str(root.resolve()), "device": info.st_dev, "inode": info.st_ino}


def empty_state(source: dict[str, Any], fingerprint: str, identities: dict[str, Any]) -> dict[str, Any]:
    return {
        "checkpoint_schema": SCHEMA_VERSION,
        "analyzer_version": ANALYZER_VERSION,
        "source_root": source,
        "candidate_set_fingerprint": fingerprint,
        "input_identities": identities,
        "hash_results": {},
        "comparison_results": {},
        "active_hash": None,
        "active_comparison": None,
        "completed_groups": [],
        "cumulative_verified_bytes": 0,
        "errors": [],
        "retry_state": {},
    }


def validate_resume(state: dict[str, Any], source: dict[str, Any], fingerprint: str,
                    identities: dict[str, Any]) -> None:
    if state.get("source_root") != source:
        raise SystemExit("checkpoint source-root identity differs; refusing resume")
    if state.get("candidate_set_fingerprint") != fingerprint:
        old = state.get("input_identities", {})
        changed = sorted(key for key in set(old) | set(identities) if old.get(key) != identities.get(key))
        raise SystemExit(f"candidate input identity changed; rebuild required: {', '.join(changed[:10])}")


def maybe_interrupt(state: dict[str, Any], store: CheckpointStore, stop: dict[str, bool],
                    stop_after: int | None) -> None:
    if stop["requested"] or (stop_after is not None and state["cumulative_verified_bytes"] >= stop_after):
        store.save(state)
        raise Interrupted("analysis interrupted after durable checkpoint")


def hash_unit(root: Path, unit: Unit, state: dict[str, Any], store: CheckpointStore,
              chunk_size: int, stop: dict[str, bool], stop_after: int | None,
              chunk_delay: float = 0) -> str:
    digest = hashlib.sha256()
    multipart = len(unit.member_paths) > 1
    for member_index, rel in enumerate(unit.member_paths):
        path = root / rel
        size = path.stat().st_size
        if multipart:
            digest.update(b"GACP-MEMBER\0" + member_index.to_bytes(4, "big") + size.to_bytes(8, "big"))
        offset = 0
        with path.open("rb", buffering=0) as handle:
            while True:
                chunk = handle.read(chunk_size)
                if not chunk:
                    break
                digest.update(chunk)
                offset += len(chunk)
                state["cumulative_verified_bytes"] += len(chunk)
                state["active_hash"] = {
                    "inventory_id": unit.inventory_id, "member_index": member_index,
                    "path": rel, "last_fully_verified_offset": offset,
                    "expected_size": size,
                }
                if store.account(len(chunk)):
                    store.save(state)
                maybe_interrupt(state, store, stop, stop_after)
                if chunk_delay:
                    time.sleep(chunk_delay)
        if offset != size:
            raise RuntimeError(f"short read while hashing {rel}: {offset} of {size}")
    result = digest.hexdigest()
    state["hash_results"][unit.inventory_id] = result
    state["active_hash"] = None
    store.save(state)
    return result


def compare_units(root: Path, left: Unit, right: Unit, pair_id: str, state: dict[str, Any],
                  store: CheckpointStore, chunk_size: int, stop: dict[str, bool],
                  stop_after: int | None, chunk_delay: float = 0) -> bool:
    active = state.get("active_comparison") or {}
    resume_member = 0
    resume_offset = 0
    if active.get("pair_id") == pair_id:
        resume_member = int(active.get("member_index", 0))
        resume_offset = int(active.get("last_fully_verified_offset", 0))
    if len(left.member_paths) != len(right.member_paths):
        state["comparison_results"][pair_id] = False
        store.save(state)
        return False
    for member_index, (left_rel, right_rel) in enumerate(zip(left.member_paths, right.member_paths)):
        left_size = (root / left_rel).stat().st_size
        right_size = (root / right_rel).stat().st_size
        if left_size != right_size:
            state["comparison_results"][pair_id] = False
            store.save(state)
            return False
        offset = resume_offset if member_index == resume_member else 0
        if member_index < resume_member:
            continue
        with (root / left_rel).open("rb", buffering=0) as left_handle, (root / right_rel).open("rb", buffering=0) as right_handle:
            left_handle.seek(offset)
            right_handle.seek(offset)
            while offset < left_size:
                amount = min(chunk_size, left_size - offset)
                left_chunk = left_handle.read(amount)
                right_chunk = right_handle.read(amount)
                if len(left_chunk) != amount or len(right_chunk) != amount:
                    raise RuntimeError(f"short read comparing {left_rel} and {right_rel}")
                if left_chunk != right_chunk:
                    state["comparison_results"][pair_id] = False
                    state["active_comparison"] = None
                    store.save(state)
                    return False
                offset += amount
                state["cumulative_verified_bytes"] += amount * 2
                state["active_comparison"] = {
                    "pair_id": pair_id, "left_id": left.inventory_id, "right_id": right.inventory_id,
                    "member_index": member_index, "left_path": left_rel, "right_path": right_rel,
                    "last_fully_verified_offset": offset, "expected_size": left_size,
                }
                if store.account(amount * 2):
                    store.save(state)
                maybe_interrupt(state, store, stop, stop_after)
                if chunk_delay:
                    time.sleep(chunk_delay)
        resume_offset = 0
    state["comparison_results"][pair_id] = True
    state["active_comparison"] = None
    store.save(state)
    return True


def score(unit: Unit) -> tuple[Any, ...]:
    row = unit.row
    pixels = 0
    for value in row.get("resolution", "").split(";"):
        try:
            width, height = value.split("x", 1)
            pixels = max(pixels, int(width) * int(height))
        except (ValueError, TypeError):
            pass
    codecs = row.get("video_codec", "").casefold().split(";")
    codec_rank = max(({"av1": 5, "hevc": 4, "h265": 4, "h264": 3, "mpeg4": 2}.get(c, 1) for c in codecs), default=0)
    edition_text = row.get("edition_indicators", "").casefold()
    edition_rank = max((rank for token, rank in {
        "final cut": 6, "director's cut": 5, "directors cut": 5, "extended": 4,
        "criterion": 3, "special edition": 2, "remastered": 2, "theatrical": 1,
    }.items() if token in edition_text), default=0)
    probe_evidence = int(bool(row.get("runtime_minutes") or row.get("resolution") or row.get("video_codec")))
    duration_fit = 0
    try:
        local_runtime = float(row.get("runtime_minutes", ""))
        provider_runtime = float(row.get("_provider_runtime", ""))
        duration_fit = max(0, 10_000 - int(abs(local_runtime - provider_runtime) * 100))
    except (TypeError, ValueError):
        pass
    sidecars = len([p for field in ("subtitle_paths", "local_metadata_paths") for p in row.get(field, "").split(";") if p])
    canonical = int(Path(unit.primary_path).parent.name.endswith(f"({row.get('release_year', '')})"))
    return (int(unit.logical_size > 0), probe_evidence, duration_fit, pixels, edition_rank, codec_rank,
            sidecars, unit.logical_size, canonical,
            tuple(-ord(c) for c in unit.primary_path))


def select_survivor(units: list[Unit]) -> Unit:
    return max(units, key=score)


def hard_link_map(candidates: list[Unit], identities: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
    groups: dict[tuple[int, int], list[str]] = defaultdict(list)
    for unit in candidates:
        if len(unit.member_paths) == 1:
            item = identities[unit.inventory_id][0]
            groups[(item["device"], item["inode"])].append(unit.inventory_id)
    result = {}
    index = 0
    for members in sorted(groups.values()):
        if len(members) > 1:
            index += 1
            for inventory_id in members:
                result[inventory_id] = f"HL-{index:05d}"
    return result


def export_outputs(output_root: Path, all_units: list[Unit], candidates_by_size: dict[int, list[Unit]],
                   identity_rows: list[dict[str, str]], identities: dict[str, list[dict[str, Any]]],
                   state: dict[str, Any]) -> dict[str, Any]:
    candidates = [unit for size in sorted(candidates_by_size) for unit in candidates_by_size[size]]
    hard_links = hard_link_map(candidates, identities)
    candidate_rows = []
    hash_rows = []
    groups_json = []
    exact_members: dict[str, tuple[str, str]] = {}
    group_number = 0
    for size in sorted(candidates_by_size):
        members = sorted(candidates_by_size[size], key=lambda u: u.primary_path)
        candidate_group = f"SIZE-{size}"
        for unit in members:
            ids = identities[unit.inventory_id]
            candidate_rows.append({
                "candidate_group": candidate_group, "inventory_id": unit.inventory_id,
                "primary_media_path": unit.primary_path, "logical_size_bytes": unit.logical_size,
                "member_paths": ";".join(unit.member_paths),
                "device_inode": ";".join(f"{x['device']}:{x['inode']}" for x in ids),
                "reason": "repeated logical byte size",
            })
            hash_rows.append({
                "candidate_group": candidate_group, "inventory_id": unit.inventory_id,
                "primary_media_path": unit.primary_path, "logical_size_bytes": unit.logical_size,
                "sha256": state["hash_results"][unit.inventory_id],
                "hash_kind": "file-sha256" if len(unit.member_paths) == 1 else "framed-multipart-sha256",
                "member_count": len(unit.member_paths),
                "device_inode": ";".join(f"{x['device']}:{x['inode']}" for x in ids),
                "hard_link_group": hard_links.get(unit.inventory_id, ""),
            })
        by_hash: dict[str, list[Unit]] = defaultdict(list)
        for unit in members:
            by_hash[state["hash_results"][unit.inventory_id]].append(unit)
        for digest, same_hash in sorted(by_hash.items()):
            if size == 0:
                continue
            if len(same_hash) < 2:
                continue
            survivor = select_survivor(same_hash)
            duplicates = []
            for other in sorted((u for u in same_hash if u != survivor), key=lambda u: u.primary_path):
                pair_id = hashlib.sha256(f"{survivor.inventory_id}\0{other.inventory_id}\0{digest}".encode()).hexdigest()[:20]
                if not state["comparison_results"].get(pair_id):
                    continue
                duplicates.append({
                    "inventory_id": other.inventory_id, "media_path": other.primary_path,
                    "member_paths": list(other.member_paths), "byte_comparison": "equal",
                    "hard_link_group": hard_links.get(other.inventory_id, ""),
                })
            if duplicates:
                group_number += 1
                group_id = f"EXACT-{group_number:05d}"
                groups_json.append({
                    "duplicate_group": group_id, "logical_size_bytes": size, "sha256": digest,
                    "hash_kind": "file-sha256" if len(survivor.member_paths) == 1 else "framed-multipart-sha256",
                    "survivor": {"inventory_id": survivor.inventory_id, "media_path": survivor.primary_path,
                                 "member_paths": list(survivor.member_paths)},
                    "duplicates": duplicates,
                })
                exact_members[survivor.inventory_id] = (group_id, digest)
                for item in duplicates:
                    exact_members[item["inventory_id"]] = (group_id, digest)

    units_by_id = {u.inventory_id: u for u in all_units}
    verified_by_provider: dict[str, list[Unit]] = defaultdict(list)
    id_by_inventory = {r["inventory_id"]: r for r in identity_rows}
    for identity in identity_rows:
        if identity.get("identity_status") == "verified" and identity.get("imdb_id") in {identity.get("imdb_id")} - {""}:
            unit = units_by_id.get(identity["inventory_id"])
            if unit:
                verified_by_provider[identity["imdb_id"]].append(unit)

    version_rows = []
    confirmed_survivors: dict[str, str] = {}
    for provider_id, members in sorted(verified_by_provider.items()):
        if len(members) < 2:
            continue
        complete_members = [unit for unit in members if unit.logical_size > 0]
        if not complete_members:
            continue
        survivor = select_survivor(complete_members)
        confirmed_survivors[provider_id] = survivor.inventory_id
        hashes = {u.inventory_id: state["hash_results"].get(u.inventory_id, "") for u in members}
        # One representative of every non-selected exact byte version is retained
        # in Keep_For_Later; redundant copies of that representative are Safe_To_Delete.
        representatives: dict[tuple[int, str], Unit] = {}
        for unit in sorted(members, key=lambda u: u.primary_path):
            key = (unit.logical_size, hashes[unit.inventory_id] or f"unhashed:{unit.inventory_id}")
            chosen = representatives.get(key)
            if chosen is None or score(unit) > score(chosen):
                representatives[key] = unit
        for unit in sorted(members, key=lambda u: u.primary_path):
            digest = hashes[unit.inventory_id]
            key = (unit.logical_size, digest or f"unhashed:{unit.inventory_id}")
            representative = representatives[key]
            if unit.inventory_id == survivor.inventory_id:
                relationship, quarantine = "selected active survivor", ""
            elif unit.inventory_id != representative.inventory_id:
                relationship, quarantine = "byte-identical extra copy", "Safe_To_Delete"
            else:
                relationship, quarantine = "byte-different same-movie version", "Keep_For_Later"
            version_rows.append({
                "movie_identity": f"IMDb:{provider_id}", "inventory_id": unit.inventory_id,
                "primary_media_path": unit.primary_path, "logical_size_bytes": unit.logical_size,
                "sha256": digest, "selected_survivor_id": survivor.inventory_id,
                "selected_survivor_path": survivor.primary_path, "relationship": relationship,
                "quarantine_class": quarantine,
                "selection_reason": "nonzero/readable probe evidence, provider-runtime fit, resolution, edition, codec, sidecars, size, canonical path, lexical tie-break",
            })

    # Any exact-byte group carrying multiple verified provider identities is an
    # identity contradiction. It overrides otherwise automatic provider-group
    # decisions for every affected row and requires manual review.
    verified_provider_for = {
        row["inventory_id"]: row.get("imdb_id", "")
        for row in identity_rows if row.get("identity_status") == "verified"
    }
    exact_conflicts: list[tuple[dict[str, Any], set[str]]] = []
    for group in groups_json:
        group_ids = [group["survivor"]["inventory_id"]] + [item["inventory_id"] for item in group["duplicates"]]
        providers = {verified_provider_for.get(inventory_id, "") for inventory_id in group_ids} - {""}
        if len(providers) > 1:
            exact_conflicts.append((group, providers))
    conflict_ids = {
        inventory_id
        for group, _ in exact_conflicts
        for inventory_id in [group["survivor"]["inventory_id"]] + [item["inventory_id"] for item in group["duplicates"]]
    }
    version_rows = [row for row in version_rows if row["inventory_id"] not in conflict_ids]

    # Exact groups without a conflicting provider identity still safely
    # identify redundant bytes; their group's selected survivor remains active.
    represented = {r["inventory_id"] for r in version_rows}
    for group in groups_json:
        group_ids = [group["survivor"]["inventory_id"]] + [item["inventory_id"] for item in group["duplicates"]]
        if any(inventory_id in conflict_ids for inventory_id in group_ids):
            continue
        survivor_id = group["survivor"]["inventory_id"]
        for item in group["duplicates"]:
            if item["inventory_id"] not in represented:
                unit = units_by_id[item["inventory_id"]]
                version_rows.append({
                    "movie_identity": f"ExactBytes:{group['sha256']}", "inventory_id": unit.inventory_id,
                    "primary_media_path": unit.primary_path, "logical_size_bytes": unit.logical_size,
                    "sha256": group["sha256"], "selected_survivor_id": survivor_id,
                    "selected_survivor_path": group["survivor"]["media_path"],
                    "relationship": "byte-identical extra copy", "quarantine_class": "Safe_To_Delete",
                    "selection_reason": "exact size, SHA-256, and chunked byte comparison; deterministic survivor",
                })

    possible: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for identity in identity_rows:
        if identity.get("identity_status") == "verified":
            continue
        key = (title_key(identity.get("local_title", "")), identity.get("local_year", ""))
        if key[0] and key[1]:
            possible[key].append(identity)
    manual_rows = []
    review_number = 0
    for unit in all_units:
        if unit.logical_size == 0:
            review_number += 1
            identity = id_by_inventory.get(unit.inventory_id, {})
            manual_rows.append({
                "review_group": f"REVIEW-{review_number:05d}", "inventory_id": unit.inventory_id,
                "primary_media_path": unit.primary_path, "local_title": identity.get("local_title", unit.row.get("normalized_title", "")),
                "local_year": identity.get("local_year", unit.row.get("release_year", "")),
                "identity_status": identity.get("identity_status", unit.row.get("identity_status", "")),
                "candidate_provider_id": identity.get("imdb_id", ""),
                "reason": "zero-byte/incomplete media cannot be an active survivor or automatic exact duplicate",
            })
    for group, providers in exact_conflicts:
        review_number += 1
        for inventory_id in [group["survivor"]["inventory_id"]] + [item["inventory_id"] for item in group["duplicates"]]:
            unit = units_by_id[inventory_id]
            identity = id_by_inventory.get(inventory_id, {})
            manual_rows.append({
                "review_group": f"REVIEW-{review_number:05d}", "inventory_id": inventory_id,
                "primary_media_path": unit.primary_path, "local_title": identity.get("local_title", ""),
                "local_year": identity.get("local_year", ""), "identity_status": identity.get("identity_status", ""),
                "candidate_provider_id": identity.get("imdb_id", ""),
                "reason": f"identical bytes conflict with multiple verified provider identities: {';'.join(sorted(providers))}",
            })
    for key, members in sorted(possible.items()):
        if len(members) < 2:
            continue
        review_number += 1
        for identity in members:
            manual_rows.append({
                "review_group": f"REVIEW-{review_number:05d}", "inventory_id": identity["inventory_id"],
                "primary_media_path": identity["primary_media_path"], "local_title": identity["local_title"],
                "local_year": identity["local_year"], "identity_status": identity["identity_status"],
                "candidate_provider_id": identity.get("imdb_id", ""),
                "reason": "repeated unverified title/year; no automatic quarantine",
            })

    atomic_csv(output_root / "analysis/duplicate_candidates.csv", CANDIDATE_FIELDS, candidate_rows)
    atomic_csv(output_root / "analysis/exact_duplicate_hashes.csv", HASH_FIELDS, hash_rows)
    atomic_json(output_root / "analysis/exact_duplicate_groups.json", groups_json)
    atomic_csv(output_root / "analysis/same_movie_distinct_versions.csv", VERSION_FIELDS, version_rows)
    atomic_csv(output_root / "analysis/manual_duplicate_review.csv", MANUAL_FIELDS, manual_rows)
    return {
        "candidate_units": len(candidates), "candidate_bytes": sum(u.logical_size for u in candidates),
        "exact_groups": len(groups_json), "exact_extra_units": sum(len(g["duplicates"]) for g in groups_json),
        "hard_link_paths": len(hard_links), "confirmed_identity_groups": len(confirmed_survivors),
        "confirmed_identity_extras": sum(1 for r in version_rows if r["quarantine_class"]),
        "safe_to_delete_units": sum(r["quarantine_class"] == "Safe_To_Delete" for r in version_rows),
        "keep_for_later_units": sum(r["quarantine_class"] == "Keep_For_Later" for r in version_rows),
        "manual_review_rows": len(manual_rows),
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    root = args.source_root.resolve() if args.source_root else movie_root()
    rows = read_csv(args.inventory)
    identity_rows = read_csv(args.identities)
    identity_by_id = {row["inventory_id"]: row for row in identity_rows}
    for row in rows:
        identity = identity_by_id.get(row["inventory_id"], {})
        row["_provider_runtime"] = identity.get("imdb_runtime_minutes", "")
    units = units_from_inventory(rows)
    by_size: dict[int, list[Unit]] = defaultdict(list)
    for unit in units:
        by_size[unit.logical_size].append(unit)
    candidates_by_size = {size: members for size, members in by_size.items() if len(members) > 1}
    candidates = [unit for members in candidates_by_size.values() for unit in members]
    identities = {unit.inventory_id: stat_identity(root, unit) for unit in candidates}
    fingerprint = inventory_fingerprint(candidates, identities)
    source = source_identifier(root)
    stop = {"requested": False}

    def request_stop(signum: int, frame: object) -> None:
        del signum, frame
        stop["requested"] = True

    old_handlers = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with CheckpointStore(args.checkpoint, args.checkpoint_interval, args.checkpoint_byte_threshold) as store:
            loaded = store.load() if args.resume else None
            if loaded:
                validate_resume(loaded, source, fingerprint, identities)
                state = loaded
            else:
                if args.checkpoint.exists() and not args.resume:
                    raise SystemExit(f"checkpoint exists; use --resume or select a new checkpoint: {args.checkpoint}")
                state = empty_state(source, fingerprint, identities)
                store.save(state)

            for size in sorted(candidates_by_size):
                # Complete and confirm one size group at a time. This preserves
                # deterministic ordering while allowing immediate comparisons
                # to reuse recently read filesystem cache.
                for unit in sorted(candidates_by_size[size], key=lambda u: u.primary_path):
                    if unit.inventory_id in state["hash_results"]:
                        continue
                    print(f"hash {unit.inventory_id} {unit.logical_size} {unit.primary_path}", flush=True)
                    hash_unit(root, unit, state, store, args.chunk_size, stop, args.stop_after_bytes,
                              args.chunk_delay)
                by_hash: dict[str, list[Unit]] = defaultdict(list)
                for unit in candidates_by_size[size]:
                    by_hash[state["hash_results"][unit.inventory_id]].append(unit)
                for digest, members in sorted(by_hash.items()):
                    if len(members) < 2:
                        continue
                    survivor = select_survivor(members)
                    for other in sorted((u for u in members if u != survivor), key=lambda u: u.primary_path):
                        pair_id = hashlib.sha256(f"{survivor.inventory_id}\0{other.inventory_id}\0{digest}".encode()).hexdigest()[:20]
                        if pair_id in state["comparison_results"]:
                            continue
                        print(f"compare {survivor.inventory_id} {other.inventory_id}", flush=True)
                        compare_units(root, survivor, other, pair_id, state, store, args.chunk_size, stop,
                                      args.stop_after_bytes, args.chunk_delay)
                group_key = f"SIZE-{size}"
                if group_key not in state["completed_groups"]:
                    state["completed_groups"].append(group_key)
                    store.save(state)

            summary = export_outputs(args.output_root, units, candidates_by_size, identity_rows, identities, state)
            state["final_summary"] = summary
            state["complete"] = True
            store.save(state)
            return summary
    finally:
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", type=Path, default=repo_root() / "inventory/movie_inventory.csv")
    parser.add_argument("--identities", type=Path, default=repo_root() / "inventory/movie_identity_verification.csv")
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--output-root", type=Path, default=repo_root())
    parser.add_argument("--checkpoint", type=Path, default=repo_root() / DEFAULT_CHECKPOINT)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--checkpoint-interval", type=float, default=DEFAULT_INTERVAL)
    parser.add_argument("--checkpoint-byte-threshold", type=int, default=DEFAULT_BYTE_THRESHOLD)
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK)
    parser.add_argument("--stop-after-bytes", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--chunk-delay", type=float, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.chunk_size <= 0 or args.checkpoint_byte_threshold <= 0 or args.checkpoint_interval <= 0:
        parser.error("chunk/checkpoint thresholds must be positive")
    return args


def main() -> None:
    try:
        summary = run(parse_args())
    except Interrupted as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(75) from exc
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
