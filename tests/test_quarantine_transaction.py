from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
QUARANTINE = REPO / "scripts/quarantine_duplicates.py"
ROLLBACK = REPO / "scripts/rollback_quarantine.py"


class QuarantineTransactionTests(unittest.TestCase):
    def fixture(self, base: Path) -> tuple[Path, Path, Path, list[dict]]:
        source = base / "movies"
        quarantine = base / "Quarantine"
        source.mkdir()
        (quarantine / "Safe_To_Delete").mkdir(parents=True)
        (quarantine / "Keep_For_Later").mkdir()
        rows = []
        for index, rel in enumerate(["A/a.mkv", "B/b.mkv"], 1):
            path = source / rel
            path.parent.mkdir()
            path.write_bytes((f"payload-{index}" * 4).encode())
            info = path.stat()
            destination_rel = f"Safe_To_Delete/op/MOV-{index}/{rel}"
            rows.append({
                "row_id": f"Q-{index}", "operation_id": "op", "quarantine_class": "Safe_To_Delete",
                "inventory_id": f"MOV-{index}", "movie_identity": "ExactBytes:test",
                "source_relative_path": rel, "source_absolute_path": str(path),
                "destination_relative_path": destination_rel,
                "destination_absolute_path": str(quarantine / destination_rel),
                "path_role": "media", "size": info.st_size, "expected_mtime_ns": info.st_mtime_ns,
                "expected_inode": info.st_ino, "expected_device": info.st_dev, "sha256": "",
                "byte_comparison": "equal", "identity_evidence": "fixture",
                "selected_survivor_id": "SURVIVOR", "selected_survivor_path": "survivor.mkv",
                "reason": "byte-identical extra copy", "associated_sidecars": "",
                "rollback_destination": str(path),
            })
        (source / "survivor.mkv").write_bytes(b"survivor")
        manifest = {
            "schema_version": 1, "manifest_kind": "duplicate-quarantine", "operation_id": "op",
            "source_root": str(source), "source_device": source.stat().st_dev,
            "quarantine_root": str(quarantine), "quarantine_device": quarantine.stat().st_dev,
            "quarantine_classes": {"Safe_To_Delete": str(quarantine / "Safe_To_Delete"),
                                   "Keep_For_Later": str(quarantine / "Keep_For_Later")},
            "row_count": len(rows), "total_bytes": sum(row["size"] for row in rows), "rows": rows,
        }
        manifest_path = base / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return source, quarantine, manifest_path, rows

    def quarantine_command(self, manifest: Path, journal: Path, *extra: str) -> list[str]:
        return [sys.executable, str(QUARANTINE), "--manifest", str(manifest),
                "--journal", str(journal), "--skip-hash-revalidation", *extra]

    def test_dry_run_interruption_resume_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            source, quarantine, manifest, rows = self.fixture(base)
            journal = base / "journal.jsonl"
            dry = subprocess.run(self.quarantine_command(manifest, journal, "--dry-run"),
                                 capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertFalse(journal.exists())
            self.assertTrue((source / rows[0]["source_relative_path"]).exists())
            interrupted = subprocess.run(self.quarantine_command(manifest, journal, "--execute", "--stop-after", "1"),
                                         capture_output=True, text=True)
            self.assertNotEqual(interrupted.returncode, 0)
            self.assertEqual(len(journal.read_text(encoding="utf-8").splitlines()), 1)
            resumed = subprocess.run(self.quarantine_command(manifest, journal, "--execute", "--resume"),
                                     capture_output=True, text=True)
            self.assertEqual(resumed.returncode, 0, resumed.stderr)
            for row in rows:
                self.assertFalse(Path(row["source_absolute_path"]).exists())
                self.assertTrue(Path(row["destination_absolute_path"]).exists())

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
            for row in rows:
                self.assertTrue(Path(row["source_absolute_path"]).exists())
                self.assertFalse(Path(row["destination_absolute_path"]).exists())
                self.assertEqual(Path(row["source_absolute_path"]).read_bytes(),
                                 (f"payload-{row['inventory_id'][-1]}" * 4).encode())

    def test_collision_stops_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            _, _, manifest, rows = self.fixture(base)
            collision = Path(rows[0]["destination_absolute_path"])
            collision.parent.mkdir(parents=True)
            collision.write_bytes(b"do-not-overwrite")
            result = subprocess.run(self.quarantine_command(manifest, base / "journal", "--dry-run"),
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(collision.read_bytes(), b"do-not-overwrite")


if __name__ == "__main__":
    unittest.main()
