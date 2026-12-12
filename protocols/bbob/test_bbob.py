"""Offline checks. The callback spy only tests the wire format, never a score."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import index_cache, reference, run, solver_bridge
else:
    import index_cache
    import reference
    import run
    import solver_bridge


class CallbackSpy:
    id = "PRIVATE_ID"
    dimension = 2
    number_of_objectives = 1
    number_of_constraints = 0
    lower_bounds = [-5, -5]
    upper_bounds = [5, 5]
    initial_solution = [0, 0]

    def __init__(self):
        self.calls = []
        self.evaluations = 0
        self.final_target_hit = False

    def __call__(self, x):
        self.calls.append(x)
        self.evaluations += 1
        self.final_target_hit = True
        return -23.5


class TestOfficialSuite(unittest.TestCase):
    def test_public_evidence(self):
        root = Path(__file__).resolve().parent
        evidence = json.loads((root / "evidence.json").read_bytes())
        self.assertEqual(evidence["examples_revision"], run.EXPERIMENT_REV)
        self.assertEqual(evidence["archive_revision"], index_cache.ARCHIVE_REV)
        self.assertEqual(evidence["packages"], run.versions())
        self.assertEqual({r["solver"] for r in evidence["runs"]}, set(run.EXAMPLE_FOLDERS))
        for entry in evidence["runs"]:
            self.assertEqual(entry["matching_observer_files"], 600)
            self.assertEqual(entry["problems"], len(run.PROBLEMS))
            self.assertEqual(entry["ert_groups"], 144)
            self.assertEqual(reference.DIGESTS[entry["upstream_source"]], entry["upstream_sha256"])
            state = json.loads((root / entry["replay_file"]).read_bytes())
            canonical = json.dumps(state, separators=(",", ":")).encode()
            self.assertEqual(hashlib.sha256(canonical).hexdigest(), entry["replay_json_compact_sha256"])
            self.assertEqual((state[0], len(state[1])), ("MT19937", 624))

    def test_installed_suite(self):
        meta = run.suite_metadata()
        self.assertEqual(meta["dimensions"], (2, 3, 5, 10, 20, 40))
        self.assertEqual(meta["functions"], 24)
        self.assertEqual(meta["instance_ids"], (1, 2, 3, 4, 5, *range(101, 111)))
        self.assertEqual(meta["problems"], 2160)
        self.assertIsNone(meta["official_fe_limit"])
        self.assertEqual(sum(d + 1 for _, d, _ in run.PROBLEMS), 30960)

    def test_no_custom_parameters(self):
        for flags in (["--year", "2018"], ["--budget", "80"], ["--function", "5"],
                      ["--subset", "test"], ["--seed", "42"], ["--max-seconds", "1"],
                      ["--solver", "nelder-mead", "--solver-file", "x.py"]):
            with self.subTest(flags=flags), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                run.parser().parse_args(["run", "--output", "new", *flags])

    def test_bad_replay_state(self):
        with tempfile.TemporaryDirectory() as t, contextlib.chdir(t):
            replay = Path("bad_state.json")
            replay.write_text('["MT19937", [1,2], 1, 0, 0]')
            with self.assertRaisesRegex(ValueError, "invalid saved RNG"):
                run.capture_random_state(replay)
            self.assertFalse(Path("rng.json").exists())

    def test_pinned_upstream(self):
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            reference.checked("example_experiment_complete.py", b"")
        with self.assertRaisesRegex(ValueError, "reference layout"):
            reference.stage("unrecognized")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            index_cache.checked("bbob", b"")
        with tempfile.TemporaryDirectory() as t, self.assertRaisesRegex(FileNotFoundError, "prepare"):
            index_cache.load_catalogs(Path(t))

    def test_missing_observer_results(self):
        with tempfile.TemporaryDirectory() as t, self.assertRaisesRegex(ValueError, "observer file"):
            reference.compare(Path(t) / "a", Path(t) / "b")

    def test_no_blank_figures(self):
        with tempfile.TemporaryDirectory() as t, contextlib.chdir(t):
            Path("ppdata").mkdir()
            Path("ppdata/index.html").touch()
            with self.assertRaisesRegex(ValueError, "incomplete cocopp"):
                run.check_plots()


class TestBridge(unittest.TestCase):
    def test_real_finite_coordinates(self):
        import numpy as np

        for x in ([True, 2], ["1", "2"], [1], [1, 2, 3], [1, float("nan")], [np.inf, 2],
                  [1, np.complex128(1)], [np.bool_(True), 2]):
            with self.subTest(x=x), self.assertRaises(ValueError):
                solver_bridge.vector(x, 2)
        # BBOB is unconstrained. Do not clamp to the region of interest.
        self.assertEqual(solver_bridge.vector(np.array([-6.25, 9.0]), 2), [-6.25, 9.0])

    def test_restricted_input(self):
        public = solver_bridge.public_input(CallbackSpy())
        self.assertEqual(set(public), {"dimension", "number_of_objectives", "number_of_constraints",
                                      "initial_solution", "lower_bounds", "upper_bounds"})
        self.assertNotIn("PRIVATE_ID", repr(public))

    def test_fresh_process_and_feedback(self):
        source = b"""
import os
from pathlib import Path

def fmin(fun, x0):
    assert 'BBOB_TEST_SENTINEL' not in os.environ
    assert 'PRIVATE_ID' not in repr(vars(fun))
    assert not hasattr(fun, 'id') and not hasattr(fun, 'id_triple')
    assert not hasattr(fun, 'instance') and not hasattr(fun, 'suite')
    assert not Path('previous').exists()
    Path('previous').touch()
    assert fun.initial_solution == [0.0, 0.0]
    assert x0 == [0.125, 0.25]
    assert fun.evaluations == 0 and not fun.final_target_hit
    assert fun([6, -6]) == -23.5
    assert fun.evaluations == 1 and fun.final_target_hit
    return x0
"""
        with patch.dict(os.environ, {"BBOB_TEST_SENTINEL": "should stay in parent"}):
            for _ in range(2):
                spy = CallbackSpy()
                result = solver_bridge.external_fmin(spy, [0.125, 0.25], source)
                self.assertEqual(result, [0.125, 0.25])
                self.assertEqual(spy.calls, [[6.0, -6.0]])

    def test_real_scientific_packages_in_worker(self):
        source = b"""
import scipy.optimize
import numpy as np
def fmin(fun, x0):
    return np.array(x0)
"""
        spy = CallbackSpy()
        self.assertEqual(solver_bridge.external_fmin(spy, [0, 0], source), [0, 0])
        self.assertEqual(spy.calls, [])

    def test_no_partial_return(self):
        with self.assertRaisesRegex(RuntimeError, "without finishing"):
            solver_bridge.receive(io.StringIO())


if __name__ == "__main__":
    unittest.main()
