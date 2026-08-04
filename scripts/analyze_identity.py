#!/usr/bin/env python3
"""Verify inventory identities against official IMDb non-commercial datasets."""

from __future__ import annotations

import argparse
import csv
import difflib
import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from library_common import (
    INVENTORY_FIELDS, PART_RE, atomic_csv, atomic_json, repo_root, title_key,
)

IDENTITY_FIELDS = [
    "inventory_id", "primary_media_path", "local_title", "local_year",
    "identity_status", "imdb_id", "official_title", "official_year",
    "title_type", "match_method", "evidence_source", "local_runtime_minutes",
    "imdb_runtime_minutes", "genres", "imdb_rating", "imdb_rating_votes",
    "identification_confidence", "unresolved_ambiguity",
]
MISMATCH_FIELDS = [
    "inventory_id", "primary_media_path", "local_title", "local_year",
    "candidate_title", "candidate_year", "imdb_id", "reason",
]
RENAME_FIELDS = [
    "inventory_id", "action_type", "current_path", "proposed_path",
    "verified_by", "collision_status", "notes",
]
COLLISION_FIELDS = ["proposed_path", "inventory_ids", "current_paths", "reason"]
DRAMA_FIELDS = [
    "inventory_id", "title", "year", "imdb_id", "drama_classification",
    "genres", "runtime_minutes", "imdb_rating", "imdb_rating_votes",
    "primary_media_path", "edition_indicators", "duplicate_group_ids",
]

ALLOWED_TYPES = {"movie", "tvMovie", "tvMiniSeries", "tvSpecial", "video"}
TYPE_RANK = {"movie": 0, "tvMovie": 1, "tvMiniSeries": 2, "tvSpecial": 3, "video": 4}
UNSAFE_RE = re.compile(r"[<>:\"/\\|?*\x00-\x1f]")


def read_inventory() -> list[dict[str, str]]:
    with (repo_root() / "inventory/movie_inventory.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load_basics(path: Path, wanted_years: set[int]) -> tuple[dict[tuple[int, str], list[dict]], dict[int, list[dict]]]:
    exact: dict[tuple[int, str], list[dict]] = defaultdict(list)
    by_year: dict[int, list[dict]] = defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        for raw in reader:
            if raw["titleType"] not in ALLOWED_TYPES or raw["isAdult"] == "1":
                continue
            year_text = raw["startYear"]
            if not year_text.isdigit() or int(year_text) not in wanted_years:
                continue
            year = int(year_text)
            runtime = int(raw["runtimeMinutes"]) if raw["runtimeMinutes"].isdigit() else None
            item = {
                "imdb_id": raw["tconst"], "title_type": raw["titleType"],
                "primary_title": raw["primaryTitle"], "original_title": raw["originalTitle"],
                "year": year, "runtime": runtime,
                "genres": "" if raw["genres"] == r"\N" else raw["genres"],
            }
            keys = {title_key(raw["primaryTitle"]), title_key(raw["originalTitle"])} - {""}
            if not keys:
                continue
            item["keys"] = keys
            by_year[year].append(item)
            for key in keys:
                exact[(year, key)].append(item)
    return exact, by_year


def load_ratings(path: Path, wanted_ids: set[str]) -> dict[str, tuple[str, str]]:
    values = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        for row in reader:
            if row["tconst"] in wanted_ids:
                values[row["tconst"]] = (row["averageRating"], row["numVotes"])
    return values


def runtime_distance(row: dict[str, str], candidate: dict) -> float:
    try:
        local = float(row["runtime_minutes"])
    except (TypeError, ValueError):
        return 9999
    if candidate["runtime"] is None:
        return 9998
    return abs(local - candidate["runtime"])


def select_match(row: dict[str, str], exact: dict, by_year: dict, ratings: dict) -> tuple[str, dict | None, str, str]:
    local_key = title_key(row["normalized_title"])
    year_text = row["release_year"]
    if not local_key or not year_text.isdigit():
        return "unidentified", None, "no lookup", "local title or year is missing"
    year = int(year_text)
    matches = exact.get((year, local_key), [])
    if matches:
        def rank(item: dict) -> tuple:
            rating = ratings.get(item["imdb_id"], ("", "0"))
            votes = int(rating[1]) if rating[1].isdigit() else 0
            return (runtime_distance(row, item), TYPE_RANK.get(item["title_type"], 9), -votes, item["imdb_id"])
        ordered = sorted(matches, key=rank)
        best = ordered[0]
        if len(ordered) == 1:
            return "verified", best, "exact normalized title and year", ""
        best_distance = runtime_distance(row, best)
        next_distance = runtime_distance(row, ordered[1])
        if best_distance <= 10 and next_distance - best_distance >= 4:
            return "verified", best, "exact title/year; runtime disambiguated", ""
        return "ambiguous", best, "multiple exact title/year matches", "; ".join(item["imdb_id"] for item in ordered[:5])

    # Fuzzy candidates are review hints only, never automatic verification.
    scored = []
    for candidate_year in (year, year - 1, year + 1):
        for item in by_year.get(candidate_year, []):
            score = max(difflib.SequenceMatcher(None, local_key, key).ratio() for key in item["keys"])
            if score >= 0.78:
                scored.append((score, -runtime_distance(row, item), item))
    scored.sort(key=lambda value: (value[0], value[1], value[2]["imdb_id"]), reverse=True)
    if not scored:
        return "unidentified", None, "no credible IMDb dataset match", "no title/year candidate met the review threshold"
    best_score, _, best = scored[0]
    runner = scored[1][0] if len(scored) > 1 else 0
    if best_score >= 0.94 and best_score - runner >= 0.03:
        if best["year"] != year:
            return "mismatch suspected", best, f"high title similarity {best_score:.3f}; year differs", f"local year {year}, candidate year {best['year']}"
        return "probable", best, f"fuzzy title/year similarity {best_score:.3f}", "manual confirmation required"
    return "ambiguous", best, f"fuzzy candidate similarity {best_score:.3f}", "multiple or weak candidates require manual review"


def safe_component(value: str) -> str:
    value = UNSAFE_RE.sub(" - ", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return value or "Untitled"


def codec_label(value: str) -> str:
    mapping = {"h264": "H.264", "hevc": "H.265", "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2", "vc1": "VC-1", "vp9": "VP9", "av1": "AV1"}
    values = [mapping.get(item, item.upper()) for item in value.split(";") if item]
    return "; ".join(values)


def resolution_label(value: str) -> str:
    heights = []
    for item in value.split(";"):
        match = re.match(r"\d+x(\d+)$", item)
        if match:
            heights.append(int(match.group(1)))
    if not heights:
        return ""
    height = max(heights)
    standards = [(2160, "2160p"), (1440, "1440p"), (1080, "1080p"), (720, "720p"), (576, "576p"), (480, "480p")]
    return min(standards, key=lambda item: abs(item[0] - height))[1]


def media_paths(row: dict[str, str]) -> list[str]:
    return [row["primary_media_path"]] + [path for path in row["additional_media_paths"].split(";") if path]


def drama_classification(genres: str) -> str:
    values = set(genres.split(",")) if genres else set()
    if "Drama" not in values:
        return "not principally drama"
    if values == {"Drama"}:
        return "drama clearly primary"
    strong_companions = {"Biography", "History", "Music", "Musical", "Romance", "Sport", "War"}
    if len(values) == 2 and (values - {"Drama"}) <= strong_companions:
        return "drama strong co-primary"
    return "drama secondary"


def duplicate_memberships() -> dict[str, list[str]]:
    path = repo_root() / "analysis/exact_duplicate_groups.json"
    if not path.exists():
        return defaultdict(list)
    groups = json.loads(path.read_text(encoding="utf-8"))
    values: dict[str, list[str]] = defaultdict(list)
    for group in groups:
        values[group["survivor"]["media_path"]].append(group["duplicate_group"])
        for item in group["duplicates"]:
            values[item["media_path"]].append(group["duplicate_group"])
    return values


def write_outputs(rows: list[dict[str, str]], decisions: list[dict], dataset_label: str) -> None:
    identity_rows = []
    mismatch_rows = []
    manual_rows = []
    rename_rows = []
    drama_rows = []
    duplicates = duplicate_memberships()
    existing = {path for row in rows for path in media_paths(row)}

    for row, decision in zip(rows, decisions):
        status, candidate, method, ambiguity = decision["status"], decision["candidate"], decision["method"], decision["ambiguity"]
        official_title = candidate["primary_title"] if candidate else ""
        official_year = str(candidate["year"]) if candidate else ""
        rating, votes = decision["rating"]
        identity = {
            "inventory_id": row["inventory_id"], "primary_media_path": row["primary_media_path"],
            "local_title": row["normalized_title"], "local_year": row["release_year"],
            "identity_status": status, "imdb_id": candidate["imdb_id"] if candidate else "",
            "official_title": official_title, "official_year": official_year,
            "title_type": candidate["title_type"] if candidate else "", "match_method": method,
            "evidence_source": dataset_label, "local_runtime_minutes": row["runtime_minutes"],
            "imdb_runtime_minutes": candidate["runtime"] if candidate and candidate["runtime"] is not None else "",
            "genres": candidate["genres"] if candidate else "", "imdb_rating": rating,
            "imdb_rating_votes": votes, "identification_confidence": "high" if status == "verified" else ("medium" if status == "probable" else "low"),
            "unresolved_ambiguity": ambiguity,
        }
        identity_rows.append(identity)
        if status == "mismatch suspected":
            mismatch_rows.append({
                "inventory_id": row["inventory_id"], "primary_media_path": row["primary_media_path"],
                "local_title": row["normalized_title"], "local_year": row["release_year"],
                "candidate_title": official_title, "candidate_year": official_year,
                "imdb_id": identity["imdb_id"], "reason": method,
            })
        if status != "verified":
            manual_rows.append(identity)

        if status == "verified":
            row["normalized_title"] = official_title
            row["release_year"] = official_year
            row["identity_status"] = status
            row["identification_confidence"] = "IMDb exact title/year match"
            row["unresolved_ambiguity"] = ""
            row["imdb_id"] = identity["imdb_id"]
            row["genres"] = identity["genres"]
            row["imdb_rating"] = rating
            row["imdb_rating_votes"] = votes

            folder = safe_component(f"{official_title} ({official_year})")
            resolution = resolution_label(row["resolution"])
            codec = codec_label(row["video_codec"])
            for current in media_paths(row):
                path = Path(current)
                qualifiers = []
                edition = row["edition_indicators"].strip()
                if edition:
                    qualifiers.append(edition.title())
                part = PART_RE.search(path.stem)
                if part:
                    qualifiers.append(f"{part.group(1).title()} {part.group(2)}")
                if resolution:
                    qualifiers.append(resolution)
                if codec:
                    qualifiers.append(codec)
                brackets = "".join(f" [{safe_component(value)}]" for value in qualifiers)
                target = f"{folder}/{safe_component(f'{official_title} ({official_year})')}{brackets}{path.suffix}"
                rename_rows.append({
                    "inventory_id": row["inventory_id"], "action_type": "media",
                    "current_path": current, "proposed_path": target,
                    "verified_by": f"IMDb {identity['imdb_id']}", "collision_status": "pending collision check", "notes": "proposal only",
                })
            for sidecar_field in ("subtitle_paths", "local_metadata_paths"):
                for current in filter(None, row[sidecar_field].split(";")):
                    current_path = Path(current)
                    target = f"{folder}/{safe_component(f'{official_title} ({official_year})')}{current_path.suffix}"
                    rename_rows.append({
                        "inventory_id": row["inventory_id"], "action_type": "associated sidecar",
                        "current_path": current, "proposed_path": target,
                        "verified_by": f"reliable stem association; IMDb {identity['imdb_id']}",
                        "collision_status": "pending collision check", "notes": "proposal only",
                    })
            drama_rows.append({
                "inventory_id": row["inventory_id"], "title": official_title, "year": official_year,
                "imdb_id": identity["imdb_id"], "drama_classification": drama_classification(identity["genres"]),
                "genres": identity["genres"], "runtime_minutes": identity["imdb_runtime_minutes"] or row["runtime_minutes"],
                "imdb_rating": rating, "imdb_rating_votes": votes,
                "primary_media_path": row["primary_media_path"], "edition_indicators": row["edition_indicators"],
                "duplicate_group_ids": ";".join(duplicates.get(row["primary_media_path"], [])),
            })
        else:
            row["identity_status"] = status
            row["identification_confidence"] = identity["identification_confidence"]
            row["unresolved_ambiguity"] = ambiguity
            if candidate:
                row["imdb_id"] = candidate["imdb_id"]
                row["genres"] = candidate["genres"]
                row["imdb_rating"] = rating
                row["imdb_rating_votes"] = votes

    targets: dict[str, list[dict]] = defaultdict(list)
    for item in rename_rows:
        targets[item["proposed_path"]].append(item)
    collision_rows = []
    for target, items in targets.items():
        source_paths = {item["current_path"] for item in items}
        collision = len(items) > 1 or (target in existing and target not in source_paths)
        status = "blocked collision" if collision else ("already canonical" if len(items) == 1 and items[0]["current_path"] == target else "clear proposal")
        for item in items:
            item["collision_status"] = status
        if collision:
            collision_rows.append({
                "proposed_path": target, "inventory_ids": ";".join(sorted({item["inventory_id"] for item in items})),
                "current_paths": ";".join(sorted(source_paths)), "reason": "multiple proposals or existing path would occupy target",
            })

    atomic_csv(repo_root() / "inventory/movie_identity_verification.csv", IDENTITY_FIELDS, identity_rows)
    atomic_csv(repo_root() / "analysis/title_mismatches.csv", MISMATCH_FIELDS, mismatch_rows)
    atomic_csv(repo_root() / "analysis/manual_title_review.csv", IDENTITY_FIELDS, manual_rows)
    atomic_csv(repo_root() / "analysis/naming_collisions.csv", COLLISION_FIELDS, collision_rows)
    atomic_csv(repo_root() / "plans/proposed_rename_plan.csv", RENAME_FIELDS, rename_rows)
    atomic_csv(repo_root() / "inventory/drama_catalog.csv", DRAMA_FIELDS, drama_rows)
    atomic_csv(repo_root() / "inventory/movie_inventory.csv", INVENTORY_FIELDS, rows)
    atomic_json(repo_root() / "inventory/movie_inventory.json", rows)

    status_counts = Counter(row["identity_status"] for row in identity_rows)
    clear = sum(row["collision_status"] == "clear proposal" for row in rename_rows)
    blocked = sum(row["collision_status"] == "blocked collision" for row in rename_rows)
    plan = [
        "# Proposed movie naming plan", "", "> Evidence-only proposal. TASK-0001 does not authorize applying any rename.", "",
        "## Identity verification", "", f"- Evidence source: {dataset_label}",
    ]
    plan.extend(f"- {status}: **{status_counts.get(status, 0):,}**" for status in ["verified", "probable", "ambiguous", "unidentified", "mismatch suspected"])
    plan.extend([
        "", "## Rename proposal", "", f"- Verified media/sidecar rows assessed: **{len(rename_rows):,}**",
        f"- Clear proposals: **{clear:,}**", f"- Already canonical: **{sum(row['collision_status'] == 'already canonical' for row in rename_rows):,}**",
        f"- Blocked by collision: **{blocked:,}**", f"- Unverified inventory records held for manual review: **{len(manual_rows):,}**", "",
        "The detailed proposal is `plans/proposed_rename_plan.csv`. Collision rows are never overwrite instructions. Review `analysis/naming_collisions.csv` and `analysis/manual_title_review.csv` before any future approval.", "",
        "## Approval gate", "", "No rename, folder move, sidecar rename, or reorganization may occur until a later task explicitly approves a reviewed subset. TASK-0001 stops here.", "",
    ])
    (repo_root() / "plans/proposed_rename_plan.md").write_text("\n".join(plan), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--imdb-basics", required=True, type=Path)
    parser.add_argument("--imdb-ratings", required=True, type=Path)
    args = parser.parse_args()
    rows = read_inventory()
    years = {int(row["release_year"]) for row in rows if row["release_year"].isdigit()}
    wanted_years = years | {year - 1 for year in years} | {year + 1 for year in years}
    print(f"streaming IMDb basics for {len(wanted_years)} relevant years", flush=True)
    exact, by_year = load_basics(args.imdb_basics, wanted_years)
    candidate_ids = {item["imdb_id"] for items in by_year.values() for item in items}
    print(f"loaded {sum(map(len, by_year.values()))} relevant title records; streaming ratings", flush=True)
    ratings = load_ratings(args.imdb_ratings, candidate_ids)
    decisions = []
    for index, row in enumerate(rows, 1):
        status, candidate, method, ambiguity = select_match(row, exact, by_year, ratings)
        rating = ratings.get(candidate["imdb_id"], ("", "")) if candidate else ("", "")
        decisions.append({"status": status, "candidate": candidate, "method": method, "ambiguity": ambiguity, "rating": rating})
        if index % 500 == 0:
            print(f"matched {index}/{len(rows)}", flush=True)
    label = "IMDb non-commercial datasets (title.basics.tsv.gz and title.ratings.tsv.gz), retrieved 2026-08-04"
    write_outputs(rows, decisions, label)
    print("identity states:", dict(Counter(item["status"] for item in decisions)), flush=True)


if __name__ == "__main__":
    main()
