"""HPO-B identity and transfer-size audit. No policy, no Test y evaluation."""

import argparse
from pathlib import Path
from collections import Counter
import json
import numpy as np
import gc
from protocols.hpob.run import FILES, SPLITS, SEEDS, TRIALS
from transfer_review.checks.common import require, index, publish, digest


def audit(data):
    for name, h in (FILES | SPLITS).items():
        require(digest(data / name) == h, "File changed")
    init = json.loads((data / "bo-initializations.json").read_bytes())
    pairs = {r["group"]: r["part"] for r in index("hpob")}
    test = {}
    config_map = {}
    ds = {}
    size = 0
    shape = Counter()
    found = set()
    for name, phase in (("test", "test"), ("train", "fit"), ("validation", "dev")):
        raw = json.loads((data / f"meta-{name}-dataset.json").read_bytes())
        ds[phase] = set()
        for sid, tables in raw.items():
            for dataset, table in tables.items():
                key = f"{sid}/{dataset}"
                require(pairs[key] == phase and key not in found, "Not an official split")
                found.add(key)
                ds[phase].add(dataset)
                X = np.asarray(table["X"], dtype="<f8")
                require(np.isfinite(X).all(), "Missing coordinates")
                X[X == 0] = 0
                if phase == "test":
                    size += X.nbytes
                    config_map.setdefault(sid, set()).update(row.tobytes() for row in X)
                    test[key] = X
                    shape["rows"] += len(X)
                elif sid in config_map:
                    config_map[sid].difference_update(row.tobytes() for row in X)
        del raw, table, tables, X
        gc.collect()
    require(found == set(pairs), "Missing combinations")
    for pair, X in test.items():
        sid, dsid = pair.split("/")
        seen = [i for i, row in enumerate(X) if row.tobytes() not in config_map[sid]]
        shape["repeated_rows"] += len(seen)
        shape["shared_pairs"] += int(bool(seen))
        shape["all_repeated_pairs"] += int(len(seen) == len(X))
        for seed in SEEDS:
            inds = init[sid][dsid][seed]
            shape["initial_rows"] += len(inds)
            shape["repeated_initial_rows"] += len(set(inds).intersection(seen))
            # A policy can keep an ordered pending pool locally. Check bijective
            # reconstruction at the native starting point without any Test actions.
            mask = np.ones(len(X), dtype=bool)
            mask[inds] = False
            remaining = np.arange(len(X))[mask]
            permutation = np.r_[np.array(inds), remaining]
            require(np.array_equal(X[permutation][np.argsort(permutation)], X), "Reconstruction")
    return dict(
        phase_pairs=Counter(pairs.values()),
        test_dataset_ids=len(ds["test"]),
        reused_dataset_ids=len(ds["test"] & (ds["fit"] | ds["dev"])),
        **shape,
        coordinate_bytes=size,
        repeated_full_observation_bytes_nominal=size * len(SEEDS) * TRIALS,
        scope="Numeric equality within a search space. Starting sets only, no actions or response matching.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    publish(audit(a.data), a.out)
