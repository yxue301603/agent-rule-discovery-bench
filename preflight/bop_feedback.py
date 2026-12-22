"""Archived KPI coverage and lossless applicable-field transport. Not a Dev policy."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from protocols.boptest.run import KPI, PRICES, has_supply, reference, schedule
from transfer_review.checks.common import ARCHIVE, index, lock_input, publish, require, rows
from transfer_review.review import Scope, TrainingLog, encode, sha


def pack(table):
    fields = {}
    for pos, record in enumerate(table):
        require(set(record) == set(KPI), "Incomplete KPI row")
        for name in KPI:
            value = record[name]
            if value is not None:
                fields[f"row{pos}_{name}"] = value
    return fields


def restore(fields, applicable):
    result = []
    used = set()
    for n, allowed in enumerate(applicable):
        row = {}
        for key in KPI:
            label = f"row{n}_{key}"
            row[key] = None
            if key in allowed:
                require(label in fields and fields[label] is not None, "Missing applicable field")
                row[key] = fields[label]
                used.add(label)
        result.append(row)
    require(used == set(fields), "Unexpected KPI for an unavailable supply")
    return result


def audit(source):
    data = ARCHIVE / "boptest.csv"
    lock_input(data)
    cases = schedule(source)
    by_building = {r["group"]: r["part"] for r in index("boptest")}
    records = {(r["building"], r["price"], r["period"], int(r["day"])): r for r in rows(data)}
    require(len(cases) == len(records) == 60 and set(records) == set(cases), "Case roster")
    groups = defaultdict(dict)
    mask, table = [], []
    differences = []
    for case in cases:
        bld, price, name, day = case
        part = by_building[bld]
        vals = {k: float(records[case][k]) if records[case][k] else None for k in KPI}
        groups[part, bld, name, day][price] = vals
        if reference(source, case) is None:
            file = source / "baselines/csv" / ("df_kpi_" + bld + ".csv")
            days = [
                int(r["Scenario"].split("+Day")[1])
                for r in rows(file)
                if r["test_day"] == name and r["Scenario"].split("+")[0] == price
            ]
            differences.append(
                dict(building=bld, period=name, schedule_day=day, price=price, published_days=days)
            )
        if part == "dev":
            mask.append({k for k in KPI if has_supply(bld, k)})
            table.append(vals)
    unchanged = Counter()
    changed_costs = Counter()
    parts = Counter()
    for (part, _bld, _name, _day), values in groups.items():
        require(set(values) == set(PRICES), "Incomplete tariff comparison")
        parts[part] += 1
        unchanged[part] += int(
            all(
                len({row[k] for row in values.values()}) == 1
                for k in KPI
                if k not in ("time_rat", "cost_tot")
            )
        )
        changed_costs[part] += int(len({row["cost_tot"] for row in values.values()}) == 3)
    fields = pack(table)
    scope = Scope("boptest", None, "dsh", "rehearsal-only", 1, "historical-kpi-roundtrip")
    log = TrainingLog(scope, b"Archive", reviewed_fields=frozenset(fields))
    log.fit(stage="fit", evidence=b"Historic native controller")
    version = log.register(candidate=b"Released empty controller", entries={})
    q = log.request_dev(version=version, prediction=b"Original KPI shape")
    _, out = log.receive(request_id=q, stage="dev", native=fields)
    require(restore(out, mask) == table, "KPI loss")
    return dict(
        scope="Historical published files and locally archived reference only. Not a new controller.",
        by_part_building_period=parts,
        triples_with_same_non_cost_physics=unchanged,
        triples_three_distinct_costs=changed_costs,
        missing_official_keys=differences,
        nominal_dev_cells=len(table) * len(KPI),
        numeric_fields=len(fields),
        missing_by_key=Counter(k for row in table for k in KPI if row[k] is None),
        reconstructed=sha(encode(table)),
        lossless=True,
        enabled_for_evaluation=False,
        new_simulations=0,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    publish(audit(a.source), a.out)
