#!/usr/bin/env python3
"""
Anion Phase 10: Triage & Maintenance — Test Suite

Tests: schema, triage scan, exact duplicates, near duplicates, cleanup,
       trash system, undo system, safety, coordinator integration,
       configuration, integration.
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Add system dir to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from system.anion_ct import EventLogger

# Phase 10 imports
from system.anion_triage import (
    TriageEngine,
    DeduplicationEngine,
    CleanupPlanner,
    TrashManager,
    UndoManager,
    _classify_file,
    _is_temp_file,
    _is_safe_path,
    _file_sha256,
    _perceptual_hash,
    _hamming_distance,
    load_config,
    save_config,
    DEFAULT_CONFIG,
    TRASH_DIR,
)


class _TestBase(unittest.TestCase):
    """Base class with logger, test directories, and cleanup."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="anion_p10_test_")
        self.db_path = os.path.join(self.test_dir, "test_events.db")
        self.logger = EventLogger(
            db_path=self.db_path,
            jsonl_path=None,
            enable_metrics=False,
        )
        # Create test subdirectories
        self.scan_dir = os.path.join(self.test_dir, "scan_root")
        os.makedirs(self.scan_dir, exist_ok=True)

        self.trash_dir = os.path.join(self.test_dir, "trash")
        os.makedirs(self.trash_dir, exist_ok=True)

    def tearDown(self):
        try:
            shutil.rmtree(self.test_dir)
        except Exception:
            pass

    def _create_file(self, rel_path: str, content: str = "test content") -> str:
        """Create a test file under scan_dir."""
        full_path = os.path.join(self.scan_dir, rel_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w") as f:
            f.write(content)
        return full_path

    def _create_binary_file(self, rel_path: str, data: bytes) -> str:
        """Create a binary test file under scan_dir."""
        full_path = os.path.join(self.scan_dir, rel_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "wb") as f:
            f.write(data)
        return full_path


# ── Schema Tests ──

class TestSchema(unittest.TestCase):
    """Verify Phase 10 database tables are created."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="anion_schema_test_")
        self.db_path = os.path.join(self.test_dir, "test.db")
        self.logger = EventLogger(
            db_path=self.db_path,
            jsonl_path=None,
            enable_metrics=False,
        )

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_triage_scans_table_exists(self):
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='triage_scans'")
            self.assertIsNotNone(cur.fetchone(), "triage_scans table missing")

    def test_triage_file_cache_table_exists(self):
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='triage_file_cache'")
            self.assertIsNotNone(cur.fetchone(), "triage_file_cache table missing")

    def test_triage_actions_table_exists(self):
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='triage_actions'")
            self.assertIsNotNone(cur.fetchone(), "triage_actions table missing")

    def test_triage_scans_columns(self):
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("PRAGMA table_info(triage_scans)")
            cols = {row[1] for row in cur.fetchall()}
        expected = {"id", "path", "started_at", "completed_at", "files_scanned",
                    "duplicates_found", "suggestions_generated", "status", "metadata"}
        self.assertTrue(expected.issubset(cols), f"Missing columns: {expected - cols}")


# ── File Classification Tests ──

class TestFileClassification(unittest.TestCase):

    def test_classify_image(self):
        self.assertEqual(_classify_file("photo.jpg"), "image")
        self.assertEqual(_classify_file("icon.png"), "image")

    def test_classify_document(self):
        self.assertEqual(_classify_file("report.pdf"), "document")
        self.assertEqual(_classify_file("sheet.xlsx"), "document")

    def test_classify_code(self):
        self.assertEqual(_classify_file("main.py"), "code")

    def test_classify_text(self):
        self.assertEqual(_classify_file("notes.txt"), "text")
        self.assertEqual(_classify_file("config.json"), "text")

    def test_classify_archive(self):
        self.assertEqual(_classify_file("package.zip"), "archive")

    def test_classify_other(self):
        self.assertEqual(_classify_file("unknown.xyz"), "other")

    def test_is_temp_file(self):
        self.assertTrue(_is_temp_file("file.tmp"))
        self.assertTrue(_is_temp_file("backup.bak"))
        self.assertTrue(_is_temp_file("file.swp"))
        self.assertTrue(_is_temp_file("file~"))
        self.assertFalse(_is_temp_file("main.py"))
        self.assertFalse(_is_temp_file("readme.md"))


# ── Safety Tests ──

class TestSafety(unittest.TestCase):

    def test_system_paths_blocked(self):
        self.assertFalse(_is_safe_path("/etc/passwd"))
        self.assertFalse(_is_safe_path("/usr/bin/python3"))
        self.assertFalse(_is_safe_path("/var/log/syslog"))
        self.assertFalse(_is_safe_path("/boot/grub"))

    def test_user_paths_allowed(self):
        self.assertTrue(_is_safe_path(os.path.expanduser("~/Downloads/file.txt")))
        self.assertTrue(_is_safe_path(os.path.expanduser("~/Documents/report.pdf")))
        self.assertTrue(_is_safe_path("/tmp/test.txt"))


# ── Triage Scan Tests ──

class TestTriageScan(_TestBase):

    def test_scan_empty_directory(self):
        engine = TriageEngine(self.logger)
        result = engine.scan_path(self.scan_dir)
        self.assertTrue(result["ok"])
        self.assertEqual(result["files_scanned"], 0)

    def test_scan_with_files(self):
        self._create_file("file1.txt", "hello world")
        self._create_file("file2.py", "print('hi')")
        self._create_file("subdir/file3.md", "# Title")

        engine = TriageEngine(self.logger)
        result = engine.scan_path(self.scan_dir)
        self.assertTrue(result["ok"])
        self.assertEqual(result["files_scanned"], 3)

    def test_incremental_scan_skips_unchanged(self):
        self._create_file("stable.txt", "unchanged content")

        engine = TriageEngine(self.logger)
        # First scan
        r1 = engine.scan_path(self.scan_dir)
        self.assertEqual(r1["files_cached"], 1)

        # Second scan — no changes
        r2 = engine.scan_path(self.scan_dir)
        self.assertEqual(r2["files_cached"], 0)  # Should skip unchanged file

    def test_scan_updates_on_modification(self):
        path = self._create_file("changing.txt", "v1")

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        # Modify the file (need to change mtime)
        time.sleep(0.1)
        with open(path, "w") as f:
            f.write("v2")

        r2 = engine.scan_path(self.scan_dir)
        self.assertEqual(r2["files_cached"], 1)  # Should re-hash changed file

    def test_scan_excludes_dirs(self):
        self._create_file("code.py", "code")
        self._create_file(".git/config", "git config")
        self._create_file("node_modules/package/index.js", "module.exports = {}")

        engine = TriageEngine(self.logger)
        result = engine.scan_path(self.scan_dir)
        self.assertTrue(result["ok"])
        self.assertEqual(result["files_scanned"], 1)  # Only code.py

    def test_scan_nonexistent_directory(self):
        engine = TriageEngine(self.logger)
        result = engine.scan_path("/nonexistent/path")
        self.assertFalse(result["ok"])

    def test_file_type_detection(self):
        self._create_file("photo.jpg", "\xff\xd8\xff")
        self._create_file("doc.pdf", "%PDF-1.4")
        self._create_file("script.py", "#!/usr/bin/env python3")

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        # Check cached types
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT path, file_type FROM triage_file_cache ORDER BY path")
            types = {os.path.basename(r["path"]): r["file_type"] for r in cur.fetchall()}

        self.assertEqual(types.get("photo.jpg"), "image")
        self.assertEqual(types.get("doc.pdf"), "document")
        self.assertEqual(types.get("script.py"), "code")


# ── Exact Duplicate Tests ──

class TestExactDuplicates(_TestBase):

    def test_detect_duplicates(self):
        content = "identical content here"
        self._create_file("original.txt", content)
        self._create_file("copy1.txt", content)
        self._create_file("copy2.txt", content)
        self._create_file("different.txt", "something else")

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        dedup = DeduplicationEngine(self.logger)
        groups = dedup.get_exact_duplicate_groups([self.scan_dir])

        # Should find 1 group with 3 files
        self.assertEqual(len(groups), 1)
        group = list(groups.values())[0]
        self.assertEqual(len(group), 3)

    def test_no_duplicates(self):
        self._create_file("a.txt", "content a")
        self._create_file("b.txt", "content b")

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        dedup = DeduplicationEngine(self.logger)
        groups = dedup.get_exact_duplicate_groups([self.scan_dir])
        self.assertEqual(len(groups), 0)

    def test_preview_dedup_keep_newest(self):
        content = "same data"
        p1 = self._create_file("old.txt", content)
        time.sleep(0.05)
        p2 = self._create_file("new.txt", content)

        dedup = DeduplicationEngine(self.logger)
        preview = dedup.preview_dedup([p1, p2], "keep_newest")
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["keep"]["path"], p2)
        self.assertEqual(len(preview["trash"]), 1)

    def test_preview_dedup_keep_largest(self):
        p1 = self._create_file("small.txt", "x" * 10)
        p2 = self._create_file("large.txt", "x" * 1000)

        dedup = DeduplicationEngine(self.logger)
        preview = dedup.preview_dedup([p1, p2], "keep_largest")
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["keep"]["path"], p2)


# ── Near Duplicate Tests ──

class TestNearDuplicates(_TestBase):

    def test_hamming_distance(self):
        self.assertEqual(_hamming_distance("0000000000000000", "0000000000000000"), 0)
        self.assertEqual(_hamming_distance("", ""), 64)
        self.assertGreater(_hamming_distance("0000000000000000", "ffffffffffffffff"), 0)

    def test_document_near_duplicates(self):
        # Same name pattern, similar sizes
        self._create_file("report.pdf", "A" * 1000)
        self._create_file("report copy.pdf", "B" * 1050)
        self._create_file("unrelated.doc", "C" * 500)

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        dedup = DeduplicationEngine(self.logger)
        groups = dedup.get_near_duplicate_groups([self.scan_dir])
        # Should find the report pair
        found = any("report.pdf" in str(g) for g in groups)
        self.assertTrue(found, f"Expected near-duplicate group for reports: {groups}")

    def test_no_near_duplicates_different_names(self):
        self._create_file("alpha.txt", "A" * 100)
        self._create_file("beta.txt", "B" * 100)

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        dedup = DeduplicationEngine(self.logger)
        groups = dedup.get_near_duplicate_groups([self.scan_dir])
        # txt files aren't documents, so shouldn't find near-dupes
        self.assertEqual(len(groups), 0)


# ── Cleanup Tests ──

class TestCleanup(_TestBase):

    def test_find_temp_files(self):
        self._create_file("main.py", "import os")
        self._create_file("backup.bak", "old")
        self._create_file("swap.swp", "temp")
        self._create_file("temp.tmp", "temp")

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        temp_files = engine.find_temp_files([self.scan_dir])
        temp_names = [os.path.basename(f["path"]) for f in temp_files]
        self.assertIn("backup.bak", temp_names)
        self.assertIn("swap.swp", temp_names)
        self.assertIn("temp.tmp", temp_names)
        self.assertNotIn("main.py", temp_names)

    def test_find_unorganized_files(self):
        # Files in root = unorganized
        self._create_file("loose1.txt", "a")
        self._create_file("loose2.txt", "b")
        # File in subdirectory = organized
        self._create_file("projects/code.py", "c")

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        unorg = engine.find_unorganized(self.scan_dir)
        paths = [os.path.basename(f["path"]) for f in unorg]
        self.assertIn("loose1.txt", paths)
        self.assertIn("loose2.txt", paths)
        self.assertNotIn("code.py", paths)

    def test_generate_suggestions(self):
        # Create duplicates to trigger suggestion
        content = "duplicate content"
        self._create_file("dup1.txt", content)
        self._create_file("dup2.txt", content)
        # Create temp files
        self._create_file("file.tmp", "temp")

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        suggestions = engine.generate_suggestions([self.scan_dir])
        types = [s["type"] for s in suggestions]
        self.assertIn("duplicate_cleanup", types)

    def test_cleanup_plan_generation(self):
        content = "plan test content"
        self._create_file("dup_a.txt", content)
        self._create_file("dup_b.txt", content)

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        dedup = DeduplicationEngine(self.logger)
        trash = TrashManager(self.logger)
        # Redirect trash
        import system.anion_triage
        original_trash = system.anion_triage.TRASH_DIR
        system.anion_triage.TRASH_DIR = self.trash_dir

        planner = CleanupPlanner(self.logger, engine, dedup, trash)
        plan = planner.create_cleanup_plan({
            "paths": [self.scan_dir],
            "include_duplicates": True,
            "include_temp_files": False,
            "include_old_files": False,
        })

        self.assertEqual(plan["intent"], "cleanup_filesystem")
        self.assertGreater(len(plan["steps"]), 0)

        system.anion_triage.TRASH_DIR = original_trash


# ── Trash System Tests ──

class TestTrashSystem(_TestBase):

    def setUp(self):
        super().setUp()
        import system.anion_triage
        self._original_trash = system.anion_triage.TRASH_DIR
        system.anion_triage.TRASH_DIR = self.trash_dir

    def tearDown(self):
        import system.anion_triage
        system.anion_triage.TRASH_DIR = self._original_trash
        super().tearDown()

    def test_move_to_trash(self):
        path = self._create_file("delete_me.txt", "bye")
        trash = TrashManager(self.logger)
        result = trash.move_to_trash(path)
        self.assertTrue(result["ok"])
        self.assertFalse(os.path.exists(path))
        # File should be in trash
        trash_files = os.listdir(self.trash_dir)
        self.assertEqual(len(trash_files), 1)

    def test_move_to_trash_nonexistent(self):
        trash = TrashManager(self.logger)
        result = trash.move_to_trash("/nonexistent/file.txt")
        self.assertFalse(result["ok"])

    def test_move_to_trash_system_path_blocked(self):
        trash = TrashManager(self.logger)
        result = trash.move_to_trash("/etc/passwd")
        self.assertFalse(result["ok"])

    def test_list_trash(self):
        path = self._create_file("trashed.txt", "data")
        trash = TrashManager(self.logger)
        trash.move_to_trash(path)

        items = trash.list_trash(days=30)
        self.assertEqual(len(items), 1)
        self.assertIn("trashed.txt", items[0].get("source_path", ""))

    def test_restore_from_trash(self):
        path = self._create_file("restore_me.txt", "important data")
        trash = TrashManager(self.logger)
        result = trash.move_to_trash(path)
        self.assertTrue(result["ok"])
        action_id = result["action_id"]

        # Verify file is gone
        self.assertFalse(os.path.exists(path))

        # Restore
        restore_result = trash.restore_from_trash(action_id)
        self.assertTrue(restore_result["ok"])
        self.assertTrue(os.path.exists(path))

        # Verify content
        with open(path) as f:
            self.assertEqual(f.read(), "important data")


# ── Undo System Tests ──

class TestUndoSystem(_TestBase):

    def setUp(self):
        super().setUp()
        import system.anion_triage
        self._original_trash = system.anion_triage.TRASH_DIR
        system.anion_triage.TRASH_DIR = self.trash_dir

    def tearDown(self):
        import system.anion_triage
        system.anion_triage.TRASH_DIR = self._original_trash
        super().tearDown()

    def test_record_action(self):
        trash = TrashManager(self.logger)
        undo = UndoManager(self.logger, trash)
        action_id = undo.record_action("tag", "/test/file.txt", metadata={"tag": "work"})
        self.assertGreater(action_id, 0)

    def test_undo_trash(self):
        path = self._create_file("undo_me.txt", "recover this")
        trash = TrashManager(self.logger)
        undo = UndoManager(self.logger, trash)

        # Trash the file
        result = trash.move_to_trash(path)
        action_id = result["action_id"]
        self.assertFalse(os.path.exists(path))

        # Undo
        undo_result = undo.undo_action(action_id)
        self.assertTrue(undo_result["ok"])
        self.assertTrue(os.path.exists(path))

    def test_can_undo(self):
        trash = TrashManager(self.logger)
        undo = UndoManager(self.logger, trash)
        action_id = undo.record_action("tag", "/test/file.txt")
        self.assertTrue(undo.can_undo(action_id))

    def test_cannot_undo_nonexistent(self):
        trash = TrashManager(self.logger)
        undo = UndoManager(self.logger, trash)
        self.assertFalse(undo.can_undo(99999))

    def test_list_actions(self):
        trash = TrashManager(self.logger)
        undo = UndoManager(self.logger, trash)
        undo.record_action("tag", "/a.txt")
        undo.record_action("group", "/b.txt")

        actions = undo.list_actions(limit=10)
        self.assertEqual(len(actions), 2)

    def test_double_undo_fails(self):
        path = self._create_file("once.txt", "once")
        trash = TrashManager(self.logger)
        undo = UndoManager(self.logger, trash)

        result = trash.move_to_trash(path)
        action_id = result["action_id"]

        # First undo succeeds
        r1 = undo.undo_action(action_id)
        self.assertTrue(r1["ok"])

        # Second undo should fail (status is now 'undone')
        r2 = undo.undo_action(action_id)
        self.assertFalse(r2["ok"])


# ── Configuration Tests ──

class TestConfiguration(unittest.TestCase):

    def test_default_config(self):
        cfg = DEFAULT_CONFIG
        self.assertTrue(cfg["triage_enabled"])
        self.assertEqual(cfg["cleanup_auto_level"], 0)
        self.assertEqual(cfg["cleanup_retention_days"], 30)
        self.assertIsInstance(cfg["triage_paths"], list)

    def test_load_config_defaults(self):
        cfg = load_config()
        self.assertTrue(cfg["triage_enabled"])

    def test_save_and_load_config(self):
        test_dir = tempfile.mkdtemp(prefix="anion_cfg_test_")
        cfg_path = os.path.join(test_dir, "config.json")
        try:
            import system.anion_triage
            original = system.anion_triage.CONFIG_PATH
            system.anion_triage.CONFIG_PATH = cfg_path

            test_cfg = {"triage_enabled": False, "cleanup_auto_level": 1}
            result = save_config(test_cfg)
            self.assertTrue(result)

            loaded = load_config()
            self.assertFalse(loaded["triage_enabled"])
            self.assertEqual(loaded["cleanup_auto_level"], 1)

            system.anion_triage.CONFIG_PATH = original
        finally:
            shutil.rmtree(test_dir, ignore_errors=True)


# ── Hash Utility Tests ──

class TestHashUtilities(_TestBase):

    def test_file_sha256(self):
        path = self._create_file("hash_test.txt", "hello world")
        expected = hashlib.sha256(b"hello world").hexdigest()
        self.assertEqual(_file_sha256(path), expected)

    def test_file_sha256_nonexistent(self):
        self.assertEqual(_file_sha256("/nonexistent/file"), "")

    def test_hamming_identical(self):
        h = "abcdef0123456789"
        self.assertEqual(_hamming_distance(h, h), 0)

    def test_hamming_different(self):
        h1 = "0000000000000000"
        h2 = "0000000000000001"
        self.assertEqual(_hamming_distance(h1, h2), 1)


# ── Event Emission Tests ──

class TestEventEmission(_TestBase):

    def test_scan_emits_event(self):
        self._create_file("test.txt", "data")
        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)

        # Check events table for triage.scan_completed
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM events WHERE event='triage.scan_completed'")
            rows = cur.fetchall()
        self.assertGreater(len(rows), 0)

    def test_trash_emits_event(self):
        path = self._create_file("event_test.txt", "data")
        import system.anion_triage
        original = system.anion_triage.TRASH_DIR
        system.anion_triage.TRASH_DIR = self.trash_dir

        trash = TrashManager(self.logger)
        trash.move_to_trash(path)

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM events WHERE event='triage.file_trashed'")
            rows = cur.fetchall()
        self.assertGreater(len(rows), 0)

        system.anion_triage.TRASH_DIR = original

    def test_suggestion_emits_event(self):
        content = "emit test content"
        self._create_file("e1.txt", content)
        self._create_file("e2.txt", content)

        engine = TriageEngine(self.logger)
        engine.scan_path(self.scan_dir)
        engine.generate_suggestions([self.scan_dir])

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM events WHERE event='triage.suggestion_generated'")
            rows = cur.fetchall()
        self.assertGreater(len(rows), 0)


# ── Scan Record Tests ──

class TestScanRecords(_TestBase):

    def test_scan_record_created(self):
        self._create_file("rec.txt", "data")
        engine = TriageEngine(self.logger)
        result = engine.scan_path(self.scan_dir)
        scan_id = result["scan_id"]

        status = engine.get_scan_status(scan_id)
        self.assertEqual(status["status"], "completed")

    def test_scan_record_failed(self):
        engine = TriageEngine(self.logger)
        result = engine.scan_path("/nonexistent/path/xyz")
        self.assertFalse(result["ok"])


# ── Integration Tests ──

class TestIntegration(_TestBase):

    def test_full_triage_workflow(self):
        """Full workflow: scan → detect duplicates → preview → resolve → undo."""
        import system.anion_triage
        original = system.anion_triage.TRASH_DIR
        system.anion_triage.TRASH_DIR = self.trash_dir

        content = "integration test content"
        p1 = self._create_file("keep.txt", content)
        time.sleep(0.05)
        p2 = self._create_file("remove.txt", content)

        # 1. Scan
        engine = TriageEngine(self.logger)
        scan_result = engine.scan_path(self.scan_dir)
        self.assertTrue(scan_result["ok"])

        # 2. Detect duplicates
        dedup = DeduplicationEngine(self.logger)
        groups = dedup.get_exact_duplicate_groups([self.scan_dir])
        self.assertEqual(len(groups), 1)

        # 3. Preview
        group_files = list(groups.values())[0]
        preview = dedup.preview_dedup(group_files, "keep_newest")
        self.assertTrue(preview["ok"])
        # p2 is newer (created after sleep)
        self.assertEqual(preview["keep"]["path"], p2)

        # 4. Resolve (trash the older file)
        trash = TrashManager(self.logger)
        result = trash.move_to_trash(p1)
        self.assertTrue(result["ok"])
        self.assertFalse(os.path.exists(p1))

        # 5. Undo
        undo = UndoManager(self.logger, trash)
        undo_result = undo.undo_action(result["action_id"])
        self.assertTrue(undo_result["ok"])
        self.assertTrue(os.path.exists(p1))

        system.anion_triage.TRASH_DIR = original

    def test_intent_tools_in_system_prompt(self):
        """Verify triage tools are listed in intent engine system prompt."""
        from system.anion_intent import SYSTEM_PROMPT
        self.assertIn("triage.start_scan", SYSTEM_PROMPT)
        self.assertIn("triage.move_to_trash", SYSTEM_PROMPT)
        self.assertIn("triage.resolve_duplicates", SYSTEM_PROMPT)
        self.assertIn("triage.restore_from_trash", SYSTEM_PROMPT)
        self.assertIn("triage.undo_action", SYSTEM_PROMPT)

    def test_coordinator_suggestion_types(self):
        """Verify Phase 10 suggestion types are registered."""
        from system.anion_coordinator import SUGGESTION_TYPES
        self.assertIn("duplicate_cleanup", SUGGESTION_TYPES)
        self.assertIn("organize_files", SUGGESTION_TYPES)
        self.assertIn("old_file_cleanup", SUGGESTION_TYPES)
        self.assertIn("snapshot_before_cleanup", SUGGESTION_TYPES)

    def test_dbus_bridge_services(self):
        """Verify triage service is registered in D-Bus bridge."""
        from system.anion_dbus_bridge import SERVICES
        self.assertIn("triage", SERVICES)
        self.assertEqual(SERVICES["triage"], "org.anion.v1.Triage")


if __name__ == "__main__":
    unittest.main(verbosity=2)
