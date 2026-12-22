"""Read-only reconciliation of a Mac preparation run. Never starts an experiment."""

import json
import os
import platform
import subprocess
from collections import Counter
from pathlib import Path

from protocols.boptest import run as bop
from transfer_review.checks.common import REPO, digest, require, index, rows
from transfer_review.plan import budgets, read, slots, verify
from transfer_review.review import TASKS, CLIENTS, encode, sha
from . import bbob_feedback as curves
from .delivery import PROBE, validate
from .fetch import downloads, verify as verify_input
from .flow import CARDS, NOTE, draft
from .linux import materials
from .projections import check as check_fit

HERE = Path(__file__).resolve().parent
VERSIONS = dict(
    tools="3.13.7", bbob="3.13.7", hpob="3.13.7", macro="3.11.18", alchemy="3.11.18", aslib="3.11.18"
)
INSPECT = """import json, platform
from importlib.metadata import distributions
print(json.dumps([platform.python_version(),sorted(
    [d.name+"=="+d.version for d in distributions()],key=str.lower)]))"""


def extracted_inputs(cache):
    # The original prepare command can extract these archives even when
    # network access is disabled. Verification leaves the source tree alone.
    from protocols.alchemy.assets import RELEASE

    for folder in (cache / "macro/upstream", cache / "alchemy/cache" / RELEASE):
        require(folder.is_dir(), "Missing extracted input: " + str(folder))
    reference = cache / "m4/submission-Naive2.csv"
    require(reference.is_file(), "Missing extracted input: " + str(reference))


def environments(home):
    cache = home / "bench-cache"
    extracted_inputs(cache)
    env = {
        **os.environ,
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(cache / "mpl"),
        "XDG_CACHE_HOME": str(cache / "xdg"),
        "PYTHONNOUSERSITE": "1",
    }
    env.pop("PYTHONPATH", None)
    prepared = []
    pins = {}
    for group, expected in VERSIONS.items():
        exe = home / "bench-env" / group / "bin/python"
        v, packages = json.loads(
            subprocess.check_output([str(exe), "-I", "-B", "-c", INSPECT], cwd=REPO, env=env)
        )
        want = (HERE / "locks" / f"macos-{group}.txt").read_text().splitlines()
        require(v == expected and packages == want, f"Different environment: {group}")
        pins[group] = dict(python=v, packages=len(packages))
        tasks = {"tools": ["pbo", "nab", "movielens", "m4", "boptest"]}.get(group, [group])
        output = subprocess.check_output(
            [
                str(exe),
                "-X",
                "utf8",
                "-B",
                "-m",
                "transfer_review.prepare",
                "--cache",
                str(cache),
                "--tasks",
                *tasks,
            ],
            cwd=REPO,
            env=env,
            text=True,
        )
        require(all(t + " inputs verified" in output.splitlines() for t in tasks), "Missing source")
        prepared.extend(tasks)
    require(Counter(prepared) == Counter(TASKS), "Missing benchmark")
    # Validate the separately stored holdout files by digest. Do not parse values.
    for group in ("m4-holdout", "bbob-index", "alchemy"):
        for key, _, h in downloads(group):
            verify_input(cache / group / key, h)
    linux = list(materials(cache / "bop-linux"))
    require(len(linux) == 78, "Missing Linux lock")
    for path, _, h in linux:
        verify_input(path, h)
    packages = read(cache / "clients-linux/package.json")["dependencies"]
    for n, v in packages.items():
        base = cache / "clients-linux/node_modules" / n
        require(read(base / "package.json")["version"] == v, "CLI package mismatch")
    require(len(packages) == len(CLIENTS) == 3, "CLI coverage")
    return dict(
        host=platform.mac_ver()[0],
        arch=platform.machine(),
        python=pins,
        inputs=sorted(prepared),
        cli_offline_packages=packages,
        linux_lock_files=len(linux),
        remote_access_validated=False,
    )


def plans(results):
    frozen = verify()
    folder = results / "review"
    notes = read(folder / "summary.json")
    grid = read(folder / "unassigned.json")
    require(grid == slots(TASKS) and read(folder / "native-budgets.json") == budgets(), "Plan drift")
    require(
        len(grid) == 90 and all(r["model_id"] is None and r["conditions"] is None for r in grid),
        "Unexpected assignment",
    )
    count = 0
    for task in TASKS:
        for phase, content in draft(task).items():
            require(
                (folder / "prompts" / task / (phase + ".txt")).read_bytes() == content,
                "Stale draft: " + task + "/" + phase,
            )
            count += 1
    require(notes["cards"] == digest(CARDS) and notes["prompts"] == count == 50, "Prompt roster")
    require(
        notes["model_calls"] == notes["test_runs"] == 0 and not notes["launch_enabled"], "Wrong run mode"
    )
    return dict(
        frozen,
        draft_texts=count,
        original_scopes=len(budgets()),
        model_ids_assigned=0,
        official_launch_authorized=False,
    )


def request_check(item):
    """Check stage isolation again from the recorded HTTP and CLI summaries."""
    stage = item["stage"]
    require(stage in ("prior", "fit", "dev-revision", "fresh", "with-note"), "Wrong stage")
    fit, dev = stage in ("fit", "dev-revision"), stage == "dev-revision"
    testing = stage in ("fresh", "with-note")
    require(
        item["code"] == 0 and item["match"] and item["ok"] and len(item["requests"]) == 1, "CLI completion"
    )
    req = item["requests"][0]
    require(item["outputSha256"] == sha(item["output"].encode()), "Different CLI output")
    expected = dict(
        delivered=True,
        prompt=True,
        task=testing,
        fit=fit,
        dev=dev,
        note=stage == "with-note",
        trainingPrompt=fit,
        validationScore=dev,
        priorOutput=fit,
        prediction=dev,
        submittedCode=dev,
        stageInWorkspace=False,
    )
    require(
        all(req[k] is flag for k, flag in expected.items()) and not req["tools"],
        "Incorrect request partition",
    )
    return req["workspaceInRequest"]


def chain(results, task):
    folder = results / f"chain-{task}-v3"
    info = read(folder / "summary.json")
    require(
        info["task"] == task
        and info["task_card"] == sha(draft(task)["solve"])
        and info["actual_model_calls"] == info["test_evaluations"] == 0
        and not info["launch_enabled"],
        "Chain identity",
    )
    require(
        info["registration"] == digest(folder / "before-feedback.json")
        and info["reference_program"] == digest(PROBE) == digest(folder / "received.py"),
        "Stale fixture",
    )
    registration = read(folder / "before-feedback.json")
    require(registration["program"] == PROBE.read_text(), "Incorrect program registration")
    check, sample = validate(task, results, folder / "bridge")
    require(check == info["feedback_fixture"] and sample == info["sample"], "Counter or feedback drift")
    n, workspace = 0, 0
    hashes = {}
    for phase, expected in (
        ("submit", ["prior", "fit"]),
        ("receipt", ["dev-revision", "fresh", "with-note"]),
    ):
        src = read(folder / (phase + "-fixture.json"))
        if phase == "receipt":
            require(src["feedback"] == check and src["registered"] == registration, "Dev receipt mismatch")
        q = read(folder / (phase + "-response.json"))
        require(
            q["offline"]
            and q["billed_requests"] == 0
            and q["synthetic_usage_only"]
            and set(q["clients"]) == set(CLIENTS)
            and q["common"] == info["task_card"]
            and q["note"] == sha(NOTE.encode()),
            "Offline CLI provenance",
        )
        for one in q["clients"].values():
            require(one["ok"] and [x["stage"] for x in one["rounds"]] == expected, "Stage sequence")
            for item in one["rounds"]:
                stage, output = item["stage"], item["output"]
                workspace += request_check(item)
                n += 1
                h = item["promptSha256"]
                require(hashes.setdefault(stage, h) == h, "Different per-client prompt")
                if stage in ("fresh", "with-note"):
                    actual = "offline-transport-fixture-50398\n" + draft(task)["solve"].decode()
                    if stage == "with-note":
                        actual += "\n" + NOTE
                    require(h == sha(actual.encode()), "Unexpected text in common prompt")
                if stage == "fit":
                    require(
                        json.loads(output)
                        == dict(
                            program=registration["program"].strip(), prediction=registration["prediction"]
                        ),
                        "Incorrect registration",
                    )
                else:
                    wanted = {"prior": registration["priorOutput"], "dev-revision": NOTE}.get(
                        stage, registration["program"].strip()
                    )
                    require(output == wanted, "Incorrect response fixture")
    require(n == info["simulated_requests"] == 15, "Missing CLI stage")
    return dict(offline_requests=n, requests_containing_neutral_workspace=workspace, **sample)


def buildings(cache, results, *, partial=False):
    root = cache / "boptest"
    schedule = bop.schedule(root)
    parts = {r["group"]: r["part"] for r in index("boptest")}
    observed, groups = [], set()
    for name in ("bestest_hydronic", "sample"):
        area = results / "bop" / name
        for file in sorted(area.glob("*__*.json")):
            data = read(file)
            current = tuple(data["case"])
            require(
                current in schedule and file == bop.case_file(area, current) and current not in observed,
                "Unexpected building or period",
            )
            require(
                parts[current[0]] in ("fit", "dev")
                and data.get("part", parts[current[0]]) == parts[current[0]],
                "Held-out scenario",
            )
            bop.validate(data, current)
            groups.add(current[0])
            observed.append(current)
    planned = {b for b, p in parts.items() if p != "test"}
    archive = {
        (r["building"], r["price"], r["period"], int(r["day"])): r
        for r in rows(REPO / "protocols/evidence/boptest.csv")
    }
    require(set(archive) == set(schedule), "BOPTEST historical schedule")
    differences = []
    equal = 0
    timed = []
    for case in observed:
        group = "bestest_hydronic" if case[0] == "bestest_hydronic" else "sample"
        rec = read(bop.case_file(results / "bop" / group, case))
        if "wall_seconds" in rec:
            timed.append({"building": case[0], "seconds": rec["wall_seconds"]})
        for k, v in rec["kpis"].items():
            if k == "time_rat":
                continue
            old = archive[case][k]
            if v is None:
                require(old == "", "Different supply fields")
                continue
            if old and v == float(old):
                equal += 1
            else:
                differences.append(dict(case=list(case), kpi=k, archived=old, current=v))
    complete = len(observed) == 10 and groups == planned
    expected = {case for case in schedule if case[0] == "bestest_hydronic"}
    expected.update(
        next(case for case in schedule if case[0] == group) for group in planned - {"bestest_hydronic"}
    )
    require(set(observed) <= expected, "Not the staged local sample")
    require(complete or partial, "BOPTEST sample pending. Use --partial for an interim check.")
    return dict(
        ready_sample=complete,
        buildings=sorted(groups),
        scenarios=len(observed),
        vs_old_machine_non_time_equal=equal,
        changed_non_time=differences,
        timed=timed,
        advances=len(observed) * 14,
        terminal_probes=len(observed),
        original_scenarios=len(schedule),
        per_part=dict(Counter(parts[c[0]] for c in observed)),
    )


def check_calls(cases, manifest):
    ids = {r["case_id"]: r for r in manifest if r["part"] != "test"}
    require(len(ids) == len(cases) and set(ids) == {r["case_id"] for r in cases}, "COCO scope")
    for r in cases:
        truth = ids[r["case_id"]]
        require(
            r["part"] == truth["part"] and int(r["limit"]) == int(truth["native_or_project_limit"]),
            "Wrong task partition or budget",
        )
        require(
            0 <= int(r["calls"]) <= int(r["limit"])
            and (not r["first_hit"] or 1 <= int(r["first_hit"]) <= int(r["calls"])),
            "Invalid stop or hit",
        )


def coco(results):
    run = results / "coco-grid"
    meta = read(run / "summary.json")
    require(meta["all_first_hits_match"] and meta["fresh_test_calls"] == 0, "Reference hit change")
    for name, h in meta["files"].items():
        require(digest(run / name) == h, "Altered COCO run")
    cases = list(rows(run / "cases.csv"))
    check_calls(cases, index("bbob"))
    require(len(cases) == 1440, "COCO run count")
    require(
        meta["changed_calls"] == sum(r["calls"] != r["archive_capped"] for r in cases)
        and meta["net_change"] == sum(int(r["calls"]) - int(r["archive_capped"]) for r in cases),
        "Incorrect stop discrepancy",
    )
    for p, counts in meta["by_part"].items():
        fig = results / "bbob-replay" / p
        record = read(fig / "summary.json")
        require(
            record["observer"] == meta["observer"]
            and record["rerun_same_paths"]
            and record["subset"] == counts["instances"]
            and counts["target_rows"] == 7344
            and read(fig / "ecdf_geometry.json")
            == read(results / "bbob-reference" / p / "ecdf_geometry.json"),
            "Changed ECDF replay",
        )
    receipt = read(results / "bbob-dev-curves.json")
    restored = curves.unpack(receipt["native_CDFs"])
    require(
        set(restored) == set(curves.fields())
        and receipt["field_digest"] == sha(encode(restored))
        and receipt["contributions"] == 576
        and not receipt["enabled_for_evaluation"],
        "Curve transport",
    )
    return dict(
        first_hits_checked=len(cases),
        evaluations=sum(int(r["calls"]) for r in cases),
        different_stop_counts=meta["changed_calls"],
        delta_calls=meta["net_change"],
        fit_dev=meta["by_part"],
        validation_curves=len(receipt["native_CDFs"]),
    )


def evidence(home, *, partial=False):
    cache, results = home / "bench-cache", home / "bench-results"

    def local(path):
        return read(results / (path + ".json"))

    out = {}
    placement = local("placement-replay")
    require(placement["observations"] == 3200 and placement["native_max_abs_delta"] == 0, "Macro replay")
    out["macro"] = dict(
        starts=placement["starts"],
        evaluations=placement["observations"],
        unchanged=placement["unchanged"],
        mean_moved=placement["mean_repaired"],
    )
    out["bbob"] = coco(results)
    panel = results / "bbob-panel"
    if (panel / "comparison.json").exists() or not partial:
        from .bbob_panel import compare

        cross = compare(home, panel)
        require(cross == read(panel / "comparison.json"), "Stale BBOB panel")
        out["bbob"]["same_host_two_clients"] = cross["matched"]
    a = local("host/alchemy")
    episodes = a["symbolic_baseline_replay"]
    require(
        a["fresh_test_actions"] == 0
        and set(episodes) == {"fit", "dev"}
        and all(
            episodes[k]["episodes"] == n and episodes[k]["steps"] == 200 * n
            for k, n in (("fit", 400), ("dev", 300))
        ),
        "Incomplete episode replay",
    )
    out["alchemy"] = dict(episodes=700, actions=140000, runtime="linux/arm64")
    bit = local("pbo-vm--dimensions")
    calls = [r["calls"] for r in bit["runs"]]
    require(
        bit["fresh_test_calls"] == 0
        and all(r["reference_hash_matches"] for r in bit["runs"])
        and calls == [25600, 409600, 1000000, 1953125],
        "Bit transport",
    )
    old = local("ioh-runtimes")["dimensions"]
    out["pbo"] = dict(
        fit_f1_calls=sum(calls),
        lengths=4,
        archive_ert_disagreements=sum(len(d["different_finite_ERT"]) for d in old.values()),
        version_decision_pending=True,
    )
    h = local("hpob-callback")
    require(
        h == local("hpob-replay")
        and h["fresh_test_calls"] == 0
        and all(
            r["stage"] == "fit" and r["identical_callbacks"] and r["identical_scores"]
            for r in h["fixtures"]
        ),
        "HPO-B callback drift",
    )
    out["hpob"] = dict(
        fit_calls=[x["calls"] for x in h["fixtures"]],
        pairs=local("hpob-check")["phase_pairs"],
        validation_method_pending=True,
    )
    out["boptest"] = buildings(cache, results, partial=partial)
    fields = local("bop-fields")
    require(
        fields["lossless"]
        and not fields["enabled_for_evaluation"]
        and fields["numeric_fields"] == 168
        and fields["nominal_dev_cells"] == 189
        and len(fields["missing_official_keys"]) == 6,
        "Unexpected applicable BOPTEST fields",
    )
    out["boptest"]["building_periods"] = fields["by_part_building_period"]
    n = local("nab-dev-anchors")
    require(
        n["fresh_test_calls"] == 0
        and n["points"]["dev"] == 60016
        and len(n["dev_profiles"]) == 3
        and not n["candidate_enabled"],
        "NAB calibration",
    )
    require(
        n["dev_no_windows"] == 5
        and n["dev_windows"] == 20
        and all(profile["split_normalization"]["perfect"] == 20 for profile in n["dev_profiles"].values()),
        "NAB split-specific normalization",
    )
    out["nab"] = dict(
        dev_points=n["points"]["dev"],
        scored=n["scored"]["dev"],
        dev_windows=n["dev_windows"],
        thresholds=n["synthetic_boundary_checks"],
    )
    s = local("aslib-check")
    require(
        s["validated_entries"] == 1167 * 31 and local("host/folds")["selected"] is None, "ASlib coverage"
    )
    out["aslib"] = dict(cells=s["validated_entries"], early_solved=s["presolved"], selected_fold=None)
    m = local("movie-order")
    require(
        m["selected_outer"] is None and m["test_predictions"] == 0 and len(m["checked_folds"]) == 5,
        "MovieLens fold change",
    )
    out["movielens"] = dict(folds=5, selected_fold=None, held_out_predictions=0)
    r, table = local("m4-compare"), local("owa")
    require(
        not r["official_test_targets_opened"]
        and r["dev_smape_R"] == local("host/m4")["dev_naive2_smape_check_only"]
        and r["dev_series"] == 100000
        and r["dev_OWA"] is None
        and len(r["undefined_dev_MASE"]) == 4
        and table["methods_checked"] == 59
        and table["max_abs_difference"]["owa"] == 0,
        "M4 scoring",
    )
    out["m4"] = dict(
        dev_series=r["dev_series"],
        undefined_dev_scales=4,
        checked_workbook_methods=table["methods_checked"],
    )
    require(set(out) == set(TASKS), "Missing task evidence")
    return out


def isolated_checks(results):
    """Keep actual tests separate from merely verified file rosters and CLI simulations."""
    from .predictions import CLIENT
    from .control import PROBE as control

    out = {}
    for task in ("aslib", "alchemy", "boptest", "m4", "movielens", "nab", "hpob"):
        name = f"isolated-{task}.json"
        current = results / "named-interfaces" if task in ("movielens", "nab", "hpob", "m4") else results
        doc = read(current / name)
        if current != results:
            prior = read(results / name)["verification"]
            require(
                prior == {k: v for k, v in doc["verification"].items() if k in prior},
                "Different reference after including explicit frequency",
            )
        expected = {"aslib": HERE / "aslib_probe.py", "alchemy": control, "boptest": control}.get(
            task, CLIENT
        )
        require(
            doc["task"] == task
            and doc["worker"] == digest(expected)
            and doc["model_calls"] == 0
            and doc.get("new_test_predictions", doc.get("new_test_actions")) == 0,
            "Wrong probe scope or content: " + task,
        )
        info = doc.get("verification", {})
        if task == "movielens":
            require(
                info["selected_outer"] is None
                and len(info["folds"]) == 5
                and all(t["fit"] == 60000 and t["dev"] == 20000 for t in info["folds"]),
                "Rating coverage",
            )
            out[task] = dict(dev_predictions=info["dev_rows"], folds=5)
        elif task == "m4":
            require(
                info["official_test_targets_opened"] is False
                and info["dev_mase"] is None
                and info["explicit_frequency_verified"] == 100000
                and info["dev_owa"] is None
                and sum(t["points"] for t in info["groups"]) == 1277717,
                "Incorrect forecast boundary",
            )
            out[task] = dict(
                smape_difference_to_R=info["dev_smape"] - info["R_dev_smape"],
                with_frequency=info["explicit_frequency_verified"],
                changed_doubles=sum(t["nonidentical_doubles"] for t in info["groups"]),
                max_abs_gap=max(t["peak_absolute_gap"] for t in info["groups"]),
            )
        elif task == "nab":
            require(
                info["streams"] == 18
                and info["rows"] == 60016
                and info["no_prefetch"]
                and len(info["profiles"]) == 3
                and all(x["normalized"] == 0 and x["threshold"] == 1.1 for x in info["profiles"].values()),
                "Null detector",
            )
            out[task] = dict(rows=info["rows"], original_null_verified=True)
        elif task == "hpob":
            cases = info["fit_fixtures"]
            require(
                info["test_and_validation_tables_read"] is False
                and all(t["callback_arrays_exact"] and t["stage"] == "fit" for t in cases)
                and [t["calls"] for t in cases] == [44, 1],
                "HPO-B callback fields",
            )
            out[task] = dict(fit_queries=sum(r["calls"] for r in cases))
        elif task == "alchemy":
            cards = doc["examples"]
            require(
                [x["part"] for x in cards] == ["fit", "dev"]
                and all(
                    x["frames"] == 201 and x["steps"] == 200 and x["public_dimensions"] == 39 for x in cards
                ),
                "Terminating episode",
            )
            out[task] = dict(no_op_episodes=2, actions=400)
        elif task == "aslib":
            checks = doc["examples"]
            require(
                doc["selected_outer"] is None
                and len(checks) == 10
                and sum(r["dev_instances"] for r in checks) == 3501,
                "Default feature stages",
            )
            out[task] = {
                k: sum(r.get(k, 0) for r in checks)
                for k in [
                    "dev_instances",
                    "presolved",
                    "cutoff",
                    "solver_choice_reached",
                    "feature_requests",
                ]
            }
        elif task == "boptest":
            trial = doc["examples"][0]
            require(trial["part"] == "fit" and trial["frames"] == 15, "Control handoff")
            row = trial["record"]
            bop.validate(row, tuple(row["case"]))
            direct = read(bop.case_file(results / "bop/bestest_hydronic", row["case"]))
            require(
                trial["non_time_matches"]
                == all(direct["kpis"][k] == row["kpis"][k] for k in bop.KPI if k != "time_rat"),
                "Control comparison",
            )
            out[task] = dict(
                starts=1, advances=14, terminal_probes=1, non_time_matches=trial["non_time_matches"]
            )
    return out


def audit(home, *, partial=False):
    home = home.resolve()
    results = home / "bench-results"
    plan = plans(results)
    env = environments(home)
    checks = evidence(home, partial=partial)
    materials_report = check_fit(home, results / "materials")
    require(
        read(results / "fit-recheck.json")["materials"] == materials_report,
        "Staged inputs need verification",
    )
    endpoints = {k: chain(results, k) for k in ("macro", "bbob")}
    totals = sum(v["offline_requests"] for v in endpoints.values())
    from .cycle import execute

    receipts = {}
    for task in endpoints:
        cycle = execute(home, task, results / ("cycle-" + task), check_only=True)
        receipts[task] = {
            k: cycle[k]
            for k in (
                "stages",
                "simulated_requests",
                "dev_cases",
                "dev_fields",
                "same_common_input",
                "note_only_in_treatment",
            )
        }
        totals += cycle["simulated_requests"]
    final_macro = execute(home, "macro", results / "cycle-macro-native", check_only=True, prepared=True)
    receipts["macro_updated"] = dict(
        simulated_requests=final_macro["simulated_requests"],
        material_prompts=final_macro["material_prompts"],
        note_only_in_treatment=final_macro["note_only_in_treatment"],
    )
    totals += final_macro["simulated_requests"]
    from .acceptance import materials

    proposals = materials(home, results / "ac-draft", verify=True)
    native = {}
    for task in endpoints:
        folder = results / ("accept-" + task)
        if partial and not (folder / "summary.json").is_file():
            continue
        delivery = execute(home, task, folder, check_only=True, prepared=True, ac_reference=True)
        native[task] = dict(
            callback=delivery["callback_match"],
            requests=delivery["simulated_requests"],
            same_common_input=delivery["same_common_input"],
            final=delivery["final"],
        )
        totals += delivery["simulated_requests"]
    split = {}
    if not partial or (results / "split-check.json").is_file():
        from .phase_check import confirm

        split = confirm(home)
    from .raw_coco import compare as direct

    raw = direct(results, split=bool(split))
    if split:
        require(raw == read(results / "coco-native-check.json"), "COCO native log reconciliation")
    complete = (
        checks["boptest"]["ready_sample"]
        and "same_host_two_clients" in checks["bbob"]
        and len(native) == len(endpoints)
        and set(split) == set(endpoints)
    )
    from .trace_check import review as trace_review
    from .workload import workload
    from .forms import prepare as check_forms

    require(read(results / "workload.json") == workload(), "Workload differs from native scope")
    trace = trace_review(home, results / "trace-reference", verify=True)
    forms = check_forms(results / "记录样表", verify=True)
    from .runtime_probe import check as check_runtime
    from .regression import checked_summary

    counter = check_runtime(home, results / "runtime-probe", verify=True)
    tests = checked_summary(home, results / "regression-final")
    reinstall = read(results / "rebuild-offline-confirmed.json")
    require(
        reinstall["fresh_interpreters"]
        and reinstall["cache_only"]
        and reinstall["clean_extraction"]
        and reinstall["model_calls"] == reinstall["test_runs"] == 0
        and all(reinstall["environment"][key] == env[key] for key in reinstall["environment"]),
        "Rebuild receipt no longer matches this machine",
    )
    require(
        read(results / "alchemy-linux-replay.json") == read(results / "host/alchemy.json"),
        "Different Linux Alchemy rerun",
    )
    return dict(
        mode="Local evidence audit. No model, test or scheduling action.",
        home_check="complete" if complete else "reference checks pending",
        launch_enabled=False,
        online_model_calls=0,
        newly_solved_test_instances=0,
        host_inspected_public_metadata_and_archives=True,
        plan=plan,
        environments=env,
        tasks=checks,
        cli_integrations=endpoints,
        staged_replays=receipts,
        simulated_requests=totals,
        conditional_draft_count=len(proposals["prompts"]),
        program_handoff=native,
        separate_fit_dev=split,
        native_coco=raw,
        callback_checks=counter["recorded_calls"],
        regression=tests,
        source_rebuild=reinstall["inputs_staged"],
        blank_templates=len(forms["files"]),
        trace_examples=dict(
            macro_proposals=trace["macro"]["proposals"],
            macro_improved=trace["macro"]["improved"],
            bbob_first_steps_example=trace["bbob"]["case"],
        ),
        staged_inputs=materials_report,
        additional_isolated_examples=isolated_checks(results),
    )
