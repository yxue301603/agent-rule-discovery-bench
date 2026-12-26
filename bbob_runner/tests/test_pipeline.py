"""Synthetic campaigns for protocol invariants and interruption handling."""

import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bbob_runner.config import template, validate
from bbob_runner.evidence import exports, review
from bbob_runner.materials import projections
from bbob_runner.recovery import resolve
from bbob_runner.session import Session, initial
from bbob_runner.store import Failed, Stop, load, write
from bbob_runner.tasks import action

from .support import PRIOR, RULE, SOLVER, Scripted, config, driver, script, setup


def read_csv(p):
    with p.open() as h:
        return list(csv.DictReader(h))


class Campaigns(unittest.TestCase):
    def setUp(self):
        reader = patch("bbob_runner.audit.crossings", return_value=[[1, 20.0]])
        reader.start()
        self.addCleanup(reader.stop)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def test_same_rollback_and_complete_report(self):
        run = setup(self.base, "same", config("same", repetitions=(1, 2, 3)))
        slot = run.slots[0]
        with driver(run) as ctl:
            receipts = ctl.execute()
            n = len(ctl.trials.engine.events)
            self.assertEqual(ctl.execute(), receipts)
            self.assertEqual(n, len(ctl.trials.engine.events))
            views = ctl.client.seen
            h, r, p = (views[slot.key, a][1] for a in run.arms)
            self.assertEqual(set(r), {"law.py", "utility.py", "starter.py"})
            self.assertEqual(p["starter.py"], PRIOR.encode())
            self.assertEqual(h["law.py"], RULE.encode())
            self.assertNotIn("law.py", p)
            self.assertNotIn("copies.py", p)
            self.assertEqual(p["memo"], b"keep")
            self.assertEqual(p["utility.py"], h["utility.py"])
            self.assertEqual(p["observations/t1.jsonl"], h["observations/t1.jsonl"])
            self.assertEqual(len(p["observations/t1.jsonl"].splitlines()), 3)
            self.assertFalse(any(RULE.encode() in raw for raw in p.values()))
            self.assertTrue(any(k.startswith("notes/") for k in p))
            self.assertEqual(
                [e[3] for e in ctl.trials.engine.events if e[0] == slot.key and e[1] == "fit"],
                [0, 2],
            )
            self.assertEqual(sum(e[1] == "dev" for e in ctl.trials.engine.events), 36)
        report = self.base / "report"
        review(run, slot.key, "unknown", "manual inspection")
        self.assertEqual(exports(run, report)["rows_scored"], 45)
        self.assertEqual(len(read_csv(report / "cases.csv")), 45)
        self.assertEqual(len(read_csv(report / "dev_log.csv")), 9)
        self.assertEqual(len(read_csv(report / "behavior.csv")), 45)
        self.assertEqual(len(read_csv(report / "usage.csv")), 12)
        panels = read_csv(report / "side_by_side.csv")
        self.assertTrue(all(r["H_minus_P_pp"] == "0.0" for r in panels if r["scope"] == "f01"))
        self.assertTrue(all(r["H"] == "" for r in panels if r["scope"] == "all_24"))
        complete = [r for r in read_csv(report / "contrast_repeats.csv") if r["scope"] == "f01"]
        self.assertEqual((complete[0]["valid_repeats"], complete[0]["repeats_tie"]), ("3", "3"))
        self.assertEqual(read_csv(report / "review.csv")[0]["decision"], "unknown")

    def test_cross_method_only_and_aggregate(self):
        run = setup(self.base, "cross")
        slot = run.slots[0]
        with driver(run) as ctl:
            path = ctl.execute()
            seen = ctl.client.seen
            a, b, c = [seen[slot.key, x][1] for x in run.arms]
            self.assertEqual(a, {})
            self.assertEqual(b, {"starter.py": PRIOR.encode()})
            self.assertEqual(set(c), {"law.py", "utility.py"})
            self.assertEqual(len(path.read_text().splitlines()), 75)
            self.assertEqual(sum(e[1] == "dev" for e in ctl.trials.engine.events), 3 * 16)
            home = run.folder(slot)
            for f in (home / "train" / "turns").glob("*/dev/finished.json"):
                feedback = load(f)["feedback"]
                self.assertEqual(set(feedback), {"rates", "status"})
                self.assertEqual(len(feedback["rates"]), 4)
            self.assertEqual(load(home / "train" / "state.json")["state"]["dev"], 3)
        report = self.base / "report"
        self.assertEqual(exports(run, report)["rows_scored"], 75)
        self.assertEqual(len(read_csv(report / "pairs.csv")), 75)
        self.assertEqual(len(read_csv(report / "ert.csv")), 5 * 3 * 51)

    def test_prior_gate_and_unlimited_fit_reentry(self):
        run = setup(self.base, "same")
        slot = run.slots[0]
        with driver(run) as ctl:
            session = Session(run, slot, ctl.trials)
            st = initial(run, slot, "train", {})

            def ask(**data):
                nonlocal st
                st = session.step(st, json.dumps(data), self.base / str(st["turn"]))
                return st["feedback"]

            self.assertEqual(ask(op="open", id="t1")["status"], "invalid")
            self.assertEqual(ask(op="dev", version="v0")["status"], "invalid")
            self.assertEqual(ctl.trials.engine.events, [])
            ask(op="prior", note="unknown")
            self.assertEqual(ask(op="fit", id="t1", points=[[0, 0]] * 199)["remaining"], 1)
            self.assertEqual(ask(op="fit", id="t2", point=[3, 4])["remaining"], 199)
            self.assertEqual(ask(op="open", id="t1")["remaining"], 1)
            self.assertEqual(ask(op="fit", id="t1", points=[[1, 2], [3, 4]])["used"], 1)
            self.assertEqual(ask(op="fit", id="t1", point=[1, 2])["status"], "invalid")
            self.assertEqual(st["used"]["t1"], 200)
            self.assertEqual(ask(op="fit", id="t3", point=[False, 2])["status"], "invalid")
            self.assertEqual(ask(op="fit", id="t3", point=[1])["status"], "invalid")
            self.assertEqual(
                ask(op="save", files={"x": SOLVER}, program="x", rules=[])["saved"], "v1"
            )
            ask(op="select", version="v1")
            bundle = projections(run, ctl.blobs, st)
            self.assertEqual(bundle["inputs"]["H"], bundle["inputs"]["P"])
            self.assertEqual(bundle["inputs"]["R"], {})
            self.assertEqual(bundle["review"]["status"], "no_contrast")

    def test_before_after_identical_no_dev(self):
        run = setup(self.base, "cross")
        slot = run.slots[0]
        actions = [script("cross")[0], {"op": "select", "version": "v0"}]
        with driver(run, Scripted(run, actions)) as ctl:
            ctl.execute()
            self.assertTrue(load(run.folder(slot) / "transfer.json")["review"]["identical"])
            self.assertFalse(any(e[1] == "dev" for e in ctl.trials.engine.events))
        with self.assertRaises(Stop):
            review(run, slot.key, "supported", "invalid")

    def test_missing_training_keeps_independent(self):
        run = setup(self.base, "cross")
        with driver(run, Scripted(run, [{"op": "abandon"}])) as ctl:
            rows = [json.loads(x) for x in ctl.execute().read_text().splitlines()]
            self.assertEqual(sum(r["status"] == "scored" for r in rows), 25)
            self.assertTrue(all(r["arm"] == "A" or r["status"] == "missing" for r in rows))
        self.assertEqual(exports(run, self.base / "report")["rows_scored"], 25)

    def test_pause_persists_and_never_resends(self):
        cfg = config("cross")
        cfg["on_failure"] = "pause"
        run = setup(self.base, "cross", cfg)
        slot = run.slots[0]
        with driver(run) as ctl:
            with patch.object(ctl.client, "ask", side_effect=Failed("fixture interrupted")) as m:
                for _ in range(2):
                    with self.assertRaises(Stop):
                        ctl.execute()
                self.assertEqual(m.call_count, 1)
            p = load(run.root / "paused.json")
            with self.assertRaises(Stop):
                resolve(run, "wrong", "bad")
            resolve(run, p["id"], "confirmed failure")
            ctl.execute()
            self.assertEqual(list(ctl.client.seen), [(slot.key, "A")])

    def test_interrupted_effect_never_replayed(self):
        run = setup(self.base, "cross")
        with driver(run) as ctl:
            with (
                patch("bbob_runner.driver.commit", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                ctl.execute()
            # Result already had side effects. Never reapply it or regenerate the training turn.
            ctl.execute()
            self.assertEqual([e[1] for e in ctl.trials.engine.events], ["test"] * 25)

    def test_seal_and_seed_binding(self):
        run = setup(self.base, "same")
        with driver(run) as ctl:
            ctl.freeze()
            p = run.folder(run.slots[0]) / "registration.json"
            write(p, {"changed": 1}, replace=True)
            with self.assertRaises(Stop):
                ctl.execute()
            self.assertFalse(any(e[1] == "test" for e in ctl.trials.engine.events))

    def test_audit_refuses_altered_trajectory(self):
        run = setup(self.base, "same")
        with driver(run) as ctl:
            ctl.execute()
        path = next((run.folder(run.slots[0]) / "test").glob("**/trace.jsonl"))
        path.write_bytes(path.read_bytes() + b"{}\n")
        with self.assertRaisesRegex(Stop, "Trajectory digest"):
            exports(run, self.base / "cannot-publish")
        self.assertFalse((self.base / "cannot-publish").exists())

    def test_audit_refuses_changed_native_score(self):
        run = setup(self.base, "cross")
        with driver(run) as ctl:
            ctl.execute()
        with (
            patch("bbob_runner.audit.crossings", return_value=[[1, 0.0]]),
            self.assertRaisesRegex(Stop, "original observer"),
        ):
            exports(run, self.base / "cannot-publish")
        self.assertFalse((self.base / "cannot-publish").exists())

    def test_invalid_actions_and_empty_configuration(self):
        for track in ("cross", "same"):
            with self.assertRaises(Stop):
                validate(track, template(track))
            cfg = config(track)
            for k in ("slots", "api_limit_cny", "paired_seed", "api_timeout_seconds", "on_failure"):
                with self.assertRaises(Stop):
                    validate(track, {**cfg, k: None})
        for txt in ("1234", '{"op":"foo","op":"bar"}', '{"op":"x","v":NaN}'):
            with self.assertRaises(ValueError):
                action(txt)
