"""Offline checks for the pinned Symbolic Alchemy driver and upstream code."""
from __future__ import annotations

import argparse
from functools import lru_cache
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import assets, run
else:
    import assets, run

HERE = Path(__file__).resolve().parent
UPSTREAM = [
    "dm_alchemy.symbolic_alchemy_test",
    "dm_alchemy.symbolic_alchemy_wrapper_test",
    "dm_alchemy.partial_array_specs_test",
    "dm_alchemy.types.graphs_test",
    "dm_alchemy.types.stones_and_potions_test",
    "dm_alchemy.types.unity_python_conversion_test",
    "dm_alchemy.ideal_observer.ideal_observer_test",
    "dm_alchemy.ideal_observer.precomputed_maps_test",
]


@lru_cache(maxsize=1)
def evaluation():
    return native.fixed_episodes()


class Checks(unittest.TestCase):
    def env(self):
        return native.environment(evaluation()[0])

    def test_official_data_scope(self):
        from dm_alchemy.encode import chemistries_pb2
        rows = chemistries_pb2.ChemistriesAndItems.FromString(
            native.io.read_proto(assets.DATA)).chemistries
        self.assertEqual(len(rows), 1000)
        self.assertEqual(len(set(x.SerializeToString() for x in rows)), 1000)
        self.assertEqual(len(set(x.chemistry.SerializeToString() for x in rows)), 920)
        self.assertEqual({tuple(x.chemistry.rotation) for x in rows}, {(0, 0, 0)})

    def test_cache_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            bogus = Path(d) / "fake.zip"
            bogus.write_bytes(b"test")
            with self.assertRaisesRegex(ValueError, "archive"):
                assets.prepare(Path(d) / "cache", bogus)
            with self.assertRaisesRegex(ValueError, "Source tree"):
                assets.validate(Path(d))

    def test_actions_complete(self):
        symbolic = native.symbolic_alchemy
        for a in range(40):
            encoded = symbolic.int_action_to_tuple(a, slot_based=True, end_trial_action=False)
            self.assertEqual(encoded, (-1, -1) if not a else ((a - 1) // 13, (a - 1) % 13 - 1))
            self.assertEqual(symbolic.tuple_action_to_int(encoded, True, False), a)

    def test_boundary_reward_credited_to_correct_trial(self):
        # A cauldron deposit on step 20 belongs to the outgoing trial.
        predicted, calls = [], []
        def decide(ts):
            calls.append(ts.step_type)
            if len(calls) % 20:
                return 0
            visible = round(float(ts.observation["symbolic_obs"][3]) * 3)
            predicted.append(15 if visible == 3 else visible)
            return 1
        last = []
        scores, _ = native.interact(self.env(), decide, last.append)
        self.assertEqual(len(calls), 200)
        self.assertEqual(len(last), 1)
        self.assertTrue(last[0].last())
        self.assertEqual(scores, predicted)
        self.assertEqual(last[0].reward, predicted[-1])
        # Verify non-zero rewards survive the actual process boundary, including LAST.
        source = b"""
import json, sys
expected = None
for i, line in enumerate(sys.stdin.buffer):
    ts = json.loads(line)
    assert ts["reward"] == expected
    if i == 200:
        assert ts["step_type"] == 2
        break
    if i % 20 == 19:
        value = round(ts["observation"]["symbolic_obs"][3] * 3)
        expected = 15 if value == 3 else value
        print(1, flush=True)
    else:
        expected = 0
        print(0, flush=True)
"""
        external, actions = run.play(native, self.env(), source)
        self.assertEqual(actions, ([0] * 19 + [1]) * 10)
        self.assertEqual(external, scores)

    def test_already_used_slots_pass_through(self):
        # A syntactically valid repeated use is handled by Alchemy itself.
        actions = [1] * 200
        first_only = ([1] + [0] * 19) * 10
        self.assertEqual(native.replay_integers(self.env(), actions),
                         native.replay_integers(self.env(), first_only))

    def test_reject_non_actions(self):
        for a in [-1, 40, 2.0, True, [1], None, {"action": 1}, "1"]:
            with self.subTest(action=a), self.assertRaisesRegex(ValueError, "integer action"):
                native.interact(self.env(), lambda _: a)
        for n in [199, 201]:
            with self.assertRaisesRegex(ValueError, "200"):
                native.replay_integers(self.env(), [0] * n)

    def test_observations(self):
        def inspect(ts):
            data = json.loads(native.encode_timestep(ts))
            self.assertEqual(set(data), {"step_type", "reward", "discount", "observation"})
            self.assertEqual(set(data["observation"]), {"symbolic_obs"})
            self.assertEqual(data["observation"]["symbolic_obs"], ts.observation["symbolic_obs"].tolist())
            self.assertEqual(len(data["observation"]["symbolic_obs"]), 39)
            self.assertEqual(data["step_type"], int(ts.step_type))
            self.assertEqual(data["reward"], ts.reward)
            self.assertEqual(data["discount"], ts.discount)
            return 39
        native.interact(self.env(), inspect, inspect)

    def test_official_bot_and_integer_path_agree(self):
        for name, expected in [("baseline", 77), ("ideal_observer", 207), ("search_oracle", 222)]:
            with self.subTest(name=name):
                events = native.reference_events(name)[0]
                totals = native.replay(self.env(), events)
                self.assertEqual(sum(totals), expected)
                self.assertEqual(native.replay_integers(
                    self.env(), native.reference_actions(events)), totals)

    def test_external_noop_matches_upstream(self):
        env = self.env()
        scores = native.symbolic_alchemy_bots.NoOpBot(env).run_episode()["score"]["per_trial"]
        result, actions = run.play(native, self.env(), (HERE / "noop.py").read_bytes())
        self.assertEqual(actions, [0] * 200)
        self.assertEqual(result, list(scores))

    def test_worker_restart_and_minimal_environment(self):
        source = b"""
import json, os, sys
from pathlib import Path
assert "ALCHEMY_TEST_PARENT" not in os.environ
assert not Path("previous.txt").exists()
Path("previous.txt").write_text("done")
for i, line in enumerate(sys.stdin.buffer):
    s = json.loads(line)
    if i == 200:
        assert s["step_type"] == 2
        break
    print(0, flush=True)
"""
        with patch.dict(os.environ, {"ALCHEMY_TEST_PARENT": "test"}):
            for _ in range(2):
                self.assertEqual(run.play(native, self.env(), source)[0], [0] * 10)

    def test_worker_errors_are_not_scores(self):
        for source in (b"print('abc')", b"print('true')", b"print(1,end='')", b"raise SystemExit(1)",
                       (HERE / "noop.py").read_bytes() + b"\nprint(1)"):
            with self.assertRaises((ValueError, BrokenPipeError)):
                run.play(native, self.env(), source)

    def test_verify_corrupt_results(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "episodes.jsonl").write_bytes(b"{}\n")
            (out / "summary.json").write_bytes(run.wire({"episodes_sha256": "bad"}))
            with self.assertRaisesRegex(ValueError, "checksum"):
                run.verify(native, out)

    def test_ambiguous_receipt_or_mismatched_policy(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            rows, receipt = out / "episodes.jsonl", out / "summary.json"
            rows.write_bytes(b"{}\n")
            receipt.write_bytes(b'{"method":0,"method":1}\n')
            with self.assertRaisesRegex(ValueError, "format"):
                run.verify(native, out)
            policy = HERE / "noop.py"
            data = {"episodes_sha256": assets.sha(rows),
                    "method": {"kind": "local_policy", "policy_sha256": "0" * 64}}
            receipt.write_bytes(run.wire(data))
            with self.assertRaisesRegex(ValueError, "Policy file changed"):
                run.verify(native, out, policy)

    def test_invalid_event_source(self):
        with self.assertRaisesRegex(ValueError, "Unknown"):
            native.reference_events("../agent_events/baseline")
        with self.assertRaisesRegex(ValueError, "requires"):
            native.reference_events("symbolic_baseline")
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            native.reference_events("symbolic_baseline", HERE / "noop.py")
        with self.assertRaisesRegex(ValueError, "omit"):
            native.reference_events("baseline", HERE / "noop.py")

    def test_failed_policy_produces_no_summary(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "result"
            policy = Path(d) / "bad.py"
            policy.write_bytes(b"print(40)")
            args = argparse.Namespace(command="policy", file=policy, output=out)
            with self.assertRaisesRegex(ValueError, "integer"):
                run.evaluate(native, args)
            self.assertFalse((out / "summary.json").exists())
            with self.assertRaises(FileExistsError):
                run.evaluate(native, args)


class AdditionalEvents(unittest.TestCase):
    def test_built_in_events_are_from_3d(self):
        # The tutorial's "baseline" and the symbolic baseline are different archives.
        for name, key in [("baseline", "3d_baseline"),
                          ("belief_state_predict", "3d_bs_predict"),
                          ("ground_truth_predict", "3d_gt_predict")]:
            builtin = native.io.read_proto("agent_events/" + name)
            self.assertTrue(builtin == assets.supplemental_events(events_archive, key), name)
            if name == "baseline":
                self.assertFalse(builtin == assets.supplemental_events(
                    events_archive, "symbolic_baseline"))

    def test_supplemental_symbolic_events(self):
        first = evaluation()[0]
        for name in native.SUPPLEMENTAL:
            with self.subTest(name=name):
                events = native.reference_events(name, events_archive)[0]
                totals = native.replay(native.environment(first), events)
                self.assertEqual(native.replay_integers(
                    native.environment(first), native.reference_actions(events)), totals)
                if name == "symbolic_baseline":
                    self.assertEqual(sum(totals), 135)


def main():
    global native, events_archive
    p = argparse.ArgumentParser()
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--upstream", action="store_true", help="also run eight upstream modules")
    p.add_argument("--events-archive", type=Path, help="also check the supplemental event tar.gz")
    args = p.parse_args()
    assets.check_dependencies()
    assets.activate(args.cache)
    if __package__:
        from . import native
    else:
        import native
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(Checks)
    if args.events_archive is not None:
        events_archive = args.events_archive
        tests.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(AdditionalEvents))
    driver_count = tests.countTestCases()
    if args.upstream:
        tests.addTests(unittest.defaultTestLoader.loadTestsFromNames(UPSTREAM))
    result = unittest.TextTestRunner().run(tests)
    if not result.wasSuccessful() or result.skipped:
        raise SystemExit(1)
    print(json.dumps({"driver_passed": driver_count,
                      "upstream_passed": result.testsRun - driver_count,
                      "skipped": len(result.skipped)}))


if __name__ == "__main__":
    main()
