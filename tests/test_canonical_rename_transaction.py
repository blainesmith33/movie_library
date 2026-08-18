from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
APPLY = REPO / "scripts/apply_canonical_renames.py"
ROLLBACK = REPO / "scripts/rollback_canonical_renames.py"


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


if __name__ == "__main__":
    unittest.main()
