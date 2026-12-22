"""SAT12-INDU Dev-only interface check against the OASC validator."""

import argparse
import math
from collections import Counter
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory

from preflight.aslib_check import prepare
from preflight.projections import project_aslib
from transfer_review.checks.common import index, publish, require
from transfer_review.review import sha

from .feedback import aggregate
from .worker_io import worker

FIRST = b"""from pathlib import Path
def respond(request):
    assert set(request)=={"features","available","cutoff"}
    assert len(request["features"])==4 and len(request["available"])==31
    assert len(list(Path("/fit").glob("*.arff")))==4
    return request["available"][0]
"""


def subset(scenario, phase):
    require(phase in ("fit", "dev"), "Training splits only")
    part = copy(scenario)
    part.instances = [r["case_id"] for r in index("aslib") if r["outer1"] == phase]
    for key in (
        "feature_cost_data",
        "feature_data",
        "feature_runstatus_data",
        "performance_data",
        "runstatus_data",
    ):
        setattr(part, key, getattr(scenario, key).loc[part.instances])
    part.cv_data = None
    return part


def features(dev, key):
    used = 0.0
    records = []
    for step in dev.feature_steps_default:
        cost = float(dev.feature_cost_data.at[key, step])
        status = dev.feature_runstatus_data.at[key, step]
        require(math.isfinite(cost) and cost >= 0, "Invalid feature cost")
        used += cost
        elapsed = dev.algorithm_cutoff_time
        if status == "presolved" and used <= elapsed:
            return records, used, "presolved"
        if used >= elapsed:
            return records, used, "cutoff"
        values = {}
        for name in dev.feature_group_dict[step]["provides"]:
            x = float(dev.feature_data.at[key, name])
            values[name] = None if math.isnan(x) else x
        records.append({"group": step, "cost": cost, "status": status, "values": values})
    return records, used, "choice"


def evaluate(cache, program):
    scenario = prepare(cache)
    from validation.validate import Validator

    fit, dev = (subset(scenario, p) for p in ("fit", "dev"))
    steps = dev.feature_steps_default
    cutoff = dev.algorithm_cutoff_time
    require(
        steps == ["Pre", "Basic", "KLB", "CG"] and cutoff == 1200 and len(dev.algorithms) == 31,
        "Changed feature or solver contract",
    )
    require(len(fit.instances) == 700 and len(dev.instances) == 351, "Split")
    counts = Counter()
    scores = {}
    schedules = {}
    with TemporaryDirectory(prefix="fit-records-") as temp:
        root = Path(temp)
        project_aslib(cache, root)
        for key in dev.instances:
            batch, used, status = features(dev, key)
            counts[status] += 1
            schedules[key] = list(steps)
            if status != "choice":
                scores[key] = used if status == "presolved" else 10 * cutoff
                continue
            with worker(program, fit=root / "1") as send:
                solver = send({"features": batch, "available": list(dev.algorithms), "cutoff": cutoff})
            require(type(solver) is str and solver in dev.algorithms, "Expected one legal solver")
            schedules[key].append(solver)
            total = used + float(dev.performance_data.at[key, solver])
            ok = dev.runstatus_data.at[key, solver] == "ok" and total <= cutoff
            scores[key] = total if ok else 10 * cutoff
            if counts["choice"] % 100 == 0:
                print("Choices", counts["choice"], flush=True)
    stats = Validator().validate_runtime(schedules, dev, fit)
    require(
        math.isclose(math.fsum(scores.values()), stats.par10, rel_tol=1e-12)
        and stats.solved + stats.timeouts == len(scores),
        "OASC validation failed",
    )
    return {
        "task": "aslib",
        "program": sha(program),
        "host_only": dict(counts),
        "fit_rows": len(fit.instances),
        "dev_rows": len(scores),
        "feedback": aggregate("aslib", scores),
        "oasc_match": True,
        "model_calls": 0,
        "test_evaluations": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    publish(evaluate(args.cache.resolve(), FIRST), args.out)
