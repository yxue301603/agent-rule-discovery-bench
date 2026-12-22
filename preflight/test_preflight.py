"""Small, deterministic host checks. No client starts, no Docker or network."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfer_review.checks.bbob import Capped, LimitReached
from transfer_review.checks.common import publish
from transfer_review.plan import budgets, slots
from transfer_review.review import TASKS, CLIENTS, sha
from .audit import request_check, check_calls
from .bbob_feedback import unpack as curves
from .flow import draft, NOTE, project_views, rehearse
from .movie_order import load, rmse
from .owa import owa, contribution
from .pbo_wire import bytes_needed, unpack
from .nab_verify import normalize
from .bop_feedback import pack, restore
from protocols.boptest.run import KPI
from .projections import texts


def clean():
    req = dict(
        delivered=True,
        prompt=True,
        task=True,
        fit=False,
        dev=False,
        note=False,
        trainingPrompt=False,
        validationScore=False,
        priorOutput=False,
        prediction=False,
        submittedCode=False,
        stageInWorkspace=False,
        tools=[],
        workspaceInRequest=True,
    )
    return dict(
        stage="fresh",
        code=0,
        ok=True,
        match=True,
        requests=[req],
        outputSha256=sha(b"fixture"),
        output="fixture",
    )


class Boundaries(unittest.TestCase):
    def test_all_prompts_render(self):
        for task in TASKS:
            rounds = draft(task)
            self.assertEqual(set(rounds), {"prior", "fit", "dev", "freeze", "solve"})
            text = rounds["solve"].decode()
            for word in (
                "{{",
                NOTE,
                "with-note",
                "/tmp/",
                "/Users/",
                "fit-marker-",
                "symbolic regression",
                "符号回归",
            ):
                self.assertNotIn(word, text)

    def test_planning_does_not_assign(self):
        grid = slots(TASKS)
        self.assertEqual(len(grid), 90)
        self.assertEqual(len(budgets()), 23)
        self.assertTrue(all(x["model_id"] is x["conditions"] is None for x in grid))
        self.assertEqual({r["outer"] for r in grid if r["task"] in ("movielens", "aslib")}, {"unselected"})

    def test_shared_prior(self):
        prior = "An explicit source rule"
        visible = texts("macro", prior)
        self.assertTrue(all(visible[k].endswith(prior.encode()) for k in ("fit", "prior", "solve")))
        self.assertTrue(all(prior.encode() not in s for s in texts("bbob", prior).values()))

    def test_nab_normal_only_has_false_alarms(self):
        self.assertEqual(normalize([-1, 1], [0, -1], [0, 1])["normalized"], 50)
        with self.assertRaises(ValueError):
            normalize([-1], [0], [0])

    def test_bop_no_supply(self):
        sample = {k: 0.0 for k in KPI}
        sample["pdih_tot"] = None
        fields = pack([sample])
        mask = [set(KPI) - {"pdih_tot"}]
        self.assertEqual(restore(fields, mask), [sample])
        with self.assertRaises(ValueError):
            restore(dict(fields, row0_pdih_tot=0), mask)
        with self.assertRaises(ValueError):
            restore({}, mask)

    def test_historical_text(self):
        for client in CLIENTS:
            proof = rehearse(client, {"fit": 0.0, "dev": 0.1})
            self.assertTrue(proof["only_text"] and proof["identical_core"])
            self.assertFalse(proof["usage_verified"] or proof["discovery_verified"])
            self.assertEqual(proof["note_digest"], sha(NOTE.encode()))

    def test_projections(self):
        proof = project_views("dsh")
        seen = proof["subsets"]
        self.assertEqual(seen["A"], [])
        self.assertEqual(seen["H"], seen["R"] + seen["P"])
        self.assertTrue(proof["not_assigned"])

    def test_clean_request(self):
        self.assertTrue(request_check(clean()))

    def test_inherited_fields_are_detected(self):
        for bad in (
            "validationScore",
            "prediction",
            "priorOutput",
            "submittedCode",
            "note",
            "dev",
            "fit",
            "trainingPrompt",
            "stageInWorkspace",
        ):
            with self.subTest(field=bad), self.assertRaises(ValueError):
                sample = clean()
                sample["requests"][0][bad] = True
                request_check(sample)

    def test_tool_or_second_request(self):
        sample = clean()
        sample["requests"][0]["tools"] = ["shell"]
        with self.assertRaises(ValueError):
            request_check(sample)
        sample = clean()
        sample["requests"] *= 2
        with self.assertRaises(ValueError):
            request_check(sample)

    def test_modified_output(self):
        sample = clean()
        sample["output"] += "!"
        with self.assertRaises(ValueError):
            request_check(sample)

    def test_evidence_never_replaced(self):
        with TemporaryDirectory() as temp:
            f = Path(temp) / "existing.json"
            f.write_bytes(b"original")
            with self.assertRaises(FileExistsError):
                publish({}, f)
            self.assertEqual(f.read_bytes(), b"original")


class Accounting(unittest.TestCase):
    def test_counting_duplicates_and_verification(self):
        class Problem:
            final_target_hit = False
            n = 0

            def __call__(self, x):
                self.n += 1
                self.final_target_hit = True
                return x

        p = Problem()
        objective = Capped(p, 2)
        objective(0)
        objective(0)
        with self.assertRaises(LimitReached):
            objective(0)
        self.assertEqual((p.n, objective.calls, objective.first_hit), (2, 2, 1))

    def test_case_mismatch(self):
        truth = [
            dict(part="fit", case_id="f", native_or_project_limit="200"),
            dict(part="test", case_id="t", native_or_project_limit="200"),
        ]
        good = dict(part="fit", case_id="f", limit="200", calls="178", first_hit="170")
        check_calls([good], truth)
        for bad in (
            {"part": "test"},
            {"case_id": "t"},
            {"limit": "199"},
            {"calls": "169"},
            {"calls": "201"},
            {"first_hit": "179"},
        ):
            with self.subTest(case=bad), self.assertRaises(ValueError):
                check_calls([{**good, **bad}], truth)
        for rows in ([], [good, good]):
            with self.assertRaises(ValueError):
                check_calls(rows, truth)

    def test_curve_denominator_and_ties(self):
        spec = dict(dimension=2, target=1e-8, runs=4, cumulative_hits={"12": 2, "200": 3})
        data = curves([spec])
        self.assertEqual(
            [data["d2_t3_" + s] for s in ("runs", "q11", "q12", "q199", "q200")], [4, 0, 2, 2, 3]
        )
        self.assertEqual(len(curves([dict(spec, cumulative_hits={})])), 201)
        with self.assertRaises(ValueError):
            curves([spec, spec])

    def test_curve_malformed(self):
        for steps in ({"201": 1}, {"0": 1}, {"15": 2, "16": 1}, {"2": 5}, {"01": 1}, {"6": True}):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                curves([dict(dimension=2, target=10.0, runs=4, cumulative_hits=steps)])

    def test_bit_order(self):
        self.assertEqual(unpack(bytes([0xA4]), 6), [1, 0, 1, 0, 0, 1])
        self.assertEqual(len(unpack(bytes(79), 625)), 625)
        for x in (bytes(78), bytes(80), bytes(78) + bytes([1])):
            with self.assertRaises(ValueError):
                unpack(x, 625)

    def test_bit_cost(self):
        self.assertEqual(bytes_needed()["queries"], 260901025)

    def test_rmse_exact_size(self):
        self.assertEqual(rmse([3, 5], [4, 4]), 1.0)
        for a in ([3], [3, 4, 5], [True, 4], [float("nan"), 4]):
            with self.assertRaises(ValueError):
                rmse(a, [4, 4])

    def test_no_implicit_fold(self):
        for bad in (None, True, 0, 6, "1"):
            with self.assertRaises(ValueError):
                load(None, bad)

    def test_m4_missing_stays_missing(self):
        self.assertIsNone(owa(4, None, 7, 1))
        self.assertIsNone(contribution([1, None], [100, 2]))
        with self.assertRaises(ValueError):
            owa(4, 3, 0, 1)

    def test_weight_before_ratio(self):
        n = [1, 3]
        self.assertEqual(
            owa(
                contribution([2, 4], n),
                contribution([1, 2], n),
                contribution([1, 4], n),
                contribution([1, 2], n),
            ),
            (3.5 / 3.25 + 1) / 2,
        )
        self.assertNotEqual((3.5 / 3.25 + 1) / 2, contribution([1.5, 1], n))


class LocalPreparation(unittest.TestCase):
    def test_check_does_not_extract(self):
        from .audit import extracted_inputs
        from protocols.alchemy.assets import RELEASE

        with TemporaryDirectory() as root:
            cache = Path(root)
            for name in ["macro/agentic.zip", "alchemy/dm_alchemy.zip", "m4/submission-Naive2.rar"]:
                file = cache / name
                file.parent.mkdir()
                file.touch()
            original = set(cache.rglob("*"))
            with self.assertRaises(ValueError):
                extracted_inputs(cache)
            self.assertEqual(original, set(cache.rglob("*")))
            (cache / "macro/upstream").mkdir()
            (cache / "alchemy/cache" / RELEASE).mkdir(parents=True)
            with self.assertRaises(ValueError):
                extracted_inputs(cache)
            (cache / "m4/submission-Naive2.csv").touch()
            extracted_inputs(cache)

    def test_reference_program_boundary(self):
        from .bridge import reviewed_program, CONTRACTS

        with TemporaryDirectory() as root:
            copy = Path(root) / "solver.py"
            for kind in ("macro", "bbob"):
                actual = CONTRACTS / f"example_{kind}.py"
                copy.write_bytes(actual.read_bytes())
                self.assertEqual(reviewed_program(kind, copy), actual)
                copy.write_bytes(copy.read_bytes() + b"\n")
                with self.assertRaises(ValueError):
                    reviewed_program(kind, copy)
            with self.assertRaises(ValueError):
                reviewed_program("other", copy)

    def test_ac_and_general_drafts_are_distinct(self):
        from .acceptance import freeze_instruction, proposal

        for task in TASKS:
            general = texts(task, "original public statement")
            branch = proposal(task, "original public statement")
            self.assertEqual(set(branch), set(general))
            self.assertNotEqual(branch["freeze"], general["freeze"])
            self.assertEqual(branch["freeze"], freeze_instruction())
            self.assertIn("纯文字摘要", branch["freeze"].decode())
            self.assertNotIn(NOTE, branch["solve"].decode())
            self.assertNotIn("scipy.optimize", branch["solve"].decode())
            self.assertNotIn("random.Random", branch["solve"].decode())
            if task in ("bbob", "macro"):
                for phase in ("prior", "fit", "solve"):
                    self.assertTrue(branch[phase].startswith(general[phase]))
                    self.assertIn("接口草案", branch[phase].decode())
            else:
                self.assertEqual(branch["solve"], general["solve"])

    def test_budget_reporting_is_not_job_generation(self):
        from .workload import workload

        w = workload()
        self.assertIsNone(w["conditions_selected"])
        self.assertEqual(w["formal_jobs"], 0)
        self.assertEqual((w["one_scope_per_task"], w["all_native_outer_folds"]), (90, 207))
        items = w["tasks"]
        self.assertEqual(items["macro"]["test_two_conditions_all_clients"], [28800, 28800])
        self.assertEqual(items["bbob"]["test_two_conditions_all_clients"], [17280000, 17280000])
        self.assertEqual(items["hpob"]["current_initialization_upper_bound"]["one"], 39139)
        self.assertIsNone(items["hpob"]["dev_one_pass"])
        self.assertEqual(items["boptest"]["terminal_checks_per_condition_repeat_client"], 21)

    def test_no_fake_pass(self):
        from .regression import count

        self.assertEqual(count("Ran 3 tests in 0.1s\n\nOK\n"), 3)
        self.assertEqual(count("60 passed in 3.00s", True), 60)
        for sample in ("3 passed, 2 skipped in 2s", "1 failed, 3 passed in 2s"):
            with self.assertRaises(ValueError):
                count(sample, True)
        with self.assertRaises(ValueError):
            count("Ran 3 tests in 1.2s\nOK (skipped=1)")

    def test_native_json_finite_and_missing(self):
        from .control import native_record

        class Numeric(float):
            pass

        row = native_record({"metric": Numeric(0.25), "supply": None})
        self.assertIs(type(row["metric"]), float)
        self.assertIsNone(row["supply"])
        with self.assertRaises(ValueError):
            native_record({"metric": float("nan")})

    def test_registration_before_dev_markers(self):
        from .cycle import EXPECTED, STAGES

        self.assertEqual(tuple(EXPECTED), STAGES)
        self.assertEqual(EXPECTED["submit"], (0, 1))
        self.assertEqual(EXPECTED["revise"], (0, 1, 2, 3))
        self.assertEqual(EXPECTED["fresh"], ())
        self.assertEqual(EXPECTED["with-note"], (5,))


class Reproduction(unittest.TestCase):
    def test_cost_table_retains_fold_imbalance(self):
        from .choices import options

        counts = options()
        self.assertEqual([counts[key]["programs"] for key in ("two", "ten", "all")], [36, 180, 414])
        full = {x["task"]: x for x in counts["all"]["items"]}
        self.assertEqual(full["ASlib SAT12-INDU"]["work"], [1167 * 18, 1167 * 18])
        self.assertEqual(full["MovieLens 100K"]["work"], [100000 * 18, 100000 * 18])
        self.assertEqual(full["COCO BBOB"]["work"], [960000 * 18, 960000 * 18])
        one = {x["task"]: x for x in counts["ten"]["items"]}
        self.assertEqual(one["ASlib SAT12-INDU"]["work"], [116 * 18, 117 * 18])

    def test_trace_reflection(self):
        from .trace_check import simplex

        points = [(0, 0), (1, 0), (0, 1), (1, -1), (1.5, -2)]
        steps = [
            dict(query=i, x=list(x), y=y)
            for i, (x, y) in enumerate(zip(points, [3, 2, 4, 1, 0], strict=True), 1)
        ]
        result = simplex(steps)
        self.assertEqual(result["worst_initial"], 3)
        self.assertEqual(result["expansion"], [1.5, -2])
        steps[2]["y"] = 0
        with self.assertRaises(ValueError):
            simplex(steps)

    def test_reference_macro_has_no_feedback_in_ask(self):
        from .interfaces.example_macro import Strategy
        from .trace_check import action_stream

        params = [dict(name="x", low=0, high=4), dict(name="y", low=1, high=2)]
        agent = Strategy()
        agent.setup({"parameters": params}, 2)
        agent.replay([{"objectives": {"hpwl": 85}}])
        for index, reference in enumerate(action_stream(2, params, 8)):
            x = agent.ask()
            self.assertEqual(x, reference)
            agent.tell(x, 10 - index, 0)
        self.assertEqual(agent.best, 3)

    def test_clean_reproduction_plan(self):
        from .priority import recipe

        with TemporaryDirectory() as t:
            home = Path(t)
            cmds = recipe(home, "both")
            self.assertEqual(len(cmds), 13)
            self.assertTrue(all(cmd[1:3] == ["-B", "-m"] for cmd in cmds))
            self.assertEqual([cmd[3] for cmd in cmds if "--run" in cmd], ["preflight.bbob_feedback"])
            self.assertTrue(
                all(
                    cmd[3].startswith("preflight.") or cmd[3] == "transfer_review.checks.macro"
                    for cmd in cmds
                )
            )
            self.assertFalse(any(home.iterdir()))


class PhaseChecks(unittest.TestCase):
    def test_raw_observer_columns_and_separate_instances(self):
        from .raw_coco import blocks

        with TemporaryDirectory() as t:
            source = Path(t) / "fixture.dat"
            header = "% f evaluations | g evaluations | best noise-free fitness - Fopt | measured | best\n"
            source.write_text(header + "1 0 2 50 50\n3 0 0.1 48.1 48.1\n" + header + "1 0 4 62 62\n")
            self.assertEqual(blocks(source), [[(1, 2.0), (3, 0.1)], [(1, 4.0)]])
            source.write_text("% unknown format\n1 0 1 2 3\n")
            with self.assertRaises(ValueError):
                blocks(source)

    def test_no_test_or_implicit_runtime(self):
        from .development import Job, require_phase
        from .bridge import CONTRACTS

        with TemporaryDirectory() as t:
            folder = Path(t) / "new"
            py = CONTRACTS / "example_macro.py"
            with self.assertRaises(ValueError):
                require_phase("bbob", "test")
            for task, part, rt, starts, pred in (
                ("macro", "test", "numeric", None, ""),
                ("macro", "dev", "numeric", None, None),
                ("macro", "dev", "numeric", None, "  "),
                ("bbob", "fit", "numeric", None, None),
                ("macro", "fit", "numeric", py, None),
                ("bbob", "fit", "core", py, None),
                ("macro", "fit", "", None, None),
                ("macro", "fit", "unknown", None, None),
            ):
                with self.subTest(task=task, part=part, runtime=rt):
                    with self.assertRaises(ValueError):
                        Job(task, part, py, folder, rt, starts, pred).register()
                    self.assertFalse(folder.exists())

    def test_registration_is_copy(self):
        from .development import Job
        from .bridge import CONTRACTS
        from transfer_review.plan import read

        with TemporaryDirectory() as t:
            root = Path(t)
            source = root / "input.py"
            data = (CONTRACTS / "example_macro.py").read_bytes()
            source.write_bytes(data)
            job = Job("macro", "dev", source, root / "new", "numeric", prediction="fixture")
            snapshot, meta = job.register()
            source.write_bytes(b"# later revision\n")
            self.assertEqual(snapshot.read_bytes(), data)
            self.assertEqual(meta, read(root / "new/registered.json"))
            self.assertEqual(meta["program"], sha(data))
            self.assertEqual(meta["proposal"], "fixture")
            self.assertEqual(meta["runtime"], "numeric")
            with self.assertRaises(ValueError):
                job.register()

    def test_four_manifests_exclude_test(self):
        from .development import require_phase

        for task, nf, nd in (("macro", 10, 6), ("bbob", 864, 576)):
            fit, dev = (require_phase(task, k) for k in ("fit", "dev"))
            self.assertTrue(set(fit).isdisjoint(dev))
            self.assertEqual((len(fit), len(dev)), (nf, nd))
            self.assertEqual({v["part"] for v in fit.values()}, {"fit"})
            self.assertEqual({v["part"] for v in dev.values()}, {"dev"})

    def test_bbob_public_view_is_observation_only(self):
        from .fit_view import check_bbob
        from transfer_review.review import encode

        # The first proposal here deliberately differs from the suggested x0.
        start = [0.0, 0.0]
        spec = dict(
            kind="bbob",
            dimension=2,
            number_of_objectives=1,
            number_of_constraints=0,
            initial_solution=start,
            start=start,
            lower_bounds=[-5.0, -5.0],
            upper_bounds=[5.0, 5.0],
            budget=200,
        )
        row = dict(case_id="f01/d2/i1", start=sha(encode(start)), limit="200", first_hit="1")
        step = dict(x=[6.0, 0.0], y=1.0, evaluations=1, final_target_hit=True)
        self.assertEqual(check_bbob(spec, row, [step]), sha(encode([[[6.0, 0.0], 1.0]])))
        for extra in (dict(fopt=1), dict(function_id=1), dict(instance_id=1)):
            with self.assertRaises(ValueError):
                check_bbob({**spec, **extra}, row, [step])
        for extra in (
            dict(private=True),
            dict(evaluations=2),
            dict(final_target_hit=False),
            dict(x=[float("nan"), 0.0]),
            dict(y=True),
            dict(err=0.0),
        ):
            with self.assertRaises(ValueError):
                check_bbob(spec, row, [{**step, **extra}])

    def test_fit_output_rejects_dev_and_tampering(self):
        from .fit_view import prepare
        from unittest.mock import patch

        with TemporaryDirectory() as t:
            root = Path(t)
            folder = root / "dev"
            publish(dict(task="macro", part="dev"), folder / "summary.json")
            publish(dict(task="macro", part="dev"), folder / "registered.json")
            with self.assertRaises(ValueError):
                prepare("macro", folder, root / "view", root)
            self.assertFalse((root / "view").exists())
            data = [dict(calls=1, case_id="f01/d2/i1"), dict(calls=1, case_id="f01/d2/i2")]
            replies = [(b'{"x":[0]}\n', None, None), (b'{"x":[1]}\n', None, None)]
            with (
                patch("preflight.fit_view.records", return_value=data),
                patch("preflight.fit_view.transcript", side_effect=replies + replies[::-1] + replies),
            ):
                result = prepare("bbob", folder, root / "public", root)
                self.assertFalse(result["dispatched"])
                self.assertEqual(result, prepare("bbob", folder, root / "public", root, verify=True))
                self.assertEqual(
                    {p.name for p in (root / "public").iterdir()}, {"entry_1.jsonl", "entry_2.jsonl"}
                )
                (root / "public" / "scores.csv").touch()
                with self.assertRaises(ValueError):
                    prepare("bbob", folder, root / "public", root, verify=True)

    def test_diagnostics_held_on_host(self):
        from .development import channel
        from unittest.mock import patch
        from contextlib import contextmanager

        passed = []

        @contextmanager
        def runner(image, deps, program, errors):
            errors.write(b"event: branch 2\n")
            yield passed.append, lambda: {"done": True}

        with TemporaryDirectory() as t, patch("preflight.development.program_io", runner):
            root = Path(t)
            with channel(root, "c/3", {"kind": "macro"}, "numeric", root, root) as (send, _, out):
                send({"hpwl": 2.0})
                out.write(b"{}\n")
            self.assertEqual(passed, [{"kind": "macro"}, {"hpwl": 2.0}])
            self.assertEqual((root / "steps/c_3.jsonl").read_bytes(), b"{}\n")
            self.assertEqual((root / "diagnostics/c_3.log").read_bytes(), b"event: branch 2\n")


if __name__ == "__main__":
    unittest.main()
