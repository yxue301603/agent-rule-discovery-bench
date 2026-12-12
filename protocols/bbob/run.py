"""Run the COCO Python reference examples on the unfiltered BBOB 2023 suite."""
from __future__ import annotations

import argparse
import csv
import hashlib
from importlib.metadata import version
from itertools import product
import json
import math
import os
from pathlib import Path
import sys
import time

if __package__:
    from .index_cache import ARCHIVE_REV, load_catalogs, local_cocopp, prepare
    from .solver_bridge import external_fmin
else:
    from index_cache import ARCHIVE_REV, load_catalogs, local_cocopp, prepare
    from solver_bridge import external_fmin

YEAR = "year: 2023"
DIMENSIONS = (2, 3, 5, 10, 20, 40)
FUNCTIONS = tuple(range(1, 25))
INSTANCES = (*range(1, 6), *range(101, 111))
PROBLEMS = frozenset(product(FUNCTIONS, DIMENSIONS, INSTANCES))
TRIAL_FIELDS = ("function", "dimension", "instance", "evaluations", "final_target_hit", "seconds")
LOCK = Path(__file__).with_name("requirements.txt")
EXPERIMENT_REV = "5702f2137e1c988676efbe8869ace42fe21b0df9"
EXAMPLE_FOLDERS = {
    "random-search": "random_search_of_cocoex.solvers_1D_on_bbob",
    "nelder-mead": "fmin_of_scipy.optimize._optimize_1D_on_bbob",
}
ERT_FIELDS = ("function", "dimension", "target_delta", "trials", "successes", "ert")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files_hash(root):
    """Content hash including relative paths. No timestamps or absolute paths."""
    h = hashlib.sha256()
    for f in sorted(root.rglob("*"), key=lambda x: x.relative_to(root).as_posix()):
        if f.is_file():
            h.update((f.relative_to(root).as_posix() + "\0" + digest(f) + "\n").encode())
    return h.hexdigest()


def dump(path, value):
    with Path(path).open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def versions():
    found = {}
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        package, expected = line.split("==")
        found[package] = version(package)
        require(found[package] == expected, f"install {package}=={expected} in a separate venv")
    return found


def suite_metadata():
    import cocoex
    suite = cocoex.Suite("bbob", YEAR, "")
    try:
        ids = [p.id_triple for p in suite]
        require(len(ids) == len(PROBLEMS) and set(ids) == PROBLEMS, "unexpected BBOB suite")
        return dict(suite="bbob", year=2023, dimensions=DIMENSIONS, functions=len(FUNCTIONS),
                    instance_ids=INSTANCES, problems=len(ids), official_fe_limit=None,
                    examples_revision=EXPERIMENT_REV, packages=versions())
    finally:
        suite.free()


def capture_random_state(replay_rng):
    """The examples draw from NumPy's legacy global RNG. No extra seed policy."""
    import numpy as np
    if replay_rng is not None:
        kind, keys, pos, cache, value = json.loads(replay_rng.read_bytes())
        require(kind == "MT19937" and len(keys) == 624 and
                all(type(v) is int and 0 <= v <= 0xffffffff for v in keys) and
                any(keys) and type(pos) is int and 0 <= pos <= 624 and
                cache in (0, 1) and math.isfinite(value), "invalid saved RNG state")
        np.random.set_state((kind, np.array(keys, dtype=np.uint32), pos, cache, value))
    kind, keys, pos, cache, value = np.random.get_state()
    dump("rng.json", [kind, keys.tolist(), pos, cache, value])


def collect(solver, source, replay_rng):
    """Run the actual observer and termination logic from the named examples."""
    import cocoex
    import scipy.optimize
    metadata = suite_metadata()
    metadata.update(solver=solver, python=sys.version.split()[0],
                    source_sha256=hashlib.sha256(source).hexdigest() if source is not None else None,
                    example_budget_multiplier=1, score_scope="single algorithm")
    suite = cocoex.Suite("bbob", YEAR, "")
    if solver == "random-search":
        # example_experiment_complete.py 1 (single batch)
        folder = EXAMPLE_FOLDERS[solver]
        label = " algorithm_name: cocoex.solvers.random_search"
        repeat = cocoex.ExperimentRepeater(1, min_successes=min(4 + len(INSTANCES) / 5, 11),
                                            max_sweeps=100)
    else:
        # example_experiment_simple.py, including the original starting point rule
        label = ""
        if solver == "external":
            folder = "solver_" + metadata["source_sha256"][:16]
            label = " algorithm_name: " + folder
        else:
            folder = EXAMPLE_FOLDERS[solver]
        repeat = cocoex.ExperimentRepeater(1)
    observer = cocoex.Observer("bbob", "result_folder: " + folder + label)
    require(Path(observer.result_folder) == Path("exdata") / folder, "observer path mismatch")
    capture_random_state(replay_rng)
    try:
        with Path("trials.csv").open("x", newline="", encoding="utf-8") as f:
            log = csv.writer(f)
            log.writerow(TRIAL_FIELDS)
            while not repeat.done():
                for problem in suite:
                    if repeat.done(problem):
                        continue
                    problem.observe_with(observer)
                    t0 = time.perf_counter()
                    if solver == "random-search":
                        d = problem.dimension
                        best = cocoex.solvers.random_search(problem, [-5] * d, [5] * d, d)
                    elif solver == "nelder-mead":
                        best = scipy.optimize.fmin(problem, repeat.initial_solution_proposal(problem),
                                                   disp=False)
                    else:
                        best = external_fmin(problem, repeat.initial_solution_proposal(problem), source)
                    problem(best)  # counted by both upstream examples, even for a duplicate
                    elapsed = time.perf_counter() - t0
                    repeat.track(problem)
                    log.writerow([*problem.id_triple, problem.evaluations, int(problem.final_target_hit),
                                  elapsed])
    finally:
        suite.free()
        # v2.8.4 Observer.free() tries to call a Cython-only __dealloc__ from
        # Python. Release the reference as in the upstream example instead.
        del observer
    metadata.update(folder=folder, raw_sha256=files_hash(Path("exdata")),
                    trials_sha256=digest(Path("trials.csv")), rng_sha256=digest(Path("rng.json")))
    dump("raw.json", metadata)
    return verify_raw()[0]


def verify_raw():
    raw = json.loads(Path("raw.json").read_bytes())
    require(raw["suite"] == "bbob" and raw["year"] == 2023 and
            raw["dimensions"] == list(DIMENSIONS) and raw["instance_ids"] == list(INSTANCES) and
            raw["problems"] == len(PROBLEMS) and raw["functions"] == 24 and
            raw["examples_revision"] == EXPERIMENT_REV and raw["example_budget_multiplier"] == 1 and
            raw["solver"] in ("random-search", "nelder-mead", "external"), "wrong run profile")
    require(raw["packages"] == versions(), "dependency versions changed")
    require(raw["score_scope"] == "single algorithm" and raw["official_fe_limit"] is None,
            "unexpected score scope or budget")
    source = raw["source_sha256"]
    if raw["solver"] == "external":
        require(isinstance(source, str) and len(source) == 64 and
                set(source) <= set("0123456789abcdef") and raw["folder"] == "solver_" + source[:16],
                "unexpected solver identity")
    else:
        require(source is None and raw["folder"] == EXAMPLE_FOLDERS[raw["solver"]],
                "unexpected example identity")
    require(digest(Path("rng.json")) == raw["rng_sha256"], "RNG state changed")
    require(digest(Path("trials.csv")) == raw["trials_sha256"], "trial records changed")
    root = Path("exdata")
    require(len(list(root.iterdir())) == 1 and next(root.iterdir()).name == raw["folder"],
            "unexpected observer directory")
    require(files_hash(root) == raw["raw_sha256"], "observer files changed")
    data = root / raw["folder"]
    expected = {f"bbobexp_f{f}.info" for f in FUNCTIONS}
    for f, d, suffix in product(FUNCTIONS, DIMENSIONS, ("dat", "tdat", "rdat", "mdat")):
        expected.add(f"data_f{f}/bbobexp_f{f}_DIM{d}.{suffix}")
    actual = {p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()}
    require(actual == expected, "incomplete observer files")
    records = {}
    with Path("trials.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        require(tuple(reader.fieldnames or ()) == TRIAL_FIELDS, "invalid trial columns")
        for row in reader:
            key = tuple(int(row[name]) for name in TRIAL_FIELDS[:3])
            cost, hit, elapsed = int(row["evaluations"]), int(row["final_target_hit"]), float(row["seconds"])
            require(key in PROBLEMS and hit in (0, 1) and cost > 0 and
                    math.isfinite(elapsed) and elapsed >= 0, "invalid observed trial")
            if raw["solver"] == "random-search":
                require(cost == key[1] + 1, "random search must include the returned point")
            records.setdefault(key, []).append((cost, hit))
    require(set(records) == PROBLEMS, "incomplete suite coverage")
    if raw["solver"] != "external":
        require(all(len(v) == 1 for v in records.values()), "unexpected reference restart")
    totals = dict(solver=raw["solver"], problems=len(records),
                  trials=sum(map(len, records.values())),
                  evaluations=sum(cost for values in records.values() for cost, _ in values),
                  final_target_hits=sum(hit for values in records.values() for _, hit in values),
                  raw_sha256=raw["raw_sha256"])
    return totals, records, data


def ert_rows(cp, raw_folder, records):
    """Read ERT through cocopp, and independently check observation counts."""
    datasets = cp.pproc.DataSetList(str(raw_folder))
    require(len(datasets) == 144, "expected one DataSet per function and dimension")
    seen = set()
    rows = []
    for ds in sorted(datasets, key=lambda d: (d.dim, d.funcId)):
        group = ds.funcId, ds.dim
        require(ds.suite == "bbob" and group not in seen and ds.precision == 1e-8,
                "wrong observer suite, duplicate group or precision mismatch")
        seen.add(group)
        trials = [(i, records[(*group, i)][n][0])
                  for n in range(max(len(records[(*group, i)]) for i in INSTANCES))
                  for i in INSTANCES if len(records[(*group, i)]) > n]
        instances, costs = map(list, zip(*trials))
        require(instances == list(ds.instancenumbers), "observer instance order changed")
        require(costs == list(ds.readmaxevals), "observer function-call counts disagree")
        target = ds.precision
        hits = int(ds.detSuccesses([target], raw_values=True)[0])
        require(hits == sum(h for i in INSTANCES for _, h in records[(*group, i)]),
                "observer and final_target_hit disagree")
        ert = float(ds.detERT([target])[0])
        require((hits > 0 and math.isfinite(ert) and ert > 0) or
                (hits == 0 and ert == math.inf), "invalid ERT")
        rows.append([*group, target, len(instances), hits, ert])
    require(seen == set(product(FUNCTIONS, DIMENSIONS)), "missing ERT group")
    return rows


def check_plots():
    required = {"index.html", "pprldistr.html", "pprldmany.html", "pptable.html",
                "pprldistr_05D_noiselessall.svg", "pprldistr_20D_noiselessall.svg"}
    available = {p.name for p in Path("ppdata").rglob("*") if p.is_file() and p.stat().st_size}
    require(required <= available, f"incomplete cocopp report, missing {required - available}")


def postprocess(catalogs):
    totals, records, folder = verify_raw()
    require(not any(Path(f).exists() for f in ("summary.json", "ppdata", "ert.csv")),
            "postprocessing output already exists; use a fresh copy of the raw run")
    with local_cocopp(catalogs) as cp:
        rows = ert_rows(cp, folder, records)
        cp.main(["--no-interactive", str(folder)])  # original single-algorithm report
    check_plots()
    with Path("ert.csv").open("x", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(ERT_FIELDS)
        w.writerows(rows)
    totals.update(ert_groups=len(rows), archive_revision=ARCHIVE_REV,
                  raw_json_sha256=digest(Path("raw.json")), ert_sha256=digest(Path("ert.csv")),
                  ppdata_sha256=files_hash(Path("ppdata")))
    dump("summary.json", totals)
    return totals


def audit(catalogs):
    totals, records, folder = verify_raw()
    summary = json.loads(Path("summary.json").read_bytes())
    require(all(summary[k] == v for k, v in totals.items()), "invalid totals")
    require(summary["raw_json_sha256"] == digest(Path("raw.json")), "run metadata changed")
    check_plots()
    require(summary["ppdata_sha256"] == files_hash(Path("ppdata")), "plots changed")
    require(summary["ert_sha256"] == digest(Path("ert.csv")), "ERT file changed")
    with local_cocopp(catalogs) as cp:
        rows = ert_rows(cp, folder, records)
    with Path("ert.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        require(tuple(next(reader, ())) == ERT_FIELDS, "invalid ERT columns")
        exported = list(reader)
    require(summary["ert_groups"] == len(rows) and exported == [list(map(str, row)) for row in rows],
            "ERT re-read disagrees")
    require(summary["archive_revision"] == ARCHIVE_REV, "wrong archive revision")
    return summary


def parser():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("inspect", "prepare", "run", "collect", "postprocess", "audit", "audit-raw"):
        cmd = sub.add_parser(name, allow_abbrev=False)
        if name not in ("inspect", "prepare"):
            cmd.add_argument("--output", type=Path, required=True,
                             help="new run directory for run/collect, existing for other commands")
        if name in ("prepare", "run", "postprocess", "audit"):
            cmd.add_argument("--cache", default=Path("tmp/bbob-index"), type=Path,
                             help="directory of pinned cocopp archive indexes")
        if name in ("run", "collect"):
            choice = cmd.add_mutually_exclusive_group()
            choice.add_argument("--solver", choices=("random-search", "nelder-mead"),
                                default="random-search")
            choice.add_argument("--solver-file", type=Path,
                                help="trusted, reviewed, local Python solver implementing fmin(fun, x0)")
            cmd.add_argument("--replay-rng", type=Path, help="reuse a saved host rng.json")
    return p


def main():
    args = parser().parse_args()
    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[k] = "1"
    if args.command == "prepare":
        prepare(args.cache)
        return {"indexes": len(load_catalogs(args.cache)), "revision": ARCHIVE_REV}

    def offline(event, args):
        if event in ("socket.connect", "urllib.Request"):
            raise RuntimeError("unexpected network access by the evaluator")

    sys.addaudithook(offline)
    if args.command == "inspect":
        return suite_metadata()
    catalogs = load_catalogs(args.cache) if hasattr(args, "cache") else None
    out = args.output.resolve()
    if args.command in ("run", "collect"):
        versions()
        source = args.solver_file.read_bytes() if args.solver_file is not None else None
        if source is not None:
            compile(source, "solver.py", "exec")
        replay = args.replay_rng.resolve(strict=True) if args.replay_rng else None
        out.mkdir(parents=True, exist_ok=False)
        os.chdir(out)
        raw_totals = collect("external" if source is not None else args.solver, source, replay)
        if args.command == "collect":
            return raw_totals
    else:
        os.chdir(out)
    os.environ["MPLBACKEND"] = "Agg"
    os.environ["MPLCONFIGDIR"] = str(out / ".mplconfig")
    if args.command == "audit-raw":
        return verify_raw()[0]
    if args.command == "audit":
        return audit(catalogs)
    return postprocess(catalogs)


if __name__ == "__main__":
    print(json.dumps(main(), sort_keys=True, allow_nan=False))
