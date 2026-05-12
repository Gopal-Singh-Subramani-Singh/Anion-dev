#!/usr/bin/env python3
"""
test_phaseK_time_travel.py — Phase K Time Travel Tests

Tests snapshot creation, diff, restore, and intent classification.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system", "assistant"))


class TestTimeTravelEngine(unittest.TestCase):
    """Test the enhanced time travel engine."""

    def setUp(self):
        from anion_ct import EventLogger
        from anion_time_travel import TimeTravelEngine, ensure_snapshot_tables
        self.logger = EventLogger()
        ensure_snapshot_tables(self.logger)
        self.engine = TimeTravelEngine(self.logger)
        # Create test directory
        self.test_dir = tempfile.mkdtemp(prefix="anion_tt_test_")
        # Create test files
        with open(os.path.join(self.test_dir, "file1.txt"), "w") as f:
            f.write("Hello World")
        with open(os.path.join(self.test_dir, "file2.py"), "w") as f:
            f.write("print('test')")

    def tearDown(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir)

    def test_detect_backend(self):
        backend = self.engine.detect_backend(self.test_dir)
        self.assertIn(backend, ["btrfs", "zfs", "file_copy"])

    def test_create_file_snapshot(self):
        file_path = os.path.join(self.test_dir, "file1.txt")
        result = self.engine.create_snapshot(
            scope={"scope_type": "file", "paths": [file_path], "trigger": "test"},
            label="test-snapshot",
        )
        self.assertTrue(result.get("ok"), f"Snapshot failed: {result}")
        self.assertEqual(result["scope_type"], "file")
        self.assertEqual(result["label"], "test-snapshot")
        self.assertEqual(result["file_count"], 1)

    def test_create_directory_snapshot(self):
        result = self.engine.create_snapshot(
            scope={"scope_type": "directory", "paths": [self.test_dir], "trigger": "test"},
        )
        self.assertTrue(result.get("ok"), f"Snapshot failed: {result}")
        self.assertEqual(result["scope_type"], "directory")
        self.assertGreater(result["file_count"], 0)

    def test_list_snapshots(self):
        # Create a snapshot first
        self.engine.create_snapshot(
            scope={"scope_type": "file", "paths": [os.path.join(self.test_dir, "file1.txt")], "trigger": "test"},
        )
        snapshots = self.engine.list_snapshots()
        self.assertGreater(len(snapshots), 0)

    def test_snapshot_with_nonexistent_path(self):
        result = self.engine.create_snapshot(
            scope={"scope_type": "file", "paths": ["/nonexistent/path"], "trigger": "test"},
        )
        self.assertFalse(result.get("ok"))

    def test_snapshot_no_paths(self):
        result = self.engine.create_snapshot(
            scope={"scope_type": "file", "paths": [], "trigger": "test"},
        )
        self.assertFalse(result.get("ok"))

    def test_diff_after_modification(self):
        file_path = os.path.join(self.test_dir, "file1.txt")
        # Create snapshot
        snap_result = self.engine.create_snapshot(
            scope={"scope_type": "file", "paths": [file_path], "trigger": "test"},
            label="diff-test",
        )
        self.assertTrue(snap_result.get("ok"))

        # Modify file
        with open(file_path, "w") as f:
            f.write("Modified Content")

        # Diff
        diff_result = self.engine.diff_snapshot(snap_result["snapshot_id"])
        self.assertTrue(diff_result.get("ok"))
        self.assertGreater(diff_result.get("total_changes", 0), 0)

    def test_restore_creates_backup(self):
        file_path = os.path.join(self.test_dir, "file1.txt")
        # Create snapshot
        snap_result = self.engine.create_snapshot(
            scope={"scope_type": "file", "paths": [file_path], "trigger": "test"},
            label="restore-test",
        )
        self.assertTrue(snap_result.get("ok"))

        # Modify file
        with open(file_path, "w") as f:
            f.write("Modified Content")

        # Restore
        restore_result = self.engine.restore_snapshot(snap_result["snapshot_id"])
        self.assertTrue(restore_result.get("ok"))
        self.assertIsNotNone(restore_result.get("backup_id"))

        # Verify file is restored
        with open(file_path, "r") as f:
            content = f.read()
        self.assertEqual(content, "Hello World")

    def test_auto_label_generation(self):
        label = self.engine._generate_label("thread", "my-project", "manual")
        self.assertIn("thread", label)
        self.assertIn("my-project", label)

        label = self.engine._generate_label("file", "", "cleanup")
        self.assertIn("cleanup", label)

    def test_snapshot_before_action(self):
        file_path = os.path.join(self.test_dir, "file1.txt")
        result = self.engine.snapshot_before_action("cleanup", [file_path])
        self.assertTrue(result.get("ok"))
        self.assertIn("cleanup", result.get("label", ""))


class TestTimeTravelIntentClassification(unittest.TestCase):
    """Test time travel intent classification."""

    def test_classify_create_snapshot(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("take a snapshot of this")
        self.assertEqual(cls, RequestClass.TIME_TRAVEL_INTENT)
        self.assertEqual(sub, "create_snapshot")

    def test_classify_list_snapshots(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("show my snapshots")
        self.assertEqual(cls, RequestClass.TIME_TRAVEL_INTENT)
        self.assertEqual(sub, "list_snapshots")

    def test_classify_restore(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("restore snapshot from yesterday")
        self.assertEqual(cls, RequestClass.TIME_TRAVEL_INTENT)
        self.assertEqual(sub, "restore_snapshot")

    def test_classify_diff(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("diff snapshot against current state")
        self.assertEqual(cls, RequestClass.TIME_TRAVEL_INTENT)
        self.assertEqual(sub, "diff_snapshot")

    def test_classify_snapshot_thread(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("snapshot thread")
        self.assertEqual(cls, RequestClass.TIME_TRAVEL_INTENT)
        self.assertEqual(sub, "snapshot_thread")

    def test_classify_undo_changes(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("undo changes to this project")
        self.assertEqual(cls, RequestClass.TIME_TRAVEL_INTENT)
        self.assertEqual(sub, "restore_snapshot")


class TestRecoveryAssistant(unittest.TestCase):
    """Test recovery assistant integration."""

    def test_snapshot_plan_generation(self):
        from assistant.recovery_assistant import RecoveryAssistant
        assistant = RecoveryAssistant()
        plan = assistant.build_snapshot_plan("thread", "my-project", "manual backup")
        self.assertEqual(plan["intent_class"], "time_travel")
        self.assertTrue(len(plan["steps"]) > 0)

    def test_query_no_engine(self):
        from assistant.recovery_assistant import RecoveryAssistant
        assistant = RecoveryAssistant()
        result = assistant.handle_snapshot_query({}, {})
        self.assertEqual(result["confidence"], 0.0)


if __name__ == "__main__":
    unittest.main()
