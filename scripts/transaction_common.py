#!/usr/bin/env python3
"""Shared no-overwrite rename, identity, manifest, and journal primitives."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

AT_FDCWD = -100
RENAME_NOREPLACE = 1


def path_identity(path: Path) -> dict[str, Any]:
    info = path.stat()
    return {
        "size": info.st_size, "mtime_ns": info.st_mtime_ns, "device": info.st_dev,
        "inode": info.st_ino, "mode": info.st_mode,
    }


def same_identity(actual: dict[str, Any], expected: dict[str, Any], *, after_rename: bool = False) -> bool:
    keys = ["size", "device", "inode"] if after_rename else ["size", "mtime_ns", "device", "inode"]
    return all(int(actual[key]) == int(expected[key]) for key in keys if key in expected and expected[key] not in (None, ""))


def rename_noreplace(source: Path, destination: Path) -> None:
    """Atomically rename without ever replacing an existing destination."""
    libc = ctypes.CDLL(None, use_errno=True)
    function = getattr(libc, "renameat2", None)
    if function is None:
        raise RuntimeError("renameat2(RENAME_NOREPLACE) is unavailable; refusing unsafe fallback")
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    result = function(AT_FDCWD, os.fsencode(source), AT_FDCWD, os.fsencode(destination), RENAME_NOREPLACE)
    if result != 0:
        error = ctypes.get_errno()
        if error == errno.EEXIST:
            raise FileExistsError(error, os.strerror(error), str(destination))
        raise OSError(error, os.strerror(error), f"{source} -> {destination}")


def fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def append_journal(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(event)
    payload.setdefault("journaled_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    encoded = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        written = 0
        while written < len(encoded):
            written += os.write(fd, encoded[written:])
        os.fsync(fd)
    finally:
        os.close(fd)
    fsync_directory(path.parent)


def read_journal(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    with path.open("rb") as handle:
        for number, raw in enumerate(handle, 1):
            if not raw.endswith(b"\n"):
                raise RuntimeError(f"journal has a partial trailing record at line {number}: {path}")
            try:
                events.append(json.loads(raw))
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"invalid journal JSON at line {number}: {path}") from exc
    return events


def load_manifest(path: Path, expected_kind: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("schema_version") != 1 or value.get("manifest_kind") != expected_kind:
        raise RuntimeError(f"unexpected manifest schema/kind: {path}")
    if not value.get("operation_id") or not isinstance(value.get("rows"), list):
        raise RuntimeError(f"manifest lacks operation_id or rows: {path}")
    return value


def ensure_unique_rows(rows: Iterable[dict[str, Any]]) -> None:
    row_ids: set[str] = set()
    sources: set[str] = set()
    destinations: set[str] = set()
    for row in rows:
        row_id = row.get("row_id")
        source = row.get("source_relative_path") or row.get("old_relative_path")
        destination = row.get("destination_relative_path") or row.get("new_relative_path")
        if not row_id or not source or not destination:
            raise RuntimeError("manifest row lacks row_id/source/destination")
        if row_id in row_ids or source in sources or destination in destinations:
            raise RuntimeError(f"duplicate row/source/destination in manifest: {row_id}")
        row_ids.add(row_id)
        sources.add(source)
        destinations.add(destination)
