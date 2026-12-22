"""Portable verification of receipt binding, trace integrity, and the offline command plan."""

import io
import json
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from transfer_review.review import sha

from . import suite, verify
from .pbo_fast import verify_duplicate, verify_identity
from .priority import reference_folder


class SuiteTests(unittest.TestCase):
    def test_plan_is_local_by_default(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp) / "example workspace"
            out = home / "examples"
            jobs = suite.commands(home, out)
            self.assertEqual(len(jobs), 23)
            self.assertEqual(list(jobs)[-1], "verify")
            self.assertTrue(
                {
                    "macro",
                    "bbob",
                    "m4",
                    "movielens",
                    "nab",
                    "alchemy",
                    "aslib",
                    "pbo",
                    "hpob-worker",
                    "bop-wire",
                }
                <= set(jobs)
            )
            for key, argv in jobs.items():
                with self.subTest(step=key):
                    self.assertEqual(argv[1:3], ["-B", "-m"])
                    self.assertTrue(Path(argv[0]).is_relative_to(home / "bench-env"))
                    self.assertFalse(
                        set(argv) & {"--fetch", "--install-missing", "test", "--test", "--run"}
                    )
            printed = io.StringIO()
            with patch("transfer_v2.suite.subprocess.run") as call, redirect_stdout(printed):
                suite.run(home, out)
                call.assert_not_called()
                suite.run(home, out, only=["kit"], execute=True)
                call.assert_called_once_with(jobs["kit"], check=True, cwd=suite.REPO)
            self.assertIn("verify-local", printed.getvalue())
            self.assertFalse(home.exists())

    def test_reject_duplicate_unknown_or_reused_full_output(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "something").write_text("preserved")
            for names in (["macro", "macro"], ["Test"], [], None):
                with self.subTest(only=names), self.assertRaises(ValueError):
                    suite.run(p, p, only=names, execute=True)

    def test_fresh_interpreter_per_phase(self):
        from .reference import PROPOSAL, evaluate_split

        with patch("transfer_v2.reference.subprocess.run") as invoke:
            for task in ("macro", "bbob"):
                for part in ("fit", "dev"):
                    evaluate_split(task, part, Path("home"), Path("results") / part)
                with self.assertRaises(ValueError):
                    evaluate_split(task, "test", Path("home"), Path("test"))
        self.assertEqual(invoke.call_count, 4)
        for call in invoke.call_args_list:
            cmd = call.args[0]
            task, part = cmd[4:6]
            self.assertEqual(cmd[1:4], ["-B", "-m", "preflight.development"])
            self.assertEqual("--rng" in cmd, task == "bbob")
            self.assertEqual(PROPOSAL["prediction"] in cmd, part == "dev")
            self.assertTrue(call.kwargs["check"])

    def test_priority_fresh_and_preflight_layouts(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            self.assertEqual(reference_folder(p, "bbob", "fit"), p / "v2-ref-bbob/fit")
            (p / "separate-bbob-fit").mkdir()
            self.assertEqual(reference_folder(p, "bbob", "fit"), p / "separate-bbob-fit")
            with self.assertRaises(ValueError):
                reference_folder(p, "bbob", "test")


class ReceiptTests(unittest.TestCase):
    def test_documented_pair_example(self):
        from .scores import pair

        rows = json.loads(Path(__file__).with_name("example-pairs.json").read_bytes())
        report = pair(rows)[0]
        self.assertEqual(report["model"], "synthetic-example-only")
        self.assertEqual(report["summary"]["H-P"]["finite"]["count"], 3)
        self.assertEqual(report["summary"]["H-P"]["different_materials_only"]["count"], 2)
        self.assertEqual(report["summary"]["R-A"]["status"]["missing"], 1)

    def test_unrelated_extra_template_rejected(self):
        def generated(cache, folder):
            folder.mkdir()
            for i in range(61):
                (folder / f"{i}.txt").write_text(str(i))
            return {"units": 90}

        with TemporaryDirectory() as tmp, patch("transfer_v2.verify.prepare", side_effect=generated):
            root = Path(tmp) / "kit"
            generated(None, root)
            self.assertEqual(verify.check_kit(None, root)[0]["units"], 90)
            extra = root / "unexpected.csv"
            extra.write_text("not part of the kit")
            with self.assertRaises(ValueError):
                verify.check_kit(None, root)
            extra.unlink()
            (root / "0.txt").write_text("tampered")
            with self.assertRaises(ValueError):
                verify.check_kit(None, root)

    def test_wrong_mock_route_or_leaked_marker(self):
        from .transport import MARKERS, MOCK_ROUTES, inspect

        prompt = "neutral"
        answer = "placeholder"
        doc = {"offline": True, "billed_requests": 0, "synthetic_usage_only": True, "clients": {}}
        for cli, (path, model) in MOCK_ROUTES.items():
            req = {
                "path": path,
                "model": model,
                "stream": True,
                "prompt": True,
                "delivered": True,
                "evidence": [False] * len(MARKERS),
                "tools": [],
                "stageInWorkspace": False,
            }
            step = {
                "ok": True,
                "code": 0,
                "requests": [req],
                "output": answer,
                "outputSha256": sha(answer.encode()),
                "promptSha256": sha(("offline-transport-fixture-50398\n" + prompt).encode()),
            }
            doc["clients"][cli] = {"ok": True, "rounds": [step]}
        inspect(doc, "A", prompt, answer)
        for key, val in [
            ("path", "other"),
            ("model", "other"),
            ("tools", ["read"]),
            ("stageInWorkspace", True),
        ]:
            altered = deepcopy(doc)
            altered["clients"]["codex"]["rounds"][0]["requests"][0][key] = val
            with self.subTest(key=key), self.assertRaises(ValueError):
                inspect(altered, "A", prompt, answer)
        with self.assertRaises(ValueError):
            inspect(doc, "A", prompt + MARKERS[0], answer)

    def test_exchange_unrelated_or_changed_fixture(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            record = {
                "task": "alchemy",
                "program": sha(b"test"),
                "feedback": {"mean_return": 0},
                "test_evaluations": 0,
                "model_calls": 0,
            }

            def check(update):
                (root / "v2-alchemy.json").write_text(json.dumps({**record, **update}))
                return verify.local_record(root, "alchemy", task="alchemy", program=b"test")

            self.assertEqual(check({}), record)
            for change in (
                {"task": "macro", "feedback": {"composite": 15}},
                {"program": "other"},
                {"model_calls": 1},
                {"test_evaluations": 2},
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    check(change)

    def test_training_request_counts_and_events_cannot_be_replaced(self):
        request = {"claim": "declared", "fit_receipt": "registered"}
        aggregate = {"composite": 0.1}
        audit = {"fit_used": {"example": 200}, "events": [{"phase": "fit"}]}
        note = {"fit_cases": 10, "fit_calls": 2000, "dev_cases": 6, "dev_calls": 1200}
        store = {
            "request.json": request,
            "host-audit.json": audit,
            "aggregate.json": aggregate,
            "summary.json": note,
        }
        with (
            TemporaryDirectory() as tmp,
            patch("transfer_v2.verify.prompts", return_value={"macro/solve": b"q"}),
            patch("transfer_v2.verify.bind_fit", return_value=(None, request)),
            patch("transfer_v2.verify.close_dev", return_value=(aggregate, audit, note)),
        ):
            base = Path(tmp) / "v2-ref-macro"
            base.mkdir()
            for file, data in store.items():
                (base / file).write_text(json.dumps(data))
            self.assertEqual(verify.reference("macro", Path(tmp))["queries"], 1200)
            for file, key, val in (
                ("request.json", "claim", "other"),
                ("request.json", "fit_receipt", "other"),
                ("host-audit.json", "fit_used", {}),
                ("host-audit.json", "events", []),
                ("aggregate.json", "composite", 2),
                ("summary.json", "dev_calls", 90000),
                ("summary.json", "dev_cases", 0),
            ):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    (base / file).write_text(json.dumps({**store[file], key: val}))
                    verify.reference("macro", Path(tmp))
                (base / file).write_text(json.dumps(store[file]))

    def test_trace_reconstruction(self):
        identity = {
            "length": 16,
            "calls": 25600,
            "target": None,
            "first_hit": None,
            "best_external": 14,
            "best_internal": 14,
            "trajectory": "d5f9e86714b3ad06385e2a845dff3e6b4cb6f0d3acac6b9c0b5fd41608b53c9b",
        }
        repeated = {
            **identity,
            "best_external": -296.9721228196156,
            "best_internal": 10,
            "trajectory": "600c28215e801ecbab1596ddb3020722482eaef3fa51603c0433ea7494e6569c",
        }
        for f, original in [(verify_identity, identity), (verify_duplicate, repeated)]:
            f(original)
            for key, val in [
                ("calls", 1),
                ("trajectory", "missing"),
                ("first_hit", 1),
                ("best_external", -1),
                ("best_internal", 0),
                ("target", 0),
            ]:
                with self.subTest(check=f.__name__, key=key), self.assertRaises(ValueError):
                    row = deepcopy(original)
                    row[key] = val
                    f(row)
