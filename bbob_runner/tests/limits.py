"""Isolated synthetic callbacks for return accounting and paired randomness."""

import unittest
from types import SimpleNamespace

from bbob_runner.containers import Deadline, Solver

from .transport import CACHE


class Limits(unittest.TestCase):
    def setUp(self):
        self.solver = Solver(
            SimpleNamespace(cache=CACHE, config={"worker_timeout_seconds": 60}), Deadline(120)
        )

    def execute(self, code, budget=200, used=0):
        start = {
            "public": {
                "dimension": 2,
                "lower_bounds": [-5] * 2,
                "upper_bounds": [5] * 2,
                "number_of_constraints": 0,
                "number_of_objectives": 1,
                "initial_solution": [0, 0],
            },
            "x0": [2, -3],
            "budget": budget,
            "used": used,
        }
        calls = []
        events = []

        def callback(x):
            if len(calls) + used == budget:
                return {"stop": True}
            self.assertEqual(len(x), 2)
            calls.append(x)
            return {"y": 0, "evaluations": used + len(calls), "final_target_hit": False}

        result = self.solver.execute(code, {}, start, 741, callback, events.append)
        self.assertEqual(result["calls"], len(calls))
        return calls, events

    def test_return_only(self):
        calls, events = self.execute(b"def fmin(fun,x0): return x0")
        self.assertEqual(calls, [[2, -3]])
        self.assertEqual(events[0]["returned"], True)

    def test_worker_with_nonstudy_observer(self):
        import tempfile
        from pathlib import Path

        import cocoex

        from bbob_runner.native import name_of, problem_handle, start
        from protocols.bbob.run import INSTANCES

        self.assertNotIn(99, INSTANCES)
        suite = cocoex.Suite("bbob", "instances: 99", "dimensions: 2 function_indices: 1")
        try:
            self.assertEqual(len(suite), 1)
            p = suite.get_problem(0)
            key = name_of(p)
            self.assertEqual(key, "f01/d2/i99")
            entry = {"pos": 0, "opening": start(p, 0)}
            p.free()
            with tempfile.TemporaryDirectory() as tmp:
                logs = []
                with problem_handle(suite, key, entry, Path(tmp)) as q:
                    code = b"def fmin(fun,x0):\n fun(x0)\n return x0"
                    result = self.solver.execute(code, {}, q.visible, 341, q, logs.append)
                m = q.metrics(key)
                self.assertEqual(result["calls"], 2)
                self.assertEqual(m["calls"], result["calls"])
                self.assertTrue(any(e.get("returned") for e in logs))
        finally:
            suite.free()

    def test_exhaustion(self):
        calls, events = self.execute(b"def fmin(fun,x0):\n while True: fun(x0)", used=198)
        self.assertEqual(len(calls), 2)
        self.assertEqual((events[0]["before"], events[-1]["after"]), (199, 200))
        calls, _ = self.execute(b"def fmin(fun,x0):\n fun(x0)\n return x0", used=199)
        self.assertEqual(len(calls), 1)

    def test_seeded_sources_and_fresh_directories(self):
        code = b"""import numpy as np,random
from pathlib import Path
def fmin(fun,x0):
 assert not Path('persist').exists()
 Path('persist').write_bytes(b'not-shared')
 fun([random.random(),np.random.rand()])
 return [hash('repeat')%10,0]"""
        first, _ = self.execute(code)
        second, _ = self.execute(code)
        self.assertEqual(first, second)
