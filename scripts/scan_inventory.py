#!/usr/bin/env python3
"""Enumerate and ffprobe movie media without writing to the source tree."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from library_common import (
    EDITION_RE, INVENTORY_FIELDS, MEDIA_EXTENSIONS, METADATA_EXTENSIONS,
    PART_RE, SUBTITLE_EXTENSIONS, atomic_csv, atomic_json, inventory_id,
    is_extra, is_pruned_dir, movie_root, parsed_title_year, repo_root, state_db,
    title_key,
)


def init_db(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS media (
            rel_path TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL, device INTEGER NOT NULL, inode INTEGER NOT NULL,
            title TEXT, year TEXT, original_folder TEXT, original_filename TEXT,
            edition TEXT, multipart TEXT, subtitles TEXT, metadata TEXT,
            probe_status TEXT NOT NULL DEFAULT 'pending', probe_json TEXT,
            probe_error TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    db.commit()


def enumerate_source(root: Path, db: sqlite3.Connection) -> tuple[int, int, list[str]]:
    present: set[str] = set()
    excluded: list[str] = []
    sidecars: dict[Path, list[Path]] = defaultdict(list)
    candidates: list[tuple[Path, os.stat_result]] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not is_pruned_dir(d))
        current_path = Path(current)
        for name in sorted(files):
            path = current_path / name
            rel = path.relative_to(root)
            ext = path.suffix.casefold()
            if ext in SUBTITLE_EXTENSIONS | METADATA_EXTENSIONS:
                sidecars[path.parent].append(path)
            if ext not in MEDIA_EXTENSIONS:
                continue
            if is_extra(rel):
                excluded.append(rel.as_posix())
                continue
            try:
                info = path.stat()
            except OSError as exc:
                excluded.append(f"{rel.as_posix()} [stat failed: {exc}]")
                continue
            candidates.append((path, info))

    folder_media: Counter[Path] = Counter(path.parent for path, _ in candidates)
    for path, info in candidates:
        rel = path.relative_to(root)
        rel_s = rel.as_posix()
        present.add(rel_s)
        title, year, _ = parsed_title_year(rel)
        local = sidecars.get(path.parent, [])
        same_stem = [p for p in local if p.stem == path.stem or p.stem.startswith(path.stem + ".")]
        subs = sorted(p.relative_to(root).as_posix() for p in same_stem if p.suffix.casefold() in SUBTITLE_EXTENSIONS)
        metadata = sorted(p.relative_to(root).as_posix() for p in same_stem if p.suffix.casefold() in METADATA_EXTENSIONS)
        edition_match = EDITION_RE.search(path.stem + " " + path.parent.name)
        edition = edition_match.group(1) if edition_match else ""
        parts = []
        part_match = PART_RE.search(path.stem)
        if part_match:
            parts.append(f"{part_match.group(1).lower()} {part_match.group(2)}")
        if "video_ts" in {part.casefold() for part in rel.parts}:
            parts.append("DVD structure")
        if path.suffix.casefold() == ".iso":
            parts.append("disc image")
        if folder_media[path.parent] > 1:
            parts.append(f"{folder_media[path.parent]} media files in folder")
        old = db.execute("SELECT size_bytes,mtime_ns,probe_status FROM media WHERE rel_path=?", (rel_s,)).fetchone()
        unchanged = old and old[0] == info.st_size and old[1] == info.st_mtime_ns and old[2] in {"ok", "error"}
        next_status = old[2] if unchanged else "pending"
        db.execute("""
            INSERT INTO media(rel_path,size_bytes,mtime_ns,device,inode,title,year,
              original_folder,original_filename,edition,multipart,subtitles,metadata,probe_status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(rel_path) DO UPDATE SET
              size_bytes=excluded.size_bytes,mtime_ns=excluded.mtime_ns,device=excluded.device,
              inode=excluded.inode,title=excluded.title,year=excluded.year,
              original_folder=excluded.original_folder,original_filename=excluded.original_filename,
              edition=excluded.edition,multipart=excluded.multipart,subtitles=excluded.subtitles,
              metadata=excluded.metadata,probe_status=excluded.probe_status,
              probe_json=CASE WHEN excluded.probe_status IN ('ok','error') THEN media.probe_json ELSE NULL END,
              probe_error=CASE WHEN excluded.probe_status IN ('ok','error') THEN media.probe_error ELSE NULL END,
              updated_at=CURRENT_TIMESTAMP
        """, (
            rel_s, info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino,
            title, year, rel.parent.as_posix() if rel.parent.as_posix() != "." else "",
            rel.name, edition, "; ".join(parts), ";".join(subs), ";".join(metadata),
            next_status,
        ))
    if present:
        placeholders = ",".join("?" for _ in present)
        db.execute(f"DELETE FROM media WHERE rel_path NOT IN ({placeholders})", tuple(sorted(present)))
    else:
        db.execute("DELETE FROM media")
    db.commit()
    return len(candidates), sum(info.st_size for _, info in candidates), excluded


def run_probe(root: Path, db: sqlite3.Connection, limit: int | None) -> None:
    query = "SELECT rel_path FROM media WHERE probe_status = 'pending' ORDER BY rel_path"
    rows = db.execute(query).fetchall()
    if limit is not None:
        rows = rows[:limit]
    total = len(rows)
    for index, row in enumerate(rows, 1):
        rel = row[0]
        command = [
            "ffprobe", "-v", "error", "-show_entries",
            "format=format_name,duration:stream=index,codec_type,codec_name,width,height",
            "-of", "json", str(root / rel),
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
            if result.returncode == 0:
                payload = json.loads(result.stdout or "{}")
                db.execute("UPDATE media SET probe_status='ok',probe_json=?,probe_error=NULL,updated_at=CURRENT_TIMESTAMP WHERE rel_path=?", (json.dumps(payload, separators=(",", ":")), rel))
            else:
                error = (result.stderr or f"ffprobe exited {result.returncode}").strip()[-4000:]
                db.execute("UPDATE media SET probe_status='error',probe_error=?,updated_at=CURRENT_TIMESTAMP WHERE rel_path=?", (error, rel))
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            db.execute("UPDATE media SET probe_status='error',probe_error=?,updated_at=CURRENT_TIMESTAMP WHERE rel_path=?", (str(exc), rel))
        db.commit()
        if index == 1 or index % 100 == 0 or index == total:
            print(f"probed {index}/{total}", flush=True)


def probe_fields(raw: str | None) -> tuple[str, str, str, str]:
    if not raw:
        return "", "", "", ""
    data = json.loads(raw)
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    duration = ""
    try:
        duration = f"{float(fmt.get('duration')) / 60:.2f}"
    except (TypeError, ValueError):
        pass
    width, height = video.get("width"), video.get("height")
    resolution = f"{width}x{height}" if width and height else ""
    return fmt.get("format_name", ""), duration, resolution, video.get("codec_name", "")


def multipart_base(title: str) -> str:
    return PART_RE.sub(" ", title).strip(" ._-")


def grouped_rows(db: sqlite3.Connection) -> list[list[sqlite3.Row]]:
    """Group explicit parts while preserving distinct copies and encodes."""
    rows = list(db.execute("SELECT * FROM media ORDER BY rel_path"))
    consumed: set[str] = set()
    groups: list[list[sqlite3.Row]] = []
    local: dict[tuple[str, str, str], list[sqlite3.Row]] = defaultdict(list)
    explicit_singletons: list[sqlite3.Row] = []
    for row in rows:
        match = PART_RE.search(Path(row["rel_path"]).stem)
        if match:
            key = (str(Path(row["rel_path"]).parent), title_key(multipart_base(row["title"] or "")), row["year"] or "")
            local[key].append(row)
    for members in local.values():
        indexes = {PART_RE.search(Path(row["rel_path"]).stem).group(2) for row in members}
        if len(members) > 1 and len(indexes) == len(members):
            groups.append(sorted(members, key=lambda row: row["rel_path"]))
            consumed.update(row["rel_path"] for row in members)
        else:
            explicit_singletons.extend(members)

    # Join explicit parts stored in sibling folders only when year/base agree and
    # each part number occurs once. Repeated complete sets remain distinct copies.
    cross: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    for row in explicit_singletons:
        if row["rel_path"] not in consumed:
            cross[(title_key(multipart_base(row["title"] or "")), row["year"] or "")].append(row)
    for members in cross.values():
        indexes = [PART_RE.search(Path(row["rel_path"]).stem).group(2) for row in members]
        if len(members) > 1 and len(set(indexes)) == len(members):
            groups.append(sorted(members, key=lambda row: row["rel_path"]))
            consumed.update(row["rel_path"] for row in members)

    # A DVD VIDEO_TS structure represents one movie, not one record per VOB.
    dvd: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        rel = Path(row["rel_path"])
        lowered = [part.casefold() for part in rel.parts]
        if row["rel_path"] not in consumed and "video_ts" in lowered:
            index = lowered.index("video_ts")
            dvd[Path(*rel.parts[:index]).as_posix()].append(row)
    for members in dvd.values():
        groups.append(sorted(members, key=lambda row: row["rel_path"]))
        consumed.update(row["rel_path"] for row in members)

    groups.extend([[row] for row in rows if row["rel_path"] not in consumed])
    return sorted(groups, key=lambda members: members[0]["rel_path"])


def export(root: Path, db: sqlite3.Connection, candidate_count: int, candidate_bytes: int, excluded: list[str]) -> None:
    out = []
    for members in grouped_rows(db):
        row = members[0]
        paths = [member["rel_path"] for member in members]
        details = [probe_fields(member["probe_json"]) for member in members]
        formats = sorted({detail[0] or Path(member["rel_path"]).suffix.lstrip(".").casefold() for member, detail in zip(members, details)})
        runtimes = [float(detail[1]) for detail in details if detail[1]]
        resolutions = sorted({detail[2] for detail in details if detail[2]})
        codecs = sorted({detail[3] for detail in details if detail[3]})
        title = multipart_base(row["title"] or "") if len(members) > 1 else row["title"]
        has_identity = bool(title and row["year"])
        out.append({
            "inventory_id": inventory_id("|".join(paths)),
            "normalized_title": title or "",
            "release_year": row["year"] or "",
            "original_folder": row["original_folder"] or "",
            "original_filename": row["original_filename"],
            "primary_media_path": row["rel_path"],
            "additional_media_paths": ";".join(paths[1:]),
            "size_bytes": sum(member["size_bytes"] for member in members),
            "format": ";".join(formats),
            "runtime_minutes": f"{sum(runtimes):.2f}" if runtimes else "",
            "resolution": ";".join(resolutions),
            "video_codec": ";".join(codecs),
            "edition_indicators": row["edition"] or "",
            "multipart_disc_indicators": "; ".join(filter(None, [member["multipart"] for member in members])),
            "subtitle_paths": ";".join(filter(None, [member["subtitles"] for member in members])),
            "local_metadata_paths": ";".join(filter(None, [member["metadata"] for member in members])),
            "identity_status": "probable" if has_identity else "unidentified",
            "identification_confidence": "path title and year parsed" if has_identity else "insufficient path evidence",
            "unresolved_ambiguity": "awaiting reputable metadata verification" if has_identity else "title or year missing",
            "imdb_id": "", "genres": "", "imdb_rating": "", "imdb_rating_votes": "",
        })
    atomic_csv(repo_root() / "inventory/movie_inventory.csv", INVENTORY_FIELDS, out)
    atomic_json(repo_root() / "inventory/movie_inventory.json", out)
    errors = list(db.execute("SELECT rel_path,probe_error FROM media WHERE probe_status='error' ORDER BY rel_path"))
    root_prefix = str(root) + os.sep
    error_lines = [f"{row[0]}\t{(row[1] or '').replace(root_prefix, '${MOVIE_LIBRARY_ROOT}/')}" for row in errors]
    (repo_root() / "logs/scan_errors.log").write_text("\n".join(error_lines) + ("\n" if error_lines else ""), encoding="utf-8")
    stats = os.statvfs(root)
    source_stat = root.stat()
    probe_successes = db.execute("SELECT COUNT(*) FROM media WHERE probe_status='ok'").fetchone()[0]
    formats = Counter((Path(row["primary_media_path"]).suffix.casefold() or "[none]") for row in out)
    report = [
        "# Movie library scan report", "", "## Source validation", "",
        "- Configured source: `${MOVIE_LIBRARY_ROOT}` (absolute value retained only in ignored `.env`)",
        "- Source type: directly attached filesystem mount, verified before scanning",
        "- Access used: read-only", f"- Filesystem device number: `{source_stat.st_dev}`",
        f"- Filesystem block size: `{stats.f_frsize}` bytes", "- Output repository: current `movie_library` repository", "",
        "## Inventory results", "", f"- Probable primary media records: **{len(out):,}**",
        f"- Primary logical bytes: **{sum(int(row['size_bytes']) for row in out):,}**",
        f"- Pre-probe candidate files: **{candidate_count:,}** ({candidate_bytes:,} bytes)",
        f"- Multipart/disc sets consolidated: **{sum(1 for row in out if row['additional_media_paths']):,}**",
        f"- Companion media paths within those sets: **{candidate_count - len(out):,}**",
        f"- Header inspection successes: **{probe_successes:,}**",
        f"- Header inspection errors: **{len(errors):,}**", f"- Explicit extras excluded: **{len(excluded):,}**", "",
        "### Primary records by extension", "", "| Extension | Count |", "|---|---:|",
    ]
    report.extend(f"| {ext or '[none]'} | {count:,} |" for ext, count in sorted(formats.items()))
    report.extend(["", "## Exclusions and limitations", "", "Trash/system directories were pruned. Artwork, subtitles, playlists, and metadata sidecars were not counted as movies. Header failures remain in the inventory with extension-derived format and are logged in `logs/scan_errors.log`.", ""])
    if excluded:
        report.extend(["Explicitly excluded probable extras:", ""] + [f"- `{item}`" for item in excluded] + [""])
    (repo_root() / "reports/scan_report.md").write_text("\n".join(report), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="probe only N pending files (for testing/resume)")
    args = parser.parse_args()
    root = movie_root()
    db = state_db()
    init_db(db)
    count, size, excluded = enumerate_source(root, db)
    print(f"enumerated {count} probable primary files ({size} bytes)", flush=True)
    run_probe(root, db, args.limit)
    export(root, db, count, size, excluded)


if __name__ == "__main__":
    main()
