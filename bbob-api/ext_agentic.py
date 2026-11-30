"""CPU adapter for AgenticBBO-Bench's frozen Bigblue1 frontier task (seed 2).

Run `python ext_agentic.py --prepare` once, then `python ext_agentic.py --baseline`.
Host assets stay outside the selector input. The official evaluator repairs a
proposal before calculating HPWL. The model receives only its scalar outcome.
"""
import argparse
import csv
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

import numpy as np

REVISION = "a93ba3fc1b53246a81646552f1af54881c349493"
BASE = f"https://raw.githubusercontent.com/lamda-bbo/agentic-bbo/{REVISION}/"
OUTPUT = Path(__file__).resolve().parent / "outputs"
ASSETS = OUTPUT / "agentic_assets"
FILES = {
    "bbo/tasks/bboplace/geometry_repair.py": "f2ddc45bd78fdf3ee0bcf178594d0559c9381480ef7e5d2fddcfb4313a00d458",
    "bbo/tasks/bboplace/repair_backend.py": "71d71e1ec921f7b4274265a630dee1341b42873ad87e7a3539f7ac43ce6e056c",
    "bbo/tasks/bboplace/assets/repair_bundles/bigblue1__s2.json": "b94a17c123b20bbf5ab1bf4106e27642122e15e350a313d698991b58dedbed63",
    "bbo/experiments/scoring.py": "d4b2c09fa1c7412007dfb83aa643abaa66f12533d62dfced61cadefcead21d8b",
    "bbo/experiments/assets/anchor_inventory.csv": "f3008a5365b6b4b729ce6c313d62144d3f57e6280c8c0f4d9ce7ac4acc099ef6",
    "LICENSE": "019aadb1da987f2df82398adcb19503c5891e46e27408ae4dd30642ef212a7d4",
}


def verify(prepare=False):
    for name, expected in FILES.items():
        dst = ASSETS / Path(name).name
        if prepare and not dst.exists():
            ASSETS.mkdir(parents=True, exist_ok=True)
            with urlopen(BASE + name, timeout=40) as response:
                body = response.read()
            if sha256(body).hexdigest() != expected:
                raise ValueError(f"Unexpected digest from upstream: {name}")
            with NamedTemporaryFile(dir=ASSETS, delete=False) as tmp:
                tmp.write(body)
            Path(tmp.name).replace(dst)
        if not dst.exists() or sha256(dst.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Missing or altered {name}. Run ext_agentic.py --prepare with a clean cache.")


@lru_cache(maxsize=1)
def evaluator():
    verify()
    upstream = import_module("outputs.agentic_assets.repair_backend")
    bundle = json.loads((ASSETS / "bigblue1__s2.json").read_text(encoding="utf-8"))
    return upstream.RepairEvaluator(bundle)


def evaluate(z):
    z = np.asarray(z, dtype=float)
    if z.shape != (64,) or not np.all(np.isfinite(z)) or np.any(np.abs(z) > 1):
        raise ValueError("Expected 64 finite coordinates in [-1, 1]")
    return evaluator().evaluate((z + 1) * 112)["hpwl"]


TASKS = {"bigblue1": (64, evaluate)}


def frozen_initial():
    engine = evaluator()
    rows = engine.bundle["initializations"]
    physical = [[row["config"][key] for key in engine.data.config_names] for row in rows]
    return np.asarray(physical) / 112 - 1, np.array([row["hpwl"] for row in rows])


def frontier_reference():
    with (ASSETS / "anchor_inventory.csv").open(encoding="utf-8", newline="") as source:
        rows = [row for row in csv.DictReader(source)
                if (row["task"], row["seed"], row["panel"]) == ("bboplace_bigblue1_n32", "2", "frontier")]
    anchors = {(float(row["b"]), float(row["r"])) for row in rows}
    if len(anchors) != 1:
        raise ValueError("Missing or conflicting frozen frontier anchors")
    b, r = anchors.pop()
    return -b, -r


def run_baseline(method, seed):
    from scipy.optimize import differential_evolution
    from scipy.stats import qmc
    X, initial = frozen_initial()
    observed = []

    def objective(z):
        loss = evaluate(z)
        observed.append(float(loss))
        return loss

    if method == "de":
        # The supplied population is evaluated once, then evolved for four generations.
        differential_evolution(objective, [(-1, 1)] * 64, init=X, maxiter=4,
                               rng=np.random.default_rng(seed), polish=False,
                               tol=0, atol=-1, updating="immediate", workers=1)
        np.testing.assert_allclose(observed[:50], initial, rtol=1e-12)
    else:
        observed.extend(initial.tolist())
        if method == "sobol":
            samples = 2 * qmc.Sobol(64, scramble=True, seed=seed).random_base2(8)[:200] - 1
            for point in samples:
                objective(point)
        elif method == "center-local":
            rng = np.random.default_rng(seed)
            best, best_loss = X[np.argmin(initial)], min(initial)
            for k in range(200):
                if k == 0:
                    proposal = np.zeros(64)
                else:
                    proposal = best.copy()
                    ids = rng.choice(32, size=1 + (k % 4), replace=False)
                    axes = np.r_[ids, ids + 32]
                    proposal[axes] = np.clip(proposal[axes] + rng.normal(0, .08, size=len(axes)), -1, 1)
                loss = objective(proposal)
                if loss < best_loss:
                    best, best_loss = proposal, loss
        else:
            raise ValueError(f"Unknown method {method}")
    if len(observed) != 250:
        raise ValueError(f"Expected 50 initial and 200 new evaluations, obtained {len(observed)}")
    best_initial, gp = frontier_reference()
    if not np.isclose(best_initial, min(initial), rtol=1e-12):
        raise ValueError("Initial best does not match the official frontier panel")
    official = import_module("outputs.agentic_assets.scoring")
    metrics, quality, _ = official.score_losses(observed, 50, 200, gp_loss=gp, family="BBOPlace")
    return {"method": method, "algorithm_seed": seed, "task_seed": 2,
            "losses": observed, "quality": quality, "metrics": metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--methods", nargs="+", choices=["de", "sobol", "center-local"],
                        default=["de", "sobol", "center-local"])
    parser.add_argument("--seeds", type=int, nargs="+", default=[2, 3, 4])
    args = parser.parse_args()
    verify(args.prepare)
    X, y = frozen_initial()
    np.testing.assert_allclose([evaluate(z) for z in X], y, rtol=1e-12)
    print("Reproduced all 50 frozen HPWL observations.", flush=True)
    if args.baseline:
        out = OUTPUT / "agentic_frontier"
        out.mkdir(parents=True, exist_ok=True)
        for method in args.methods:
            for seed in args.seeds:
                result = run_baseline(method, seed)
                path = out / f"{method}-{seed}.json"
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=out, delete=False) as tmp:
                    json.dump(result, tmp, allow_nan=False)
                Path(tmp.name).replace(path)
                print(method, seed, result["metrics"]["composite_score"], flush=True)


if __name__ == "__main__":
    main()
