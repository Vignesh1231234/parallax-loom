import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import loom


class RunLifecycle(unittest.TestCase):
    def test_fork_and_partial_failure(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(loom, "DB", Path(temp) / "test.db"):
            with closing(loom.database()) as db, db:
                db.execute("CREATE TABLE runs(id TEXT PRIMARY KEY, created TEXT, data TEXT)")
            cases = []
            def model(instruction, case):
                cases.append(dict(case))
                return instruction.split(".")[0] + " " + case["assumption"]
            def immediately(fn, run):
                fn(run)
            with patch.object(loom.worker, "submit", immediately), patch.object(loom, "complete", model):
                first = loom.submit({"goal": "Choose one", "evidence": "One volunteer"})["id"]
                fork = loom.submit({"parent": first, "assumption": "No volunteers"})["id"]
                self.assertNotIn("work_to_review", cases[1])
                self.assertEqual(loom.lookup(fork)["evidence"], {"E1": "One volunteer"})
                self.assertEqual(len(loom.lookup(first)["steps"]), 4)
                self.assertEqual(loom.lookup(fork)["status"], "complete")
                self.assertTrue(loom.lookup(fork)["diff"])
                with patch.object(loom, "complete", side_effect=["A", RuntimeError("offline")]):
                    failed = loom.submit({"goal":"Failure test"})["id"]
                self.assertEqual(loom.lookup(failed)["status"], "failed")
                self.assertEqual(len(loom.lookup(failed)["steps"]), 1)
