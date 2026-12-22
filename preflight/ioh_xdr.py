"""Read the three pinned PBO archives offline, using only Python's standard library.
No conversion of stored scores or imputation of missing evaluations.
"""

import argparse
from collections import Counter
from decimal import Decimal
import gzip
from io import BytesIO
from itertools import product
from math import isfinite
from pathlib import Path
import struct

from preflight.ioh_history import HISTORY, verify
from transfer_review.checks.common import digest, publish, require

PUBLIC = ("26e9b176e420b41ec8b223edd0240791bfe842f5", 9650231)
# arXiv:1912.09237, Table 1 (F1 through F23). No table for d=16 or 100.
TARGETS = {
    64: [
        64,
        64,
        2080,
        32,
        57,
        21,
        64,
        33,
        64,
        63.2,
        32,
        57,
        21,
        43.8,
        33,
        64,
        64,
        3.981492,
        128,
        230.4,
        384,
        28,
        8,
    ],
    625: [
        625,
        625,
        195625,
        312,
        562,
        208,
        576.4,
        314,
        625,
        625,
        312,
        562,
        208,
        36.6,
        314,
        625,
        625,
        4.2655266,
        1242,
        2420,
        3532.8,
        268.4,
        24,
    ],
}


def datasets(path, *, traces=False):
    """Skip large arrays except for requested top-level RT and FV matrices."""
    stream = BytesIO(gzip.decompress(path.read_bytes()))

    def integer():
        return struct.unpack(">i", stream.read(4))[0]

    require(stream.read(2) == b"X\n", "Expected XDR")
    version = integer()
    require(version in (2, 3), "Unknown R serialization")
    stream.read(8)  # R writer and minimum reader versions
    if version == 3:
        stream.read(integer())  # native encoding
    symbols = [None]
    rows = []

    def read(depth=0):
        flags = integer()
        kind = flags & 255
        if kind == 254:  # NIL
            return None
        if kind == 255:
            return symbols[flags >> 8 or integer()]
        if kind == 1:  # symbol
            symbols.append(read())
            return symbols[-1]
        if kind == 2:  # tagged pairlist of attributes
            require(flags & 1024 and not flags & 512, "Unexpected pairlist")
            key, value, tail = read(), read(), read()
            return {key: value, **(tail or {})}
        n = integer()
        if kind == 9:
            return None if n == -1 else stream.read(n).decode("utf8")
        require(n >= 0, "Unexpected long vector")
        if kind in (10, 13, 14):  # logical, integer, real
            fmt, width = ("d", 8) if kind == 14 else ("i", 4)
            if n > 11 and not (traces and depth == 2):
                stream.seek(n * width, 1)
                result = None
            else:
                result = struct.unpack(f">{n}{fmt}", stream.read(n * width))
        elif kind in (16, 19):  # character vector or list
            result = [read(depth + 1) for _ in range(n)]
        else:
            raise ValueError(f"Unexpected XDR type {kind}")
        if flags & 512:
            attrs = read()
            if traces and depth == 2 and "dim" in attrs:
                return attrs["dim"], attrs["dimnames"][0], result
            if attrs.get("class") == ["DataSet", "list"]:
                if traces:
                    require(attrs["names"][:2] == ["RT", "FV"], "Unexpected trace names")
                    attrs["RT"], attrs["FV"] = result[:2]
                rows.append(attrs)
        return result

    root = read()
    require(len(rows) == len(root) and not stream.read(1), "Incomplete archive")
    return version, rows


def inspect(path, blob, size):
    require(verify(path, blob, size), f"Missing or changed archive {path.name}")
    version, rows = datasets(path)
    data = {(r["algId"][0], int(r["funcId"][0]), int(r["DIM"][0])): r for r in rows}
    require(len(data) == len(rows), "Duplicate algorithm/function/dimension")
    algorithms = sorted({a for a, f, n in data})
    dims = (16, 64, 100, 625)
    missing = sorted(set(product(algorithms, range(1, 24), dims)) - data.keys())
    ids = {tuple(map(int, r["instance"])) for r in rows}
    require(
        len(ids) == 1
        and all(len(r["maxRT"]) == len(r["finalFV"]) == len(r["instance"]) == 11 for r in rows),
        "Inconsistent runs",
    )
    summaries = {}
    for n in dims:
        budget = (5 if n == 625 else 100) * n * n  # paper section 5.1
        excess = Counter()
        unknown = []
        maxima = {}
        reconstructed = {}
        for (alg, f, dim), r in data.items():
            if dim != n:
                continue
            for pos, (rt, fv) in enumerate(zip(r["maxRT"], r["finalFV"], strict=True), 1):
                if not isfinite(rt):
                    unknown.append((alg, f, pos))
                elif rt > budget:
                    excess[alg, int(rt - budget)] += 1
                require(isfinite(fv), "Missing final objective")
                maxima[f] = max(maxima.get(f, fv), fv)
            if n in TARGETS:
                # Retrospective check, not an official rule: R quantile(.02, type=7) for 11 runs.
                first, second = sorted(r["finalFV"])[:2]
                q = (4 * Decimal(str(first)) + Decimal(str(second))) / 5
                reconstructed[f] = max(reconstructed.get(f, q), q)
        observed = [maxima[f] for f in range(1, 24)]
        summaries[n] = dict(
            budget=budget,
            max_finalFV=observed,
            missing_maxRT_alg_f_run=unknown,
            maxRT_above_budget_alg_excess_count=[(*k, v) for k, v in sorted(excess.items())],
        )
        if n in TARGETS:
            targets = list(enumerate(TARGETS[n], 1))
            summaries[n].update(
                below_table=[f for f, t in targets if maxima[f] < t],
                above_table=[f for f, t in targets if maxima[f] > t],
                retrospective_max_q02=[float(reconstructed[f]) for f, _ in targets],
                q02_differences=[f for f, t in targets if reconstructed[f] != Decimal(str(t))],
            )
    return dict(
        git_blob=blob,
        sha256=digest(path),
        xdr_version=version,
        rows=len(rows),
        algorithms=algorithms,
        missing_alg_f_dim=missing,
        instance_ids=ids.pop(),
        dimensions=summaries,
    )


def audit(refs):
    sources = {"ioh-archive.rds": PUBLIC}
    sources.update({f"history-{commit[:7]}.rds": v for commit, v in HISTORY.items()})
    return dict(
        scope="Archived metadata only. Arrays follow F1 to F23. No new objective calls.",
        hypothesis="Post hoc only. Max across algorithms of (4 * smallest + second smallest) / 5, for 11 finalFV values each. Not a scoring rule.",
        paper_table_1=TARGETS,
        archives={name: inspect(refs / name, *v) for name, v in sources.items()},
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--refs", required=True, type=Path)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    publish(audit(args.refs), args.out)
