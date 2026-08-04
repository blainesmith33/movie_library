#!/usr/bin/env python3
"""Shared, dependency-free helpers for the read-only movie inventory."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Iterable, Mapping

MEDIA_EXTENSIONS = {
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".mpg", ".mpeg",
    ".wmv", ".ts", ".m2ts", ".vob", ".iso", ".flv",
}
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup"}
METADATA_EXTENSIONS = {".nfo", ".xml", ".json"}
PRUNED_DIRS = {"system volume information", "lost+found", "$recycle.bin"}
EXTRA_DIRS = {"extras", "special features", "featurettes", "trailers", "samples", "interviews"}
EXTRA_RE = re.compile(
    r"(?:^|[._ -])(sample|trailer|featurette|interview|behind[ ._-]*the[ ._-]*scenes|deleted[ ._-]*scene)(?:$|[._ -])",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"^(?P<title>.+?)\s*[\[(](?P<year>18\d{2}|19\d{2}|20\d{2}|2100)[\])]", re.IGNORECASE)
LOOSE_YEAR_RE = re.compile(r"^(?P<title>.+?)[ ._\-(\[]+(?P<year>18\d{2}|19\d{2}|20\d{2}|2100)(?:$|[ ._\-)\]])", re.IGNORECASE)
PART_RE = re.compile(r"(?:^|[ ._\-])(cd|disc|disk|part|pt)[ ._\-]*([0-9]{1,2})(?:$|[ ._\-])", re.IGNORECASE)
EDITION_RE = re.compile(
    r"\b(extended(?: edition| cut)?|director'?s cut|unrated|theatrical cut|final cut|special edition|remastered|criterion)\b",
    re.IGNORECASE,
)

INVENTORY_FIELDS = [
    "inventory_id", "normalized_title", "release_year", "original_folder",
    "original_filename", "primary_media_path", "size_bytes", "format",
    "additional_media_paths",
    "runtime_minutes", "resolution", "video_codec", "edition_indicators",
    "multipart_disc_indicators", "subtitle_paths", "local_metadata_paths",
    "identity_status", "identification_confidence", "unresolved_ambiguity",
    "imdb_id", "genres", "imdb_rating", "imdb_rating_votes",
]


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def movie_root() -> Path:
    load_dotenv(repo_root() / ".env")
    value = os.environ.get("MOVIE_LIBRARY_ROOT")
    if not value:
        raise SystemExit("MOVIE_LIBRARY_ROOT is not set; create ignored .env from .env.example")
    root = Path(value).resolve()
    if not root.is_dir() or not os.access(root, os.R_OK):
        raise SystemExit(f"MOVIE_LIBRARY_ROOT is not a readable directory: {root}")
    return root


def state_db() -> sqlite3.Connection:
    work = repo_root() / ".work"
    work.mkdir(exist_ok=True)
    db = sqlite3.connect(work / "task0001.sqlite", timeout=60)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    return db


def is_pruned_dir(name: str) -> bool:
    lowered = name.casefold()
    return lowered in PRUNED_DIRS or lowered.startswith(".trash-")


def is_extra(rel: Path) -> bool:
    if any(part.casefold() in EXTRA_DIRS for part in rel.parts[:-1]):
        return True
    # A feature whose filename repeats its movie folder is not an interview
    # extra merely because the actual movie title starts with "Interview".
    if len(rel.parts) > 1 and rel.stem.casefold() == rel.parent.name.casefold():
        return False
    return bool(EXTRA_RE.search(rel.stem))


def parsed_title_year(rel: Path) -> tuple[str, str, str]:
    candidates = [rel.stem]
    if len(rel.parts) > 1:
        candidates.extend([rel.parent.name, rel.parts[0]])
    for value in candidates:
        match = YEAR_RE.match(value) or LOOSE_YEAR_RE.match(value)
        if match:
            return clean_display_title(match.group("title")), match.group("year"), value
    return clean_display_title(rel.stem), "", candidates[0]


def clean_display_title(value: str) -> str:
    value = re.sub(r"[._]+", " ", value).strip(" -")
    article = re.match(r"^(.*),\s*(The|A|An)$", value, re.IGNORECASE)
    if article:
        value = f"{article.group(2)} {article.group(1)}"
    return re.sub(r"\s+", " ", value).strip()


def title_key(value: str) -> str:
    value = clean_display_title(value).casefold().replace("&", " and ")
    value = re.sub(r"\bthe\b", " ", value)
    return re.sub(r"[^a-z0-9]+", "", value)


def inventory_id(rel_path: str) -> str:
    digest = hashlib.sha1(rel_path.encode("utf-8"), usedforsecurity=False).hexdigest()[:12].upper()
    return f"MOV-{digest}"


def atomic_csv(path: Path, fields: list[str], rows: Iterable[Mapping[str, object]]) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    with temp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(path)


def atomic_json(path: Path, value: object) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)
