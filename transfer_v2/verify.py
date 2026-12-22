"""Read local v2 receipts. Do not fetch, run programs, send prompts or score Test."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from preflight.raw_coco import scores as native_scores
from transfer_review.checks.common import digest, require
from transfer_review.plan import read
from transfer_review.review import CLIENTS, encode, sha

from . import alchemy, aslib, bop, hpob_worker, prediction
from . import nab as nab_checks
from .feedback import validate
from .pbo_fast import verify_duplicate, verify_identity
from .pbo_source import REV, check_existing
from .pbo_worker import DUPLICATES
from .plan import KEYS, VIEWS, limits, prepare
from .priority import read_summary
from .prompts import prompts
from .reference import bind_fit, close_dev
from .rehearse import MARKERS
from .transport import SCENES, cases, inspect


def inventory(folder):
    """The output kit includes host-only assignments. Verify every file and no extras."""
    require(folder.is_dir() and not folder.is_symlink(), "Missing host kit")
    files = {}
    for p in folder.rglob("*"):
        require(not p.is_symlink(), "Linked entry in kit")
        if p.is_file():
            files[p.relative_to(folder).as_posix()] = digest(p)
    return files


def check_kit(cache, folder):
    with TemporaryDirectory() as tmp:
        generated = Path(tmp) / "check"
        plan = prepare(cache, generated)
        actual = inventory(folder)
        require(
            actual == inventory(generated) and len(actual) == 61, "Host prompt, roster or table changed"
        )
        return plan, sha(encode(actual))


def transport(cache, directory):
    summary = read(directory / "summary.json")
    texts = prompts(cache)
    require(
        tuple(summary["tasks"]) == KEYS
        and tuple(summary["phases"]) == SCENES
        and tuple(summary["clients"]) == CLIENTS
        and summary["model_calls"] == summary["test_evaluations"] == 0
        and summary["autonomous_file_use_verified"] is False,
        "Missing or unexpected transport decisions",
    )
    checked = 0
    for task in KEYS:
        for phase, workspace, answer in cases(task, texts):
            slot = directory / task / phase
            workspace.verify(slot / "input")
            expected = [workspace.prompt.decode().rstrip()]
            expected.extend(name + "\n" + body.decode().rstrip() for name, body in workspace.entries)
            msg = "\n\n".join(expected)
            fixture = read(slot / "fixture.json")
            require(
                fixture == {"prompt": msg, "answer": answer, "markers": list(MARKERS)}, "Wrong fixture"
            )
            inspect(read(slot / "receipt.json"), phase, msg, answer)
            checked += len(CLIENTS)
    require(checked == summary["local_requests"] == 240, "CLI count")
    return checked


def reference(task, results, cache=None):
    root = results / ("v2-ref-" + task)
    dev = root / "dev"
    base = results / ("separate-" + task + "-dev")
    fit = root / "fit"
    if not fit.is_dir():
        fit = results / ("separate-" + task + "-fit")
    texts = prompts(cache if cache is not None else results.parent / "bench-cache")
    train, prereg = bind_fit(task, texts[task + "/solve"], fit)
    require(prereg == read(root / "request.json"), "Fit receipt or registered Dev request changed")
    feedback, audit, note = close_dev(task, train, prereg, dev)
    require(feedback == read(root / "aggregate.json"), "Dev aggregate mismatch")
    require(encode(audit) == encode(read(root / "host-audit.json")), "Unverified training events")
    require(encode(note) == encode(read(root / "summary.json")), "Reference counts inconsistent")
    if task == "bbob":
        for part, folder in (("fit", fit), ("dev", dev)):
            raw = native_scores(folder, part)
            require(
                raw["instances"] == note[part + "_cases"]
                and raw["calls"] == note[part + "_calls"]
                and raw["verified_targets"] == 7344
                and raw["verified_curves"] == (24 if part == "dev" else 0),
                "COCO observer data do not match the host receipt",
            )
    shared = base.exists() and base.resolve() != dev.resolve()
    if shared:
        require(
            feedback == read_summary(task, base)
            and digest(base / "cases.csv") == digest(dev / "cases.csv"),
            "Archived Dev trajectories disagree",
        )
        if task == "bbob":
            require(
                digest(base / "targets.csv") == digest(dev / "targets.csv"),
                "Archived target table differs",
            )
    return {
        "fit_cases": note["fit_cases"],
        "fit_queries": note["fit_calls"],
        "cases": note["dev_cases"],
        "queries": note["dev_calls"],
        "dev_fields": len(feedback),
        "matched_previous": shared,
    }


def local_record(results, name, *, task=None, program=None):
    data = read(results / ("v2-" + name + ".json"))
    require(data["model_calls"] == data["test_evaluations"] == 0, "Unexpected origin")
    require(data.get("task") == task, "Record belongs to another task")
    if program is not None:
        require(data["program"] == sha(program), "Different fixed callback")
    if "feedback" in data:
        require(task is not None, "Unexpected aggregate")
        validate(task, data["feedback"])
    return data


def check_references(results, cache=None):
    from functools import partial

    cache = cache if cache is not None else results.parent / "bench-cache"
    local = partial(local_record, results)
    tested = local("priority")
    count = 0
    require(
        set(tested["tasks"]) == {"macro", "bbob"} and tested["new_objective_calls"] == 0, "Probe tasks"
    )
    for task, n, fresh, columns in (("macro", 400, 8, 1), ("bbob", 7902, 24, 24)):
        entry = tested["tasks"][task]
        require(
            entry["replayed_steps"] == dict.fromkeys(VIEWS, n)
            and entry["fresh_processes"] == fresh
            and entry["dev_fields_checked"] == columns
            and not entry["candidate_feedback_dispatched"],
            "Isolation fixture",
        )
        count += sum(entry["replayed_steps"].values())
    al = local("alchemy", task="alchemy", program=alchemy.NOOP)
    require(
        al["dev_episodes"] == 300 and al["actions"] == 60000 and al["feedback"] == {"mean_return": 0},
        "Alchemy",
    )
    pbo = local("pbo")
    require(
        pbo["starts"] == 704
        and pbo["source"] == REV
        and pbo["diagnostic_calls"] == {"fit": 1056, "dev": 1056, "different_best_values": 640}
        and not pbo["full_budget"]
        and not pbo["feedback_dispatched"]
        and pbo["fixture_sha256"] == "f90097431b3f3eb852fd19e5dcdefc6a188720b02edb58f660e6edbab71eff8e",
        "Dated PBO probes differed from the recorded native environment",
    )
    stream = local("pbo-fast", task="pbo")
    standard = local("pbo-wire", task="pbo", program=DUPLICATES)
    require(
        stream["revision"] == REV
        and standard["part"] == "fit"
        and standard["fixture"] == "repeated zeros",
        "PBO fixture",
    )
    lengths = [16, 64, 100, 625]
    require(
        [r["length"] for r in stream["fit_length_probe"]] == lengths
        and [r["length"] for r in standard["checks"]] == lengths,
        "Fit length probes",
    )
    count_by_n = {entry["length"]: verify_identity(entry) for entry in stream["fit_length_probe"]}
    verify_duplicate(stream["duplicate_probe"])
    for row in standard["checks"]:
        n = row["length"]
        require(
            row["limit"] == count_by_n[n] and row["calls"] == (row["limit"] if n == 16 else 3),
            "Standard callback probe",
        )
    baseline = (cache / "boptest/examples/python/controllers/baseline.py").read_bytes()
    control = local("bop-wire", task="boptest", program=baseline)
    raw = control["raw_host_only"]
    require(
        control["part"] == "fit" and raw["advances"] == 14 and raw["terminal_probes"] == 1,
        "Offline controller boundary",
    )
    name, tariff, period, day = raw["case"]
    key = f"{name}/{period}/{day}/{tariff}"
    require(
        key == "bestest_hydronic/peak_heat_day/318/constant" and key in limits("boptest", "fit"),
        "Not a registered Fit scenario",
    )
    bop.run.validate(raw, tuple(raw["case"]))
    hp = local("hpob-direct", task="hpob")
    remote = local("hpob-worker", task="hpob", program=hpob_worker.FIRST)
    require(
        hp["probe"] == "FirstPending"
        and remote["probe"] == "isolated_callback"
        and remote["adapter"] == sha(hpob_worker.CALLBACK)
        and remote["split"] == hp["split"] == "dev"
        and remote["feedback"] == hp["feedback"]
        and remote["host_only"] == hp["host_only"]
        and remote["worker_resets"] == 450
        and hp["host_only"]
        == {
            "upper_bound": 39051,
            "initial_best": 60,
            "new_queries": 33825,
            "tables": 91,
            "undefined_starts": 5,
        },
        "HPO-B native vs worker",
    )
    sat = local("aslib", task="aslib", program=aslib.FIRST)
    require(
        sat["oasc_match"]
        and sat["fit_rows"] == 700
        and sat["dev_rows"] == 351
        and sat["host_only"] == {"cutoff": 4, "choice": 335, "presolved": 12},
        "OASC",
    )
    nab = local("nab", task="nab", program=nab_checks.NULL_PROBE)
    require(
        nab["dev_points"] == 60016
        and nab["dev_streams"] == 18
        and nab["fit_streams"] == 1
        and set(nab["feedback"].values()) == {0}
        and nab["roundoff_profiles"] == 3
        and nab["host_only"]["thresholds"] == dict.fromkeys(nab["feedback"], 1.1)
        and nab["host_only"]["vectors_sha256"]
        == sha(encode({k: [0.5] * n for k, n in limits("nab", "dev").items()})),
        "NAB coverage",
    )
    movie = local("movielens", task="movielens", program=prediction.fixture("movielens"))
    require(movie["fit_rows"] == 60000 and movie["dev_rows"] == 20000, "MovieLens")
    m4 = local("m4", task="m4", program=prediction.fixture("m4"))
    require(
        m4["series"] == 100000
        and m4["fit_points"] == 22724330
        and m4["dev_points"] == 1277717
        and m4["undefined_mase"] == 4
        and m4["dev_owa"] is None,
        "M4 scope",
    )
    if (results / "m4-compare.json").exists():
        expected = read(results / "m4-compare.json")["dev_smape_R"]
        require(math.isclose(m4["feedback"]["smape"], expected, rel_tol=1e-12), "M4 R reference")
    if (results / "movie-order.json").exists():
        require(
            movie["feedback"]["rmse"]
            == read(results / "movie-order.json")["checked_folds"][0]["dev_reference_RMSE"],
            "MovieLens original order",
        )
    return {
        "isolated_fit_steps": count,
        "alchemy_actions": al["actions"],
        "pbo_training_probes": pbo["starts"] * 3,
        "pbo_full_budget": False,
        "pbo_f1_fit_calls": sum(count_by_n.values()),
        "boptest_wire_fit_steps": raw["advances"],
        "hpob_starts": remote["worker_resets"],
        "hpob_verified_calls": remote["host_only"]["new_queries"],
        "nab_points": nab["dev_points"],
        "aslib_instances": sat["dev_rows"],
        "movielens_ratings": movie["dev_rows"],
        "m4_series": m4["series"],
    }


def verify_all(cache, results):
    plan, kit_hash = check_kit(cache, results / "v2-kit")
    pbo_files = check_existing(cache / "refs")
    building = bop.verify(cache, results / "v2-bop")
    return {
        "status": "offline_review_only",
        "units": plan["units"],
        "host_kit_sha256": kit_hash,
        "pbo_source_files": pbo_files,
        "texts": plan["texts"],
        "cli_mock_calls": transport(cache, results / "v2-transport"),
        "autonomous_file_use_verified": False,
        "providers_verified": False,
        "priority": {t: reference(t, results, cache) for t in ("macro", "bbob")},
        "boptest_scenarios": building["dev_scenarios"],
        "boptest_advances": building["advances"],
        "boptest_terminal_replies": building["terminal_replies"],
        "boptest_published_matches": building["matched_public_keys"],
        "boptest_unmatched_public_by_building": building["unmatched_public_by_building"],
        "boptest_public_max_abs_difference": building["published_max_abs_difference"],
        "boptest_dev_fields": len(building["feedback"]),
        "boptest_local_archive_differences": building["differences_from_local_archive"],
        **check_references(results, cache),
        "model_calls": 0,
        "test_evaluations": 0,
        "launch_enabled": False,
    }
