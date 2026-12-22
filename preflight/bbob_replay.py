"""Independent portability audit of the released Fit/Dev run. No Test queries."""

from __future__ import annotations
from pathlib import Path
from contextlib import chdir
import argparse
import csv
import json
import math
import platform
import os
import cocoex
from scipy.optimize import fmin
from protocols.bbob.run import YEAR, INSTANCES, versions, capture_random_state, files_hash
from protocols.bbob.index_cache import load_catalogs, local_cocopp
from transfer_review.checks.bbob import Capped, LimitReached, hit_digest
from transfer_review.checks.common import BASE, ARCHIVE, rows, digest, lock_input, index, require, publish


def replay():
    suite = cocoex.Suite("bbob", YEAR, "")
    repeater = cocoex.ExperimentRepeater(1)
    manifest = {r["case_id"]: r for r in index("bbob")}
    stream = BASE / "reference/nelder_mead_rng.json"
    require(
        digest(stream) == "22bad680a55727fea9dfa09990242d98ded6a7665f25add47057b99352025266", "Wrong RNG"
    )
    lock_input(ARCHIVE / "coco_bbob.csv")
    old = {
        tuple(int(r[x]) for x in ("function", "dimension", "instance")): int(r["evaluations"])
        for r in rows(ARCHIVE / "coco_bbob.csv")
        if r["solver"] == "nelder-mead"
    }
    require(len(old) == len(manifest) == 2160, "Wrong inventory")
    capture_random_state(stream)
    observers = {
        s: cocoex.Observer("bbob", "result_folder: " + s + " algorithm_name: scipy_fmin")
        for s in ("fit", "dev")
    }
    records = {}
    skips = 0
    try:
        for p in suite:
            f, n, i = p.id_triple
            key = f"f{f:02d}/d{n}/i{i}"
            part = manifest[key]["part"]
            if part == "test":
                require(i in INSTANCES[-5:], "Held-out position")
                p.initial_solution_proposal(INSTANCES.index(i))
                require(p.evaluations == 0, "Test must remain untouched")
                skips += 1
                continue
            require(sum(repeater.trials(p)) == INSTANCES.index(i), "Start order")
            limit = int(manifest[key]["native_or_project_limit"])
            require(limit == 100 * n and p.evaluations == 0, "Start/budget")
            p.observe_with(observers[part])
            start = repeater.initial_solution_proposal(p)
            solver = Capped(p, limit)
            try:
                x = fmin(solver, start, disp=False)
                solver(x)
            except LimitReached:
                pass
            repeater.track(p)
            require(
                solver.calls == p.evaluations <= limit
                and bool(p.final_target_hit) == (solver.first_hit is not None),
                "Counter, cap or final target mismatch",
            )
            records[f, n, i] = dict(
                case_id=key,
                part=part,
                calls=solver.calls,
                limit=limit,
                first_hit=solver.first_hit,
                archive_capped=min(old[f, n, i], limit),
            )
    finally:
        suite.free()
        # cocoex 2.8.4 releases the native handles on final reference drop.
        observers.clear()
    require(skips == 720 and len(records) == 1440, "Incomplete run")
    return records


def verify_observers(cp, records, parts=("fit", "dev")):
    require(parts in (("fit",), ("dev",), ("fit", "dev")), "Only Fit and Dev observers")
    out = {}
    with Path("targets.csv").open("x", newline="") as fp:
        log = csv.writer(fp)
        log.writerow(("part", "function", "dimension", "delta", "instances", "hits", "ert"))
        for part in parts:
            seen = set()
            targets = 0
            data = cp.pproc.DataSetList(str(Path("exdata") / part))
            require(len(data) == 144, "Incomplete observer output")
            for ds in data:
                cases = [(ds.funcId, ds.dim, i) for i in ds.instancenumbers]
                require(ds.precision == 1e-8 and not seen.intersection(cases), "Observer mismatch")
                require(
                    [records[k]["calls"] for k in cases] == list(ds.readmaxevals), "Observed call count"
                )
                actual = [int(v) if math.isfinite(v) else None for v in ds.detEvals([ds.precision])[0]]
                require(actual == [records[k]["first_hit"] for k in cases], "Observer first hit differs")
                seen.update(cases)
                # The achieved breakpoints depend on the solver. Compare the
                # complete COCO pprldmany grid, including unachieved targets.
                grid = cp.testbedsettings.GECCOBBOBTestbed.settings["pprldmany_target_values"]
                require(len(grid) == 51, "Changed BBOB reference target grid")
                for t, hits, ert, times in zip(
                    grid,
                    ds.detSuccesses(grid, raw_values=True),
                    ds.detERT(grid),
                    ds.detEvals(grid),
                    strict=True,
                ):
                    require(int(hits) == sum(math.isfinite(v) for v in times), "Success count mismatch")
                    total = sum(
                        int(v) if math.isfinite(v) else int(maxeval)
                        for v, maxeval in zip(times, ds.readmaxevals, strict=True)
                    )
                    expected = total / int(hits) if hits else math.inf
                    require(ert == expected, "Unsuccessful trials must contribute the actual cost")
                    log.writerow(
                        (part, int(ds.funcId), int(ds.dim), float(t), len(cases), int(hits), float(ert))
                    )
                    targets += 1
            require(seen == {k for k, v in records.items() if v["part"] == part}, "Missing records")
            out[part] = dict(
                datasets=len(data),
                target_rows=targets,
                instances=len(seen),
                calls=sum(records[k]["calls"] for k in seen),
                hits=sum(records[k]["first_hit"] is not None for k in seen),
            )
    return out


def audit(cache, out):
    catalogs = load_catalogs(cache)
    lock = versions()
    out.mkdir(parents=True, exist_ok=False)
    with chdir(out):
        os.environ["MPLCONFIGDIR"] = str(out / "mpl")
        records = replay()
        with Path("cases.csv").open("x", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=list(next(iter(records.values()))))
            writer.writeheader()
            writer.writerows(records.values())
        hits = hit_digest({r["case_id"]: r["first_hit"] for r in records.values()})
        ref = json.loads((BASE / "reference/bbob_observer.json").read_bytes())
        delta = [r for r in records.values() if r["calls"] != r["archive_capped"]]
        with local_cocopp(catalogs) as cp:
            parts = verify_observers(cp, records)
        summary = dict(
            scope="Mac portability diagnostic, Fit + Dev only, same archived starts and 100D cap",
            platform=platform.platform(),
            versions=lock,
            fresh_test_calls=0,
            by_part=parts,
            first_hit_digest=hits,
            all_first_hits_match=hits == ref["capped_fit_dev_sha256"],
            exact_counts_match=not delta,
            changed_calls=len(delta),
            differences=delta,
            net_change=sum(r["calls"] - r["archive_capped"] for r in delta),
            files={s: digest(Path(s)) for s in ("targets.csv", "cases.csv", "rng.json")},
            observer=files_hash(Path("exdata")),
        )
        publish(summary, Path("summary.json"))
        print(
            parts,
            "first_hits_equal",
            summary["all_first_hits_match"],
            "changed",
            len(delta),
            "net",
            summary["net_change"],
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    audit(a.cache.resolve(), a.out.resolve())
