"""Three published 32-macro circuits from the AgenticBBO main evaluation panel.

Install the base requirements, then run `python chip_tasks.py --prepare` once.
The selector may call load(name).evaluate(z) to obtain one raw legal-layout
HPWL. The other methods expose host-side verification only.
"""
import argparse
import csv
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from urllib.request import urlopen

import numpy as np

from ext_agentic import ASSETS, BASE, REVISION, verify


SOURCE_HASHES = {
    "adaptec3": "f1cc993cf93e9abcffa34f29e0121547c55c10d132fd67f2619305b05cfb1ef7",
    "bigblue2": "275dd8ce8405f6415567ec25eb9f65d132dd29107923a8446cce7f3a986fd47c",
    "superblue5": "5e99e368e4effd7d17325037d047e8c1972c72ff7a056f8003aeed77ae3d8c62",
}


def checked_path(name, prepare=False):
    expected = SOURCE_HASHES[name]
    filename = f"{name}__s2.json"
    path = ASSETS / filename
    url = f"{BASE}bbo/tasks/bboplace/assets/repair_bundles/{filename}"
    if prepare and not path.exists():
        with urlopen(url, timeout=45) as response:
            body = response.read()
        if sha256(body).hexdigest() != expected:
            raise ValueError(f"Upstream digest mismatch for {name}")
        with NamedTemporaryFile(dir=ASSETS, delete=False) as tmp:
            tmp.write(body)
        Path(tmp.name).replace(path)
    if not path.exists() or sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Missing or altered {filename}. Run chip_tasks.py --prepare with a clean cache.")
    return path


class Circuit:
    def __init__(self, name):
        path = checked_path(name)
        engine = import_module("outputs.agentic_assets.repair_backend")
        self.name = name
        self.source_sha256 = SOURCE_HASHES[name]
        self.engine = engine.RepairEvaluator(json.loads(path.read_text(encoding="utf-8")))
        if (self.engine.bundle["benchmark"], self.engine.bundle["seed"]) != (name, 2):
            raise ValueError("Frozen bundle is not for the requested circuit and instance")
        self.dim = 2 * len(self.engine.data.names)
        self.bounds = np.repeat(self.engine.data.grid, self.dim // 2)

    def geometry(self, z):
        point = np.asarray(z, dtype=float)
        if point.shape != (self.dim,) or not np.all(np.isfinite(point) & (np.abs(point) <= 1)):
            raise ValueError(f"Expected {self.dim} normalized coordinates in [-1, 1]")
        # Upstream performs grid quantization, bounds and overlap checks, repair,
        # and weighted HPWL including macro sizes and each pin's physical offset.
        return self.engine.evaluate((point + 1) * (self.bounds / 2))

    def evaluate(self, z):
        return float(self.geometry(z)["hpwl"])

    def frozen_initial(self):
        rows = self.engine.bundle["initializations"]
        coords = [[r["config"][k] for k in self.engine.data.config_names] for r in rows]
        return 2 * np.asarray(coords) / self.bounds - 1, np.array([r["hpwl"] for r in rows])

    def score_main(self, new_losses):
        """Score exactly 200 new evaluations following this circuit's frozen 50."""
        _, initial = self.frozen_initial()
        losses = list(new_losses)
        if len(initial) != 50 or len(losses) != 200:
            raise ValueError("Main-panel score requires the official 50 initial points and 200 new queries")
        with (ASSETS / "anchor_inventory.csv").open(encoding="utf-8", newline="") as stream:
            rows = [r for r in csv.DictReader(stream) if
                    (r["panel"], r["task"], r["seed"]) == ("main", f"bboplace_{self.name}_n32", "2")]
        anchors = {(-float(r["b"]), -float(r["r"])) for r in rows}
        if len(anchors) != 1:
            raise ValueError("Missing or conflicting official main-panel anchors")
        best, gp_loss = anchors.pop()
        if not np.isclose(best, min(initial), rtol=1e-12, atol=0):
            raise ValueError("Anchor does not match the frozen initialization")
        scorer = import_module("outputs.agentic_assets.scoring")
        return scorer.score_losses([*initial, *losses], 50, 200, gp_loss=gp_loss, family="BBOPlace")[0]


@lru_cache(maxsize=3)
def load(name):
    if name not in SOURCE_HASHES:
        raise ValueError(f"Unknown circuit {name!r}; choose from {', '.join(SOURCE_HASHES)}")
    verify()
    return Circuit(name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    verify(args.prepare)
    for name in SOURCE_HASHES:
        checked_path(name, args.prepare)
        case = load(name)
        points, expected = case.frozen_initial()
        started = perf_counter()
        for z, raw, loss in zip(points, case.engine.bundle["initializations"], expected, strict=True):
            actual = case.geometry(z)
            case.engine.data.validate(actual["layout"])
            if actual["repair_fallback"] != raw["repair_fallback"]:
                raise ValueError(f"Fallback mismatch in {name}")
            if not all(tuple(actual["layout"][key]) == tuple(pos) for key, pos in raw["layout"].items()):
                raise ValueError(f"Layout mismatch in {name}")
            np.testing.assert_allclose(actual["hpwl"], loss, rtol=1e-12, atol=0)
        seconds = perf_counter() - started
        metrics = case.score_main([min(expected)] * 200)
        print(json.dumps(dict(name=name, dim=case.dim, sha256=case.source_sha256,
                              revision=REVISION, checked=len(points), nets=len(case.engine.data.nets),
                              initial_best=min(expected), gp_main=metrics["gp_reference_loss"],
                              seconds_per_evaluation=seconds / len(points)), allow_nan=False))


if __name__ == "__main__":
    main()
