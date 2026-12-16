"""Trusted offline host for one paired experiment. No model execution or network."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path

from .build import BASE, must
from .protocol import MODELS, OUTERS, scope


def fingerprint(text):
    return sha256(text.encode("utf8")).hexdigest()


def text(value):
    must(isinstance(value, str) and value.strip(), "Missing text")
    return value


def metrics(values):
    must(isinstance(values, dict) and values, "Missing native scores")
    for name, value in values.items():
        text(name)
        if name == "ERT" and value == "inf":
            continue  # Unreached COCO target. Keep explicit JSON-safe infinity.
        must(type(value) in (int, float) and math.isfinite(value), "Invalid score")
    return values.copy()


@dataclass(frozen=True)
class Key:
    benchmark: str
    outer: int
    cli: str
    repeat: int

    def __post_init__(self):
        scope(self.benchmark, self.outer)
        must(self.cli in MODELS and self.repeat in (1, 2, 3), "Unknown CLI or repeat")

    @property
    def path(self):
        return f"{self.benchmark}/outer{self.outer}/{self.cli}/r{self.repeat}"


class Pair:
    """One trusted host owns these files. Only export returned prompts to a fresh CLI.

    Host-side artifacts can contain sensitive data. Never give a solver the run
    directory. Semantic review of the summary is an explicit human/host boundary.
    """
    def __init__(self, root, key, task):
        self.key, self.task = key, text(task)
        self.folder = Path(root) / key.path
        self.folder.mkdir(parents=True, exist_ok=False)
        self.state = "initial"
        self.dev_count = 0
        self.events = []
        self.frozen = {}
        self.settings = {}
        self.prompts = {}
        self.record("created", task_sha256=fingerprint(task), pair=key.path)

    def record(self, event, **data):
        row = {"event": event, "at": datetime.now(timezone.utc).isoformat(), **data}
        line = json.dumps(row, ensure_ascii=False, allow_nan=False)
        with (self.folder/"audit.jsonl").open("a", encoding="utf8") as out:
            out.write(line + "\n")
        self.events.append(json.loads(line))

    def begin(self, initial):
        must(self.state == "initial", "Initial hypothesis required exactly once")
        self.record("before_fit", hypothesis=text(initial))
        self.state = "training"

    def fit(self, hypothesis, observations):
        must(self.state == "training", "Fit unavailable")
        self.record("fit", hypothesis=text(hypothesis), observations=text(observations))

    def submit(self, source, prediction, evaluate):
        """evaluate is trusted. It receives the locked key and source, never a split chosen by a model.

        It must run the same Dev assignment each time, check native budgets and
        return (aggregate, sequence of anonymous per-unit metrics, usage).
        Only the numeric feedback is returned to the training session.
        """
        must(self.state == "training" and any(e["event"] == "fit" for e in self.events),
             "Expected Fit evidence or pending Dev review")
        self.dev_count += 1
        self.record("before_dev", version=self.dev_count, program=text(source),
                    digest=fingerprint(source), prediction=text(prediction))
        self.state = "review"
        try:
            aggregate, rows, usage = evaluate(self.key, source)
            feedback = {"aggregate": metrics(aggregate), "units": [metrics(r) for r in rows]}
            self.record("dev", version=self.dev_count, feedback=feedback, usage=usage)
        except Exception as exc:
            self.record("dev_failed", version=self.dev_count, reason=type(exc).__name__)
            raise
        return feedback

    def reflect(self, evidence, decision):
        must(self.state == "review", "Missing Dev attempt")
        self.record("after_dev", version=self.dev_count, evidence=text(evidence),
                    decision=text(decision))
        self.state = "training"

    def seal_note(self, note, changes, *, reviewed):
        must(self.state == "training" and any(e["event"] == "fit" for e in self.events),
             "Missing training evidence or unreviewed feedback")
        must(reviewed is True and "```" not in text(note), "Unreviewed note or code block")
        self.record("summary", changes=text(changes), note=note, digest=fingerprint(note))
        self.state = "writing"

    def prompt(self, arm):
        must(arm in ("A", "C") and arm not in self.prompts, "Invalid or repeated session")
        must(arm == "A" or self.state == "writing", "Summary not locked")
        template = (BASE/"prompts.md").read_text("utf8").split("## 正式程序\n", 1)[1]
        common, extra = template.split("## 仅 C 追加\n")
        body = common.strip() + "\n\n" + self.task
        if arm == "C":
            summary = next(e for e in self.events if e["event"] == "summary")
            must(fingerprint(summary["note"]) == summary["digest"], "Note changed")
            body += "\n\n" + extra.strip() + "\n" + summary["note"]
        self.prompts[arm] = fingerprint(body)
        self.record("fresh_prompt", arm=arm, digest=self.prompts[arm])
        return body

    def lock(self, arm, source, *, model, calibration=None):
        must(arm in self.prompts and arm not in self.frozen, "No fresh session or already locked")
        if self.frozen:
            previous = next(e for e in self.events if e["event"] == "locked")
            must(previous["model"] == model, "Different models")
        if self.key.benchmark == "nab":
            must(calibration is not None, "Dev calibration required")
            thresholds = metrics(calibration(self.key, source))
            must(len(thresholds) == 3, "NAB requires all three profiles")
            self.settings[arm] = thresholds
        else:
            must(calibration is None, "Extra calibration is not allowed")
        self.record("locked", arm=arm, model=text(model), program=text(source),
                    digest=fingerprint(source), thresholds=self.settings.get(arm))
        self.frozen[arm] = source
        if len(self.frozen) == 2:
            self.state = "locked"

    def validate(self):
        must(self.state == "locked", "Both arms must be locked before Test")
        stored = (self.folder/"audit.jsonl").read_text("utf8").splitlines()
        must([json.loads(line) for line in stored] == self.events, "Archive changed")
        rows = [e for e in self.events if e["event"] == "locked"]
        must({e["arm"] for e in rows} == {"A", "C"}, "Missing lock")
        must(len({e["model"] for e in rows}) == 1, "Different models")
        for e in rows:
            arm = e["arm"]
            must(e["digest"] == fingerprint(self.frozen[arm]) and
                 e["thresholds"] == self.settings.get(arm), "Program or calibration changed")

    def trace(self, rule, arm, implementation, behavior, action):
        must(self.state == "closed" and arm in self.frozen, "Trace review only after Test")
        self.record("trace_review", rule=text(rule), arm=arm, implementation=text(implementation),
                    behavior=text(behavior), action=text(action))


def test_folds(pairs, evaluate):
    """One benchmark, CLI and repeat. Validate every outer fold before any Test access.

    The trusted evaluator returns native scores and host-only evidence for
    each arm. Failure records never turn into numeric successes.
    """
    pairs = list(pairs)
    must(pairs, "Empty evaluation")
    k = pairs[0].key
    expected = {Key(k.benchmark, i, k.cli, k.repeat) for i in range(1, OUTERS[k.benchmark]+1)}
    must(len(pairs) == len(expected) and {p.key for p in pairs} == expected, "Missing or mixed folds")
    for pair in pairs:
        pair.validate()
    for pair in pairs:
        pair.state = "testing"
    results = []
    for pair in pairs:
        scores = {}
        for arm in ("A", "C"):
            try:
                native, evidence = evaluate(pair.key, pair.frozen[arm], pair.settings.get(arm))
                checked = metrics(native)
                pair.record("test", arm=arm, scores=checked, evidence=evidence)
                scores[arm] = checked
            except Exception as exc:
                pair.record("test_failed", arm=arm, reason=type(exc).__name__)
        paired = len(scores) == 2 and scores["A"].keys() == scores["C"].keys()
        results.append({"pair": pair.key.path, "scores": scores, "paired": paired})
    for pair in pairs:
        pair.state = "closed"
    return results
