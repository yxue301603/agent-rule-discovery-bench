"""Rehearse the protocol using archived AgenticBBO controls. No LLM, no new scores."""
import argparse
from collections import defaultdict
from math import isclose
from pathlib import Path
from statistics import fmean

from .build import BASE, digest, must, reader
from .native import Native
from .protocol import verify
from .workflow import Key, Pair, test_folds


class Archive:
    def __init__(self):
        file = BASE.parent/"protocols/evidence/agentic_bbo.csv"
        expected = next(row["sha256"] for row in reader(BASE/"index/sources.csv")
                        if row["input"].endswith("/agentic_bbo.csv"))
        must(digest(file) == expected, "Changed macro evidence")
        self.raw = {}
        for row in reader(file):
            if row["family"] == "BBOPlace":
                key = row["method"], row["task"]+"/"+row["seed"]
                must(key not in self.raw and row["initial"] == "50", "Invalid archive")
                self.raw[key] = row

    def __call__(self, key, stage, inventory, source, calibration):
        must(key.benchmark == "macro" and calibration is None, "Wrong adapter")
        groups = defaultdict(dict)
        records = []
        for case in inventory:
            row = self.raw[source, case.name]
            score = float(row["composite_score"])
            expected = .7*float(row["anytime_score"])+.3*float(row["final_score"])
            must(isclose(score, expected, abs_tol=1e-12), "Native score mismatch")
            groups[row["task"]][row["seed"]] = score
            records.append(dict(case=case.name, used=int(row["observed_new"]),
                                scores={"composite": score, "HPWL": float(row["final_loss"])}))
        must(all(group.keys() == {"2", "3"} for group in groups.values()), "Missing seed")
        return {"composite": fmean(fmean(g.values()) for g in groups.values())}, records


def replay(output):
    verify()
    key = Key("macro", 1, "codex", 1)
    pair = Pair(output, key, "Archive replay only. Fixed methods. No model.")
    adapter = Native(Archive(), ["composite", "HPWL"])
    pair.begin("Check whether the two archived controls differ.")
    fit, rows, used = adapter.run(key, "fit", "random", None)
    must(len(rows) == 10 and used == 2000, "Fit size")
    pair.fit("Verify observations against archived controls", str(fit))
    for method in ("random", "sobol"):
        result = pair.submit(method, "Expect all six development starts", adapter.dev)
        must(len(result["units"]) == 6, "Incomplete Dev")
        pair.reflect("Received six scores", "Keep fixed rehearsal order")
    pair.seal_note("No claim about discovered rules.", "Replay only", reviewed=True)
    # The labels identify existing archived numerical methods, not agent programs.
    for arm, method in (("A", "random"), ("C", "sobol")):
        pair.prompt(arm)
        pair.lock(arm, method, model="archive-fixture")
    result = test_folds([pair], adapter.test)[0]
    must(result["paired"], "Missing replay scores")
    tests = [r["evidence"] for r in pair.events if r["event"] == "test"]
    must(all(len(t["records"]) == 8 and t["operations"] == 1600 for t in tests),
         "Incomplete Test")
    for arm in ("A", "C"):
        pair.trace("archive only", arm, "fixed numerical control", "no trace in CSV", "unknown")
    print("Macro archive replay: 10 Fit, 6 Dev twice, 8 Test per arm. No model results.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    replay(parser.parse_args().output)
