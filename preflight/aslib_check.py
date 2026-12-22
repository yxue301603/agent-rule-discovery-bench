"""Validate all ASlib data, costs, default feature overlap and OASC arithmetic.
No outer selection, solver selection experiment or trained policy.
"""

from collections import defaultdict
import math
import argparse
from pathlib import Path
import sys
import subprocess
import tempfile
from transfer_review.checks.common import index, publish, require, digest
from transfer_review.checks.folds import INPUTS, arff

REVS = {
    "OASC": "5fd779467000a106977449cd80db851827474ce5",
    "ASlibScenario": "c785d4ae524dd0f4624d4092eea62a05ee2830d4",
}


def prepare(cache):
    for name, expected in REVS.items():
        root = cache / "refs" / name

        def git(*args, root=root):
            return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

        require(
            git("rev-parse", "HEAD") == expected and not git("status", "--porcelain"), "Changed " + name
        )
        sys.path.insert(0, str(root))
    from aslib_scenario.aslib_scenario import ASlibScenario

    scenario = ASlibScenario()
    with tempfile.TemporaryDirectory() as tmp:
        for key, h in INPUTS.items():
            src = cache / "aslib" / key
            require(digest(src) == h, "ASlib input changed")
            (Path(tmp) / key.removeprefix("SAT12-INDU_")).symlink_to(src)
        scenario.read_scenario(tmp)
    return scenario


def audit(cache):
    scenario = prepare(cache)
    from validation.validate import Validator
    import numpy as np

    default = scenario.feature_steps_default
    require(len(scenario.instances) == 1167 and len(scenario.algorithms) == 31, "Unexpected scenario")
    for pos, key in enumerate(default):
        require(
            set(scenario.feature_group_dict[key].get("requires", [])) <= set(default[:pos]),
            "Invalid dependencies",
        )
    needed = [k for name in default for k in scenario.feature_group_dict[name]["provides"]]
    features = scenario.feature_data
    fold = {r["case_id"]: int(r["original_fold"]) for r in index("aslib")}

    def overlap(cols):
        groups = defaultdict(list)
        for i, row in features[cols].iterrows():
            if not row.isna().all():
                groups[tuple(None if np.isnan(x) else float(x) for x in row)].append(i)
        repeated = [ids for ids in groups.values() if len({fold[i] for i in ids}) > 1]
        pairs = []
        for outer in range(1, 11):
            dev = {(outer + j) % 10 + 1 for j in range(3)}
            test_train = test_fit = 0
            for ids in repeated:
                matches = sum(fold[x] == outer for x in ids)
                test_train += matches
                if any(fold[x] not in dev | {outer} for x in ids):
                    test_fit += matches
            pairs.append(
                dict(outer=outer, test_equal_to_fit=test_fit, test_equal_to_original_train=test_train)
            )
        return dict(
            columns=len(cols),
            repeated_nonempty_groups=len(repeated),
            repeated_cases=sum(map(len, repeated)),
            by_fold=pairs,
        )

    costs = scenario.feature_cost_data
    missing = 0
    for row in arff(cache / "aslib", "feature_costs"):
        for step in scenario.feature_steps:
            if row[step] == "?":
                missing += 1
                require(costs.loc[row["instance_id"], step] == 0, "Library cost handling changed")
    # An exhaustive consistency check over existing matrix columns, no ranking or fold selection.
    cutoff = scenario.algorithm_cutoff_time
    count = 0
    solved_by_feature = scenario.feature_runstatus_data[default].eq("presolved")
    full_cost = costs[default].sum(axis=1)
    for solver in scenario.algorithms:
        schedules = {i: [*default, solver] for i in scenario.instances}
        stats = Validator().validate_runtime(schedules, scenario, scenario)
        elapsed = full_cost + scenario.performance_data[solver]
        ok = scenario.runstatus_data[solver].eq("ok")
        for pos in reversed(range(len(default))):
            presolved = solved_by_feature[default[pos]]
            elapsed = elapsed.where(~presolved, costs[default[: pos + 1]].sum(axis=1))
            ok = ok | presolved
        valid = ok & (elapsed <= cutoff)
        expected = math.fsum(elapsed.where(valid, cutoff * 10))
        require(
            stats.solved == int(valid.sum()) and stats.timeouts == len(valid) - stats.solved,
            "OASC statuses",
        )
        require(math.isclose(expected, stats.par10, rel_tol=1e-12), "OASC PAR10 sum differs")
        count += len(valid)
    return dict(
        versions=REVS,
        scope="Host arithmetic check on all matrix columns. No selected fold or model score.",
        default_steps=default,
        imputed_zero_cost_cells_by_reader=missing,
        default_cost_mean=float(full_cost.mean()),
        presolved=int(solved_by_feature.any(axis=1).sum()),
        cutoff=cutoff,
        validated_entries=count,
        default=overlap(needed),
        all_features=overlap(list(features.columns)),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    opts = parser.parse_args()
    publish(audit(opts.cache.resolve()), opts.out)
