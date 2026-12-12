"""Offline tests. These never create questions, run models or replace official scores."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

FILE = Path(__file__).resolve().with_name("run.py")
spec = importlib.util.spec_from_file_location("clbench_db_replay", FILE)
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)


class Stream(io.BytesIO):
    def __init__(self, data, status=200, start=0):
        super().__init__(data)
        self.status = status
        self.headers = {"Content-Range": f"bytes {start}-"}


class IntegrityTests(unittest.TestCase):
    def test_evidence_agrees_with_pins_and_archive(self):
        evidence = json.loads(FILE.with_name("verification.json").read_text(encoding="utf-8"))
        self.assertEqual(evidence["model_calls"], 0)
        self.assertTrue(evidence["official_cli_dry_run"]["execution_skipped"])
        report = evidence["replay"]
        self.assertEqual(report["source_sha256"], db.SOURCE_HASH)
        self.assertEqual(report["archives_sha256"], db.ARCHIVE_HASH)
        self.assertEqual(report["upstream"], db.REVISION)
        self.assertEqual(report["data_revision"], db.DATA_REVISION)
        self.assertEqual(report["database_bytes"], sum(v[0] for v in db.DATABASES.values()))
        archive = evidence["archive_audit"]
        records = {x["system"]: x for x in archive["records"]}
        self.assertEqual(archive["systems"], len(records))
        self.assertEqual(sum(x["stateful_runs"] for x in records.values()), 56)
        self.assertEqual(sum(x["baseline_runs"] for x in records.values()), 12)
        for key, value in records[db.REFERENCE].items():
            self.assertEqual(report[key], value)

    def test_evidence_discloses_migration_and_feedback_mismatch(self):
        # Test the historical evidence file, not an acceptance threshold for
        # other machines. The live verification requires exact observations.
        evidence = json.loads(FILE.with_name("verification.json").read_text(encoding="utf-8"))
        report = evidence["replay"]
        self.assertEqual(report["counts"]["baseline_outcomes"], 40)
        self.assertEqual(report["counts"]["stateful_outcomes"], 200)
        self.assertTrue(report["matching_actions_and_scores"])
        self.assertFalse(report["same_database_by_stage"])
        self.assertFalse(report["exact_observations"])
        self.assertGreater(report["counts"]["different_sql_output"], 0)
        self.assertEqual(report["temp_db_verified_by_sha256"],
                         {"baseline_pre": 40, "stateful_pre": 5, "stateful_post": 5})

    def test_independent_sql_diagnosis_is_not_a_second_score(self):
        evidence = json.loads(FILE.with_name("verification.json").read_text(encoding="utf-8"))
        check = evidence["independent_sql_check"]
        self.assertFalse(check["scored"])
        self.assertEqual(check["fixture"], db.REFERENCE)
        self.assertEqual(check["queries"], evidence["replay"]["counts"]["QUERY"])
        counts = check["counts_archive_then_local"]
        self.assertEqual(sum(counts.values()), check["queries"])
        self.assertEqual(counts["same_timeout_timeout"] + counts["different_timeout_returned"],
                         check["archive_timeouts"])

    def test_ignore_input_order_but_catch_renames_and_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b, c = [root / n for n in ("a", "b", "c")]
            a.write_bytes(b"A")
            b.write_bytes(b"B")
            c.write_bytes(b"A")
            code = db.digest(root, [a, b])
            self.assertEqual(code, db.digest(root, [b, a]))
            self.assertNotEqual(code, db.digest(root, [c, b]))
            a.write_bytes(b"J")
            self.assertNotEqual(code, db.digest(root, [a, b]))

    def test_unknown_checkout_cannot_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(db.urllib.request, "urlopen") as request:
                with mock.patch.object(db.sys, "argv", ["run.py", "fetch-data", "--upstream", tmp]):
                    with self.assertRaises(db.CheckError):
                        db.main()
                request.assert_not_called()

    def test_checksum_mismatch_leaves_original_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / db.DATA_DIR
            folder.mkdir(parents=True)
            target = folder / "test.db"
            target.write_bytes(b"old")
            fixture = {"test.db": (3, hashlib.sha256(b"new").hexdigest())}
            with mock.patch.object(db, "DATABASES", fixture):
                with mock.patch.object(db.urllib.request, "urlopen") as request:
                    with self.assertRaises(db.CheckError):
                        db.fetch_data(root)
                    request.assert_not_called()
            self.assertEqual(target.read_bytes(), b"old")

    def test_resumed_fetch_verifies_hash_and_skips_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / db.DATA_DIR
            folder.mkdir(parents=True)
            fixture = {"test.db": (6, hashlib.sha256(b"abcdef").hexdigest())}
            replies = [Stream(b"abc"), Stream(b"def", 206, 3)]
            with mock.patch.object(db, "DATABASES", fixture):
                with mock.patch.object(db.urllib.request, "urlopen", side_effect=replies) as request:
                    db.fetch_data(root)
                    db.fetch_data(root)
                    self.assertEqual(request.call_count, 2)
                    self.assertEqual(request.call_args.args[0].get_header("Range"), "bytes=3-")
            self.assertEqual((folder / "test.db").read_bytes(), b"abcdef")

    def test_resume_rejects_wrong_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            replies = [Stream(b"abc"), Stream(b"def", 206, 2)]
            with mock.patch.object(db.urllib.request, "urlopen", side_effect=replies):
                with self.assertRaises(db.CheckError):
                    db.download("https://example.invalid", Path(tmp) / "download", 6)

    def test_corrupt_download_is_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / db.DATA_DIR
            folder.mkdir(parents=True)
            fixture = {"test.db": (3, hashlib.sha256(b"abc").hexdigest())}
            with mock.patch.object(db, "DATABASES", fixture):
                with mock.patch.object(db.urllib.request, "urlopen", return_value=Stream(b"xyz")):
                    with self.assertRaises(db.CheckError):
                        db.fetch_data(root)
            self.assertEqual(list(folder.iterdir()), [])

    def test_missing_ids_rejected(self):
        with self.assertRaises(db.CheckError):
            db.outcomes({"instance_outcomes": []})

    def test_duplicate_ids_rejected(self):
        item = {"instance_id": "id", "metadata": {"num_queries": 0},
                "success": False, "reward": 0.0, "raw_metric_value": 15}
        with self.assertRaisesRegex(db.CheckError, "Duplicate"):
            db.outcomes({"instance_outcomes": [item, item]})

    def test_partial_credit_on_failed_answer_rejected(self):
        item = {"instance_id": "id", "metadata": {"num_queries": 1},
                "success": False, "reward": 0.2, "raw_metric_value": 15}
        with self.assertRaisesRegex(db.CheckError, "reward"):
            db.outcomes({"instance_outcomes": [item]})

    def test_success_with_wrong_query_count_rejected(self):
        item = {"instance_id": "id", "metadata": {"num_queries": 5},
                "success": True, "reward": 1.0, "raw_metric_value": 0}
        with self.assertRaisesRegex(db.CheckError, "regret"):
            db.outcomes({"instance_outcomes": [item]})


if __name__ == "__main__":
    unittest.main()
