from __future__ import annotations

import csv
import json
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/analyze_duplicates.py"


def write_csv(path: Path, fields: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class DuplicateAnalyzerTests(unittest.TestCase):
    def fixture(self, base: Path) -> tuple[Path, Path, Path, int]:
        source = base / "movies"
        source.mkdir()
        payloads = {
            "Alpha (2000)/alpha-a.mkv": b"AAAABBBBCCCCDDDDEEEEFFFF",
            "Alpha copy/alpha-b.mkv": b"AAAABBBBCCCCDDDDEEEEFFFF",
            "Alpha encode/alpha-c.mkv": b"111122223333444455556666",
            "Alpha small/alpha-d.mp4": b"smaller-version",
            "Maybe One/maybe-1.mkv": b"maybe-one",
            "Maybe Two/maybe-2.mkv": b"maybe-two-is-different",
        }
        for rel, data in payloads.items():
            path = source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        inventory_fields = [
            "inventory_id", "primary_media_path", "additional_media_paths", "size_bytes",
            "normalized_title", "release_year", "resolution", "video_codec",
            "subtitle_paths", "local_metadata_paths",
        ]
        inventory_rows = []
        for index, (rel, data) in enumerate(payloads.items(), 1):
            inventory_rows.append({
                "inventory_id": f"MOV-{index}", "primary_media_path": rel,
                "additional_media_paths": "", "size_bytes": len(data),
                "normalized_title": "Alpha" if index <= 4 else "Maybe",
                "release_year": "2000" if index <= 4 else "2001",
                "resolution": "1920x1080" if index == 3 else "1280x720",
                "video_codec": "hevc" if index == 3 else "h264",
                "subtitle_paths": "", "local_metadata_paths": "",
            })
        inventory = base / "inventory.csv"
        write_csv(inventory, inventory_fields, inventory_rows)
        identity_fields = [
            "inventory_id", "primary_media_path", "local_title", "local_year",
            "identity_status", "imdb_id",
        ]
        identity_rows = []
        for index, rel in enumerate(payloads, 1):
            identity_rows.append({
                "inventory_id": f"MOV-{index}", "primary_media_path": rel,
                "local_title": "Alpha" if index <= 4 else "Maybe",
                "local_year": "2000" if index <= 4 else "2001",
                "identity_status": "verified" if index <= 4 else "ambiguous",
                "imdb_id": "tt0000001" if index <= 4 else "",
            })
        identities = base / "identities.csv"
        write_csv(identities, identity_fields, identity_rows)
        candidate_hash_bytes = len(payloads["Alpha (2000)/alpha-a.mkv"]) * 3
        return source, inventory, identities, candidate_hash_bytes

    def command(self, source: Path, inventory: Path, identities: Path,
                output: Path, checkpoint: Path, *extra: str) -> list[str]:
        return [
            sys.executable, str(SCRIPT), "--source-root", str(source),
            "--inventory", str(inventory), "--identities", str(identities),
            "--output-root", str(output), "--checkpoint", str(checkpoint),
            "--chunk-size", "4", "--checkpoint-byte-threshold", "8",
            "--checkpoint-interval", "3600", *extra,
        ]

    def test_interrupted_comparison_resumes_to_identical_results(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            source, inventory, identities, hash_bytes = self.fixture(base)
            uninterrupted = base / "uninterrupted"
            resumed = base / "resumed"
            result = subprocess.run(self.command(source, inventory, identities, uninterrupted,
                                                  base / "full.json"), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            interrupted = subprocess.run(
                self.command(source, inventory, identities, resumed, base / "resume.json",
                             "--stop-after-bytes", str(hash_bytes + 8)),
                capture_output=True, text=True,
            )
            self.assertEqual(interrupted.returncode, 75, interrupted.stderr)
            checkpoint = json.loads((base / "resume.json").read_text(encoding="utf-8"))
            self.assertIsNotNone(checkpoint["active_comparison"])
            self.assertGreater(checkpoint["active_comparison"]["last_fully_verified_offset"], 0)
            self.assertEqual(checkpoint["comparison_results"], {})
            completed = subprocess.run(
                self.command(source, inventory, identities, resumed, base / "resume.json", "--resume"),
                capture_output=True, text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            for rel in [
                "analysis/duplicate_candidates.csv", "analysis/exact_duplicate_hashes.csv",
                "analysis/exact_duplicate_groups.json", "analysis/same_movie_distinct_versions.csv",
                "analysis/manual_duplicate_review.csv",
            ]:
                self.assertEqual((uninterrupted / rel).read_bytes(), (resumed / rel).read_bytes(), rel)

    def test_changed_input_is_detected_on_resume(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            source, inventory, identities, _ = self.fixture(base)
            command = self.command(source, inventory, identities, base / "out", base / "resume.json",
                                   "--stop-after-bytes", "4")
            interrupted = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(interrupted.returncode, 75, interrupted.stderr)
            changed = source / "Alpha copy/alpha-b.mkv"
            changed.write_bytes(b"Z" + changed.read_bytes()[1:])
            resumed = subprocess.run(
                self.command(source, inventory, identities, base / "out", base / "resume.json", "--resume"),
                capture_output=True, text=True,
            )
            self.assertNotEqual(resumed.returncode, 0)
            self.assertIn("candidate input identity changed", resumed.stderr)

    def test_sigterm_saves_boundary_and_releases_lock(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            source, inventory, identities, _ = self.fixture(base)
            checkpoint = base / "signal.json"
            command = self.command(source, inventory, identities, base / "out", checkpoint,
                                   "--chunk-delay", "0.02")
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if checkpoint.exists():
                    try:
                        state = json.loads(checkpoint.read_text(encoding="utf-8"))
                    except json.JSONDecodeError:
                        pass
                    else:
                        if state.get("active_hash") or state.get("active_comparison"):
                            break
                time.sleep(0.01)
            else:
                self.fail("analyzer did not reach a checkpointed active boundary")
            process.send_signal(signal.SIGTERM)
            _, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 75, stderr)
            state = json.loads(checkpoint.read_text(encoding="utf-8"))
            self.assertTrue(state["active_hash"] or state["active_comparison"])
            resumed = subprocess.run(
                self.command(source, inventory, identities, base / "out", checkpoint, "--resume"),
                capture_output=True, text=True,
            )
            self.assertEqual(resumed.returncode, 0, resumed.stderr)

    def test_exact_bytes_with_conflicting_provider_ids_override_automatic_actions(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            source, inventory, identities, _ = self.fixture(base)
            with identities.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
                fields = list(rows[0])
            rows[1]["imdb_id"] = "tt0000002"
            write_csv(identities, fields, rows)
            output = base / "out"
            result = subprocess.run(self.command(source, inventory, identities, output, base / "checkpoint.json"),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with (output / "analysis/same_movie_distinct_versions.csv").open(encoding="utf-8", newline="") as handle:
                decisions = list(csv.DictReader(handle))
            affected = {"MOV-1", "MOV-2"}
            self.assertFalse(affected & {row["inventory_id"] for row in decisions})
            with (output / "analysis/manual_duplicate_review.csv").open(encoding="utf-8", newline="") as handle:
                manual = list(csv.DictReader(handle))
            conflict_rows = [row for row in manual if "conflict with multiple verified provider identities" in row["reason"]]
            self.assertEqual({row["inventory_id"] for row in conflict_rows}, affected)


if __name__ == "__main__":
    unittest.main()
