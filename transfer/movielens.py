"""Local integration check on the five original MovieLens 100K folds.

Only reviewed, built-in programs are run. This is a wiring check, not a model run.
"""
import argparse
from inspect import getsource
from functools import lru_cache
from math import fsum, sqrt
from pathlib import Path
from statistics import fmean
from zipfile import ZipFile

from .build import BASE, digest, must, reader
from .protocol import verify
from .workflow import Key, Pair, test_folds


class MovieLens:
    def __init__(self, archive):
        required = next(row["sha256"] for row in reader(BASE/"index/sources.csv")
                        if row["input"].endswith("ml-100k-selection.zip"))
        must(digest(archive) == required, "MovieLens archive mismatch")
        self.rows = {}
        with ZipFile(archive) as z:
            for k in range(1, 6):
                file = f"u{k}.test"
                for i, line in enumerate(z.read("ml-100k/"+file).splitlines(), 1):
                    u, movie, score, _ = map(int, line.split())
                    self.rows[f"{file}/{i:05d}"] = (u, movie, score)
        must(len(self.rows) == 100000, "MovieLens size")
        self.index = list(reader(BASE/"index/movielens.csv"))

    @lru_cache(maxsize=5)
    def split(self, outer):
        parts = {"fit": [], "dev": [], "test": []}
        for row in self.index:
            parts[row[f"outer{outer}"]].append(self.rows[row["case_id"]])
        must([len(p) for p in parts.values()] == [60000, 20000, 20000], "Wrong split")
        return {k: tuple(v) for k, v in parts.items()}

    def score(self, key, source, stage):
        must(key.benchmark == "movielens" and stage in ("dev", "test"), "Task mismatch")
        parts = self.split(key.outer)
        history = parts["fit"] if stage == "dev" else parts["fit"] + parts["dev"]
        queries = tuple((u, m) for u, m, _ in parts[stage])
        # Source is checked by identity. Do not evaluate untrusted text.
        must(source == MEAN_SOURCE, "Only the built-in fixture is executable")
        predicted = predict(history, queries)
        squared = [(pred - truth)**2 for pred, (_, _, truth) in
                   zip(predicted, parts[stage], strict=True)]
        return {"RMSE": sqrt(fsum(squared)/len(squared))}, {
            "history": len(history), "predictions": len(predicted),
            "first_prediction": predicted[0]}

    def dev(self, key, source):
        scores, usage = self.score(key, source, "dev")
        # Never expose individual absolute errors on a hidden rating.
        return scores, [], usage

    def test(self, key, source, calibration):
        must(calibration is None, "Unexpected threshold")
        return self.score(key, source, "test")


def predict(history, queries):
    mean = sum(row[2] for row in history)/len(history)
    return [mean for _ in queries]


MEAN_SOURCE = getsource(predict)


def check(archive, output):
    verify()
    evaluator = MovieLens(archive)
    pairs = []
    for outer in range(1, 6):
        key = Key("movielens", outer, "codex", 1)
        pair = Pair(output, key, "离线接口复核，不调用模型。按外折预测留出评分，计算 RMSE。")
        pair.begin("固定历史均值程序，重复提交得到的成绩应一致。")
        fit = evaluator.split(outer)["fit"]
        pair.fit("检查训练侧", f"Fit count={len(fit)}, mean={fmean(x[2] for x in fit)}")
        previous = None
        for _ in range(2):  # duplicate submission checks determinism, not a training limit
            feedback = pair.submit(MEAN_SOURCE, "相同输入与程序应给出相同 RMSE", evaluator.dev)
            must(previous is None or previous == feedback, "Different Dev replay")
            previous = feedback
            pair.reflect("已保存本次 RMSE", "保留原程序用于接口复核")
        pair.seal_note("没有可靠的新发现。", "未修改算法", reviewed=True)
        for arm in ("A", "C"):
            pair.prompt(arm)
            pair.lock(arm, MEAN_SOURCE, model="offline-fixture")
        pairs.append(pair)
    results = test_folds(pairs, evaluator.test)
    for p, result in zip(pairs, results, strict=True):
        must(result["paired"] and result["scores"]["A"] == result["scores"]["C"], "Replay failed")
        for arm in ("A", "C"):
            p.trace("固定均值", arm, "predict", "all queries", "constant prediction")
    print("MovieLens: 5 folds, 2 Dev replays each, A/C identical. Fixture only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    check(args.archive, args.output)
