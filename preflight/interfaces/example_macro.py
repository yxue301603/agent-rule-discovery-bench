"""Only for verifying transport against the original random search. Never part of a task prompt."""
import random


class Strategy:
    def setup(self, spec, seed):
        self.parameters = spec["parameters"]
        self.rng = random.Random(seed)

    def replay(self, history):
        self.best = min(r["objectives"]["hpwl"] for r in history)

    def ask(self):
        return {p["name"]: self.rng.uniform(p["low"], p["high"]) for p in self.parameters}

    def tell(self, config, hpwl, elapsed_seconds):
        self.best = min(self.best, hpwl)
