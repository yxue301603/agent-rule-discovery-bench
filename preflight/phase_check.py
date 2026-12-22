"""Compare separate Fit / Dev submissions with the recorded non-Test panels.

The full check re-reads the per-query records. It never calls an objective.
The short check verifies the receipts, digests and released fields only.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
from statistics import fmean

from protocols.bbob.run import files_hash
from transfer_review.checks.common import REPO, BASE, digest, publish, require, rows
from transfer_review.plan import read
from .bridge import CONTRACTS
from .development import IMAGES, PARTS, TASKS
from .fit_view import records, transcript
from .trace_check import action_stream


def table(path, part):
    return sorted(tuple(sorted(r.items())) for r in rows(path) if r["part"] == part)


def check_placement(cache, results, folder, data):
    old = {r["case_id"]: r for r in read(results / "host/macro.json")["runs"]}
    traces = {r["case_id"]: r for r in read(results / "chain-macro-v3/bridge/summary.json")["records"]}
    circuits = defaultdict(list)
    for row in data:
        key = row["case_id"]
        name, seed = key.rsplit("/", 1)
        source = old[key]
        _, start, events = transcript(folder, cache, "macro", row)
        losses = [x["objectives"]["hpwl"] for x in start["prefix"]]
        require(
            len(losses) == int(row["initial"]) == 50
            and min(losses) == float(row["initial_hpwl"]) == source["initial_loss"],
            "Placement prefix",
        )
        raw = folder / (name + "__s" + seed) / "evaluations"
        for i, (item, point) in enumerate(
            zip(events, action_stream(int(seed), start["parameters"], 200), strict=True), 50
        ):
            q = read(raw / f"request_{i}.json")
            v = read(raw / f"response_{i}.json")
            require(
                q["config"] == point == item["config"]
                and q["trial_id"] == i
                and v["status"] == "success"
                and item["hpwl"] == v["objectives"]["hpwl"] == v["metadata"]["repair"]["hpwl"],
                "Placement query or response differs",
            )
            losses.append(item["hpwl"])
        require(
            min(losses) == float(row["best_hpwl"]) == source["final_loss"]
            and float(row["composite"]) == source["composite_score"] == traces[key]["composite"]
            and row["trajectory"] == traces[key]["trajectory"]
            and row["part"] == source["part"],
            "Placement score or trajectory differs",
        )
        circuits[name].append(float(row["composite"]))
    require(all(len(x) == 2 for x in circuits.values()), "Missing seed")
    return dict(circuits=len(circuits), composite=fmean(fmean(x) for x in circuits.values()))


def check_bbob(cache, results, folder, data, part):
    panel = {r["case_id"]: r for r in read(results / "bbob-panel/mac/summary.json")["records"]}
    zero = 0
    for row in data:
        key = row["case_id"]
        base = panel[key]
        hit = int(row["first_hit"]) if row["first_hit"] else None
        _, opening, events = transcript(folder, cache, "bbob", row)
        require(
            events[0]["x"] == opening["start"]
            and row["part"] == base["part"] == part
            and base["calls"] == len(events)
            and base["first_hit"] == hit
            and row["trajectory"] == base["trajectory"],
            "Nelder-Mead differs from the combined reference",
        )
        is_zero = not any(opening["start"])
        require(is_zero == key.endswith("/i1"), "Different recorded repeater start")
        zero += int(is_zero)
    require(zero == (144 if part == "fit" else 0), "Unexpected number of zero starts")
    actual = table(folder / "targets.csv", part)
    require(
        actual == table(results / "coco-grid/targets.csv", part)
        and len(actual) == sum(1 for _ in rows(folder / "targets.csv")) == 7344,
        "A COCO target row changed",
    )
    return read(results / "coco-grid/summary.json")["by_part"][part]


def registration(folder, task, part):
    reg = read(folder / "registered.json")
    require(
        reg["runtime"] == "numeric"
        and reg["image"] == IMAGES["numeric"]
        and reg["program"] == digest(CONTRACTS / f"example_{task}.py")
        and reg["recording"] == digest(CONTRACTS / "recording.txt")
        and reg["adapter"] == digest(CONTRACTS / "worker.py")
        and reg["runtime_description"] == digest(CONTRACTS / "numeric.txt")
        and reg["interface"] == digest(CONTRACTS / f"{task}.txt")
        and reg["starts"] == (digest(BASE / "reference/nelder_mead_rng.json") if task == "bbob" else None)
        and bool(reg["proposal"]) == (part == "dev"),
        "Registered reference changed",
    )


def audit(home, *, deep=True):
    results, cache = home / "bench-results", home / "bench-cache"
    output = {}
    for task in TASKS:
        output[task] = {}
        for part in PARTS:
            folder = results / f"separate-{task}-{part}"
            data = records(folder, task, part, deep=deep)
            registration(folder, task, part)
            meta = read(folder / "summary.json")
            offer = folder / "dev-offer.json"
            require(offer.is_file() == (part == "dev"), "Unrequested feedback")
            variants = ["eval-" + task]
            if task == "macro":
                variants.append("eval-numeric-macro")
            for prefix in variants:
                other = results / (prefix + "-" + part)
                require(
                    digest(other / "cases.csv") == digest(folder / "cases.csv")
                    and read(other / "summary.json")["native"] == meta["native"],
                    "Different runtime or logger result",
                )
            if deep:
                if task == "macro":
                    native = check_placement(cache, results, folder, data)
                else:
                    require(files_hash(folder / "exdata") == meta["observer"], "Changed observer")
                    native = check_bbob(cache, results, folder, data, part)
                require(native == meta["native"], "Native report differs")
            item = dict(
                cases=len(data),
                calls=meta["calls"],
                summary=digest(folder / "summary.json"),
                native=meta["native"],
                reference_file_matches=len(variants),
            )
            if part == "dev":
                expected = (
                    {"composite": meta["native"]["composite"]}
                    if task == "macro"
                    else {"curves": read(results / "bbob-dev-curves.json")["native_CDFs"]}
                )
                require(
                    read(offer) == dict(proposed=True, dispatched=False, content=expected),
                    "Unexpected validation fields",
                )
                item.update(feedback=digest(offer))
            else:
                views = results / "proposed-fit" / task
                expected = {f"entry_{i}.jsonl" for i in range(1, len(data) + 1)}
                require(
                    views.is_dir()
                    and {p.name for p in views.iterdir()} == expected
                    and all(p.is_file() and not p.is_symlink() for p in views.iterdir()),
                    "Unexpected Fit output",
                )
                if deep:
                    # Reconstruct public rows independently of the stored file names.
                    from .fit_view import prepare

                    prepare(task, folder, views, cache, verify=True)
                item.update(
                    fit_files=files_hash(views), fit_bytes=sum(p.stat().st_size for p in views.iterdir())
                )
            output[task][part] = item
    require(
        sum(x["calls"] for x in output["macro"].values()) == 3200
        and sum(x["calls"] for x in output["bbob"].values()) == 1739602,
        "A reference count differs",
    )
    return dict(
        scope="Reviewed reference programs, independent Fit and Dev. Not a model comparison.",
        results=output,
        new_test_calls=0,
        model_calls=0,
        dispatched=False,
    )


def confirm(home):
    result = audit(home, deep=False)
    require(result == read(home / "bench-results/split-check.json"), "Reference receipt changed")
    return result["results"]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--home", type=Path, default=REPO.parent)
    cli.add_argument("--out", type=Path, help="New file. Use --verify to compare with a saved file.")
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    result = audit(args.home)
    if args.verify:
        require(
            result == read(args.out or args.home / "bench-results/split-check.json"),
            "Different full replay",
        )
        print("Separate Fit and Dev match both references.")
    else:
        publish(result, args.out)
