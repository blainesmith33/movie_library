from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
APPLY = REPO / "scripts/apply_canonical_renames.py"
ROLLBACK = REPO / "scripts/rollback_canonical_renames.py"
BUILDER = REPO / "scripts/build_canonical_rename_manifest.py"


def write_csv(path: Path, fields: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class CanonicalRenameTransactionTests(unittest.TestCase):
    def fixture(self, base: Path) -> tuple[Path, Path, list[dict], dict[str, bytes]]:
        root = base / "movies"
        root.mkdir()
        payloads = {"A/a.mkv": b"content-a", "B/b.mkv": b"content-b", "C/c.mp4": b"content-c"}
        for rel, payload in payloads.items():
            path = root / rel
            path.parent.mkdir()
            path.write_bytes(payload)
        mapping = {"A/a.mkv": "B/b.mkv", "B/b.mkv": "A/a.mkv", "C/c.mp4": "Canonical C (2002)/Canonical C (2002).mp4"}
        rows = []
        for index, (old, new) in enumerate(mapping.items(), 1):
            info = (root / old).stat()
            rows.append({
                "row_id": f"R-{index}", "operation_id": "rename-op", "inventory_id": f"MOV-{index}",
                "stable_identity": f"IMDb:tt{index}", "path_role": "media",
                "old_relative_path": old, "new_relative_path": new, "size": info.st_size,
                "expected_mtime_ns": info.st_mtime_ns, "expected_device": info.st_dev,
                "expected_inode": info.st_ino, "sha256": "", "verified_title": f"Title {index}",
                "verified_year": "2000", "collision_status": "clear", "rollback_path": old,
            })
        manifest = {
            "schema_version": 1, "manifest_kind": "canonical-rename", "operation_id": "rename-op",
            "source_root": str(root), "source_device": root.stat().st_dev, "row_count": len(rows),
            "total_bytes": sum(row["size"] for row in rows), "already_canonical": 0,
            "manual_review": [], "blockers": [], "cleanup_directories": [], "rows": rows,
        }
        path = base / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return root, path, rows, payloads

    def apply_command(self, manifest: Path, journal: Path, *extra: str) -> list[str]:
        return [sys.executable, str(APPLY), "--manifest", str(manifest), "--journal", str(journal),
                "--skip-hash-revalidation", *extra]

    def test_cycle_interruption_resume_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            root, manifest, rows, payloads = self.fixture(base)
            journal = base / "apply.jsonl"
            dry = subprocess.run(self.apply_command(manifest, journal, "--dry-run"), capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            interrupted = subprocess.run(self.apply_command(manifest, journal, "--execute", "--stop-after", "1"),
                                         capture_output=True, text=True)
            self.assertNotEqual(interrupted.returncode, 0)
            resumed = subprocess.run(self.apply_command(manifest, journal, "--execute", "--resume"),
                                     capture_output=True, text=True)
            self.assertEqual(resumed.returncode, 0, resumed.stderr)
            for row in rows:
                self.assertEqual((root / row["new_relative_path"]).read_bytes(), payloads[row["old_relative_path"]])

            rollback_journal = base / "rollback.jsonl"
            rollback_interrupted = subprocess.run([
                sys.executable, str(ROLLBACK), "--manifest", str(manifest), "--journal", str(journal),
                "--rollback-journal", str(rollback_journal), "--execute", "--stop-after", "1",
            ], capture_output=True, text=True)
            self.assertNotEqual(rollback_interrupted.returncode, 0)
            rollback_resumed = subprocess.run([
                sys.executable, str(ROLLBACK), "--manifest", str(manifest), "--journal", str(journal),
                "--rollback-journal", str(rollback_journal), "--execute", "--resume",
            ], capture_output=True, text=True)
            self.assertEqual(rollback_resumed.returncode, 0, rollback_resumed.stderr)
            for old, payload in payloads.items():
                self.assertEqual((root / old).read_bytes(), payload)

    def test_occupied_unlisted_destination_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            root, manifest_path, rows, _ = self.fixture(base)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            occupied = root / "occupied.mkv"
            occupied.write_bytes(b"preserve")
            manifest["rows"][2]["new_relative_path"] = "occupied.mkv"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            result = subprocess.run(self.apply_command(manifest_path, base / "journal", "--dry-run"),
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(occupied.read_bytes(), b"preserve")

    def test_builder_includes_reliable_artwork_and_reports_unknown_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            root = base / "movies"
            folder = root / "Old Name"
            folder.mkdir(parents=True)
            (folder / "Movie.mkv").write_bytes(b"movie")
            (folder / "Movie.en.srt").write_text("subtitle", encoding="utf-8")
            (folder / "poster.jpg").write_bytes(b"art")
            (folder / "notes.txt").write_text("unknown", encoding="utf-8")
            inventory = base / "inventory.csv"
            write_csv(inventory, [
                "inventory_id", "primary_media_path", "additional_media_paths", "subtitle_paths",
                "local_metadata_paths", "resolution", "video_codec", "edition_indicators",
            ], [{
                "inventory_id": "MOV-1", "primary_media_path": "Old Name/Movie.mkv",
                "additional_media_paths": "", "subtitle_paths": "Old Name/Movie.en.srt",
                "local_metadata_paths": "", "resolution": "1920x1080", "video_codec": "h264",
                "edition_indicators": "",
            }])
            identities = base / "identities.csv"
            write_csv(identities, [
                "inventory_id", "primary_media_path", "identity_status", "imdb_id", "official_title", "official_year",
            ], [{"inventory_id": "MOV-1", "primary_media_path": "Old Name/Movie.mkv",
                 "identity_status": "verified", "imdb_id": "tt1", "official_title": "Official Movie",
                 "official_year": "2000"}])
            decisions = base / "decisions.csv"
            write_csv(decisions, ["inventory_id", "quarantine_class"],
                      [{"inventory_id": "MOV-1", "quarantine_class": ""}])
            hashes = base / "hashes.csv"
            write_csv(hashes, ["inventory_id", "sha256"], [{"inventory_id": "MOV-1", "sha256": ""}])
            manual_duplicates = base / "manual.csv"
            write_csv(manual_duplicates, ["inventory_id", "reason"], [])
            output_json = base / "rename.json"
            output_csv = base / "rename.csv"
            result = subprocess.run([
                sys.executable, str(BUILDER), "--source-root", str(root), "--inventory", str(inventory),
                "--identities", str(identities), "--decisions", str(decisions), "--hashes", str(hashes),
                "--manual-duplicates", str(manual_duplicates),
                "--output-json", str(output_json), "--output-csv", str(output_csv),
            ], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads(output_json.read_text(encoding="utf-8"))
            destinations = {row["new_relative_path"] for row in manifest["rows"]}
            self.assertIn("Official Movie (2000)/Official Movie (2000) [1080p] [H.264].mkv", destinations)
            self.assertIn("Official Movie (2000)/Official Movie (2000).en.srt", destinations)
            self.assertIn("Official Movie (2000)/Official Movie (2000)-poster.jpg", destinations)
            self.assertEqual(manifest["manual_sidecars"][0]["path"], "Old Name/notes.txt")


if __name__ == "__main__":
    unittest.main()
