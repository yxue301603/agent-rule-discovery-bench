"""Local, masked-profile recommendation episodes on GroupLens MovieLens 100K."""
from functools import lru_cache
import hashlib
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from seven_environments import BadAction


ARCHIVE = Path(__file__).resolve().parents[1] / "tmp/ml-100k-selection.zip"
CASES = ["profileA", "profileB"] + [f"transfer{i:02}" for i in range(20)]


@lru_cache
def panels(formal=False):
    expected = "50d2a982c66986937beb9ffb3aa76efe955bf3d5c6b761f4e3a7cd717c6a3229"
    if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != expected:
        raise ValueError("MovieLens 100K archive checksum mismatch")
    with ZipFile(ARCHIVE) as z:
        ratings = np.loadtxt(z.open("ml-100k/u.data"), dtype=int)
        genres = {}
        for line in z.read("ml-100k/u.item").splitlines():
            fields = line.split(b"|")
            genres[int(fields[0])] = list(map(int, fields[-19:]))
    rng = np.random.default_rng(71129)
    counts = np.bincount(ratings[:, 0])
    users = rng.choice(np.flatnonzero(counts >= 90), len(CASES), replace=False)
    cases=CASES
    excluded=users
    if formal:
        rng=np.random.default_rng(42109)
        cases=["formalA","formalB","formalC"]
        users=rng.choice(np.setdiff1d(np.flatnonzero(counts>=90),excluded),len(cases),replace=False)
        excluded=np.concatenate([excluded,users])
        if formal=="replication":
            rng=np.random.default_rng(53109)
            cases=["confirmA","confirmB","confirmC"]
            users=rng.choice(np.setdiff1d(np.flatnonzero(counts>=90),excluded),3,replace=False)
            excluded=np.concatenate([excluded,users])
    train = ratings[~np.isin(ratings[:, 0], excluded)]
    counts = np.bincount(train[:, 1], minlength=1683)
    sums = np.bincount(train[:, 1], weights=train[:, 2], minlength=1683)
    result = {}
    for case, user in zip(cases, users):
        personal = ratings[ratings[:, 0] == user]
        available = personal[counts[personal[:, 1]] > 0]
        panel = rng.choice(len(available), 70, replace=False)
        movies, stars = available[panel, 1], available[panel, 2]
        items = [{"genres":genres[i], "mean":float(sums[i]/counts[i]), "count":int(counts[i])} for i in movies]
        result[case] = (items, stars)
    return result


class MovieLens:
    def __init__(self, case):
        self.items, self.stars = panels("replication" if case.startswith("confirm") else case.startswith("formal"))[case]
        self.history = [dict(x=i, y=int(self.stars[i])) for i in range(4)]
        self.left = 9
        self.ndcg = None

    def state(self):
        return dict(data={"items":self.items}, history=self.history, left=self.left)

    def ranking_score(self, order):
        discounts = np.log2(np.arange(2, 12))
        def dcg(stars):
            return float(((np.exp2(stars) - 1) / discounts).sum())
        ideal = sorted(self.stars[40:], reverse=True)[:10]
        return dcg(self.stars[order]) / dcg(ideal)

    def step(self, action):
        if self.left == 1:
            if (not isinstance(action, list) or len(action) != 10 or
                    any(type(i) != int or not 40 <= i < 70 for i in action) or len(set(action)) != 10):
                raise BadAction("expected ten distinct recommendation indices in 40..69")
            self.ndcg = self.ranking_score(action)
            value = self.ndcg
        else:
            if type(action) != int or not 0 <= action < 40 or any(r["x"] == action for r in self.history):
                raise BadAction("query must be a new item from the elicitation panel")
            value = int(self.stars[action])
        self.history.append(dict(x=action, y=value))
        self.left -= 1

    def score(self):
        return self.ndcg

    def details(self):
        ranking = sorted(range(40,70), key=lambda i:-self.items[i]["mean"])[:10]
        return {"item_mean_ndcg":self.ranking_score(ranking)}

    def close(self):
        pass
