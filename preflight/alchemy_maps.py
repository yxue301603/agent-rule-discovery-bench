"""Host-only, descriptive overlap diagnostics using the original DM Alchemy graph."""

from collections import defaultdict
import argparse
import itertools
from pathlib import Path
from protocols.alchemy import assets
from transfer_review.checks.common import index, publish, require


def audit(cache):
    assets.check_dependencies()
    assets.activate(cache)
    from protocols.alchemy import native

    assigned = {int(r["case_id"].split("-")[-1]): r["part"] for r in index("alchemy")}
    groups = defaultdict(lambda: defaultdict(list))
    for i, (chem, _) in enumerate(native.fixed_episodes()):
        part = assigned[i]
        groups["stone_map"][part].append(int(chem.stone_map.index()))
        groups["potion_map"][part].append((tuple(chem.potion_map.dim_map), tuple(chem.potion_map.dir_map)))
        edges = [
            (tuple(x.coords), tuple(y.coords))
            for x, values in chem.graph.edge_list.edges.items()
            for y in values
        ]

        def relabel(order, edges=edges):
            return tuple(sorted(tuple(tuple(site[j] for j in order) for site in edge) for edge in edges))

        groups["latent_edges"][part].append(relabel((0, 1, 2)))
        groups["edges_modulo_axis_permutation"][part].append(
            min(relabel(p) for p in itertools.permutations(range(3)))
        )
    result = {}
    for name, parts in groups.items():
        require([len(parts[k]) for k in ("fit", "dev", "test")] == [400, 300, 300], "Missing episodes")
        train = set(parts["fit"]) | set(parts["dev"])
        result[name] = dict(
            unique=len(train | set(parts["test"])),
            by_part={k: len(set(v)) for k, v in parts.items()},
            test_seen_in_fit=sum(v in set(parts["fit"]) for v in parts["test"]),
            test_seen_in_train=sum(v in train for v in parts["test"]),
        )
    return dict(overlap=result, actions=0, scope="Descriptive grouping only. No change to assignments.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    publish(audit(args.cache), args.out)
