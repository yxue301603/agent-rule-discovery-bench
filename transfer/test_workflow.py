import tempfile
import unittest

from .native import Native, cases
from .protocol import OUTERS, plan
from .workflow import Key, Pair, test_folds


def dev(key, source):
    return {"score": 1}, [{"score": 1}], {"seconds": 0}


def evaluate(key, source, settings):
    return {"score": 1}, {"action": "fixture"}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name
        self.p = self.new("macro")

    def new(self, name, outer=1):
        return Pair(self.root, Key(name, outer, "codex", 1), "task")

    def train(self, pair):
        pair.begin("prior")
        pair.fit("hypothesis", "fit secret")
        for step in (1, 2):
            feedback = pair.submit("v"+str(step), "before", dev)
            self.assertEqual(set(feedback), {"aggregate", "units"})
            pair.reflect("observation", "revise")
        pair.seal_note("reviewed insight", "changed", reviewed=True)

    def lock(self, pair):
        self.train(pair)
        for arm in ("A", "C"):
            pair.prompt(arm)
            pair.lock(arm, "source-"+arm, model="fixture")

    def test_sessions(self):
        p = self.p
        with self.assertRaises(ValueError):
            p.prompt("C")
        a = p.prompt("A")
        self.train(p)
        c = p.prompt("C")
        self.assertTrue(c.startswith(a))
        self.assertNotIn("reviewed insight", a)
        self.assertIn("reviewed insight", c)
        self.assertNotIn("fit secret", c)
        self.assertNotIn("before", c)
        self.assertEqual(p.dev_count, 2)
        with self.assertRaises(ValueError):
            p.prompt("B")
        with self.assertRaises(ValueError):
            p.submit("late", "late", dev)
        with self.assertRaises(FileExistsError):
            self.new("macro")

    def test_lock_and_replay(self):
        p = self.p
        self.lock(p)
        with self.assertRaises(ValueError):
            p.lock("A", "rewrite", model="fixture")
        self.assertTrue(test_folds([p], evaluate)[0]["paired"])
        p.trace("distance", "C", "source line", "observed", "move")
        with self.assertRaises(ValueError):
            test_folds([p], evaluate)

    def test_dev_review(self):
        p = self.p
        with self.assertRaises(ValueError):
            p.fit("late", "initial")
        p.begin("unknown")
        p.fit("before", "observed")
        p.submit("version", "prediction", dev)
        with self.assertRaises(ValueError):
            p.seal_note("note", "changes", reviewed=True)
        with self.assertRaises(ValueError):
            p.submit("again", "prediction", dev)
        p.reflect("contradiction", "discard")
        with self.assertRaises(ValueError):
            p.seal_note("note", "changes", reviewed=False)

    def test_invalid_feedback(self):
        p = self.p
        p.begin("prior")
        p.fit("test", "observation")
        for bad in (float("nan"), "answer", {"secret": 1}):
            with self.assertRaises(ValueError):
                p.submit("code", "pre", lambda *_: ({"score": bad}, [], {}))
            self.assertEqual(p.events[-1]["event"], "dev_failed")
            p.reflect("failed", "retry")

    def test_case_alignment_and_budget(self):
        key = self.p.key
        def scorer(key, stage, units, code, thresholds):
            rows = [{"case": x.name, "used": 200, "scores": {"HPWL": 3},
                     "trace": "host-only"} for x in units]
            if code == "excess":
                rows[0]["used"] += 1
            if code == "wrong":
                rows[0]["case"] = next(cases(key, "test")).name
            if code == "missing":
                rows.pop()
            return {"HPWL": 3}, rows
        adapter = Native(scorer, ["HPWL"])
        overall, rows, usage = adapter.dev(key, "ok")
        self.assertEqual(usage, {"units": 6, "operations": 1200})
        self.assertEqual(rows, [{"HPWL": 3}]*6)
        for invalid in ("excess", "wrong", "missing"):
            with self.assertRaises(ValueError):
                adapter.dev(key, invalid)

    def test_cross_fold_barrier(self):
        pairs = [self.new("movielens", i) for i in range(1, 6)]
        for pair in pairs[:-1]:
            self.lock(pair)
        def forbidden(*args):
            self.fail("Test started before lock")
        for group in (pairs[:-1], pairs, pairs[::-1]):
            with self.assertRaises(ValueError):
                test_folds(group, forbidden)
        self.lock(pairs[-1])
        self.assertEqual(len(test_folds(pairs, evaluate)), 5)

    def test_thresholds(self):
        p = self.new("nab")
        self.train(p)
        for arm in ("A", "C"):
            p.prompt(arm)
            with self.assertRaises(ValueError):
                p.lock(arm, "program", model="fixture")
            p.lock(arm, "program", model="fixture",
                   calibration=lambda *_: {"standard": .2, "lowFP": .4, "lowFN": .1})
        p.settings["C"]["lowFP"] = .5
        with self.assertRaises(ValueError):
            test_folds([p], evaluate)

    def test_tamper(self):
        self.lock(self.p)
        self.p.frozen["C"] = "other program"
        with self.assertRaises(ValueError):
            test_folds([self.p], evaluate)

    def test_failure_not_zero(self):
        self.lock(self.p)
        def fail(key, source, settings):
            if source == "source-C":
                raise RuntimeError("fixture failed")
            return evaluate(key, source, settings)
        result = test_folds([self.p], fail)[0]
        self.assertFalse(result["paired"])
        self.assertNotIn("C", result["scores"])

    def test_full_assignment(self):
        jobs = list(plan())
        self.assertEqual(len(jobs), 414)
        for a, c in zip(jobs[::2], jobs[1::2], strict=True):
            self.assertEqual(a[1:6], c[1:6])
            self.assertEqual(a[6:9], ["A", "", ""])
            self.assertEqual(c[6], "C")
            self.assertTrue(c[7] and c[8])
        for name in OUTERS:
            key = Key(name, 1, "codex", 1)
            for stage in ("fit", "dev", "test"):
                self.assertTrue(next(cases(key, stage)).name)
