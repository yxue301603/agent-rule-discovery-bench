"""Read-only checks of what the original splits do and do not hold out."""

import argparse
from collections import defaultdict
import csv
from io import StringIO
from pathlib import Path
import json
import hashlib
from zipfile import ZipFile
from importlib.metadata import version

from protocols.agentic_bbo.run import family_contract
from transfer_review.checks.common import index, require, publish, lock_input
from transfer_review.checks.nab import reader
from transfer_review.review import encode


def placement(root):
    parts = {r["case_id"]: r["part"] for r in index("macro")}
    requests = defaultdict(list)
    values = set()
    for row, _ref, prefix in family_contract(root, "BBOPlace"):
        key = row["task"] + "/" + str(row["seed"])
        raw = json.loads((root / "bbo/experiments/assets/main" / (row["case_id"] + ".json")).read_bytes())
        require(
            len(prefix) == 50 and raw["task_facts"]["domain_knowledge"], "Initial data or prior missing"
        )
        for record in prefix:
            xy = encode(record["config"])
            require(len(record["config"]) == 64, "Unexpected placement dimension")
            hpwl = record["objectives"]["hpwl"]
            requests[parts[key]].append((xy, hpwl))
            values.add(hpwl)
    positions = {x for x, y in requests["fit"]}
    observed = set(requests["fit"])
    return dict(
        starts=len(parts),
        initial_points=sum(map(len, requests.values())),
        distinct_positions=len({x for part in requests.values() for x, y in part}),
        distinct_hpwl=len(values),
        test_initial_points=len(requests["test"]),
        test_positions_seen_in_fit=sum(x in positions for x, y in requests["test"]),
        test_pairs_seen_in_fit=sum(row in observed for row in requests["test"]),
    )


def movies(path):
    lock_input(path)
    result = []
    with ZipFile(path) as z:

        def read(name):
            return [tuple(map(int, v.split())) for v in z.read("ml-100k/" + name).splitlines()]

        original = set(read("u.data"))
        for k in range(1, 6):
            train = read(f"u{k}.base")
            test = read(f"u{k}.test")
            require(
                len(original) == 100000 and set(train) | set(test) == original,
                "MovieLens rating or timestamp differs",
            )
            last = defaultdict(int)
            for user, _, _, time in train:
                last[user] = max(last[user], time)
            result.append(
                dict(
                    outer=k,
                    ratings=len(test),
                    earlier_than_known_for_user=sum(t < last[u] for u, _, _, t in test),
                )
            )
    return result


def pbo():
    import ioh

    require(version("ioh") == "0.4.2", "Wrong IOH release")

    def obj(f, i, n):
        return ioh.get_problem(f, i, n, ioh.ProblemClass.PBO)

    # Table 1, arXiv 1912.09237, figures 4 and 5. Not applied as stopping rules.
    historical = {64: [128, 230.4, 384], 625: [1242, 2420, 3532.8]}
    issues = []
    for n, values in historical.items():
        for f, target in enumerate(values, 19):
            native = obj(f, 1, n)
            upper = n * (f - 18)
            require(
                native.optimum.y == upper and native.state.evaluations == 0,
                "Inspect changed Ising definition",
            )
            if target > upper:
                issues.append(dict(function=f, n=n, old=target, upper=upper))
    # F22 metadata applies transform_objectives twice in v0.4.2. Compare to
    # equivalent raw max for OneMax, whose metadata uses a single transform.
    errors = []
    for n in (16, 64, 100, 625):
        even = n - n % 2
        raw = even // 2 + (even % 4 != 0)
        for i in (*range(1, 7), *range(51, 56)):
            mis = obj(22, i, n)
            control = obj(1, i, raw)
            require(mis.state.evaluations == control.state.evaluations == 0, "Metadata only")
            if mis.optimum.y != control.optimum.y:
                errors.append(dict(n=n, i=i, metadata=mis.optimum.y, one_transform=control.optimum.y))
    return dict(unreachable_ising_targets=issues, mis_metadata_differences=errors, objective_calls=0)


def nab(path):
    with ZipFile(path) as z:
        raw = reader(z)
        by_contents = defaultdict(set)
        total = 0
        for row in index("nab"):
            data = csv.DictReader(StringIO(raw("data/" + row["case_id"]).decode("utf-8-sig")))
            seq = [float(v["value"]) for v in data]
            require(len(seq) == int(row["native_or_project_limit"]), "Length changed")
            by_contents[hashlib.sha256(encode(seq)).hexdigest()].add(row["part"])
            total += 1
    return dict(
        streams=total,
        distinct_numeric_sequences=len(by_contents),
        exact_cross_part_duplicates=sum(len(a) > 1 for a in by_contents.values()),
    )


def audit(cache):
    return dict(
        macro=placement(cache / "macro/upstream"),
        pbo=pbo(),
        movielens=movies(cache / "movielens/ml-100k-selection.zip"),
        nab=nab(cache / "nab/nabsrc.zip"),
        new_test_runs=0,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    publish(audit(args.cache.resolve()), args.out)
