"""Manual ABI check outside the study. Never constructs a study problem."""

import tempfile
import unittest
from pathlib import Path

from bbob_runner.native import name_of, problem_handle, start
from protocols.bbob.run import INSTANCES


class NativeABI(unittest.TestCase):
    def test_nonstudy_trial(self):
        import cocoex

        # A single real observer in a disposable directory. No trainer and no benchmark results.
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
                with problem_handle(suite, key, entry, Path(tmp)) as q:
                    q(q.visible["x0"])
                    q(q.visible["x0"])
                m = q.metrics(key)
                self.assertEqual((m["calls"], m["limit"]), (2, 200))
                self.assertEqual(m["crossings"][0][0], 1)
                with problem_handle(suite, key, entry, None, used=199) as f:
                    self.assertEqual(f(f.visible["x0"])["evaluations"], 200)
                    self.assertEqual(f(f.visible["x0"]), {"stop": True})
        finally:
            suite.free()
