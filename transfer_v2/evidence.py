"""Host-side records of predictions and action replays. Never queries a benchmark.

The scorer supplies the original next observation. Reviewers, not these
functions, decide whether a relation is novel or general. Equal inputs alone do
not establish that a program actually used a particular prediction.
"""

from copy import deepcopy
from statistics import fmean

from transfer_review.checks.common import require
from transfer_review.review import encode, payload, sha, text

from .feedback import number


def same_value(x, y):
    """Compare JSON values, preserving types except exact int/float equivalence."""
    encode([x, y])  # Reject NaN, infinity and non-serializable values.

    def equal(a, b):
        if type(a) in (int, float):
            return type(b) in (int, float) and a == b
        if isinstance(a, (list, tuple)):
            return (
                isinstance(b, (list, tuple))
                and len(a) == len(b)
                and all(equal(u, v) for u, v in zip(a, b))
            )
        if isinstance(a, dict):
            return (
                isinstance(b, dict)
                and a.keys() == b.keys()
                and all(equal(v, b[k]) for k, v in a.items())
            )
        return type(a) is type(b) and a == b

    return equal(x, y)


def decision(*, called, actual, replay=None):
    """Compare only offline choices for identical prefixes, candidates and RNG."""
    require(type(called) is bool, "Call evidence required")
    if not called:
        require(replay is None, "Cannot ablate an uncalled relation")
        return "not_called"
    if replay is None:
        return "called_only"
    require(
        set(actual) == set(replay) == {"history", "candidates", "rng", "action"},
        "Incomplete replay context",
    )
    for key in ("history", "candidates", "rng"):
        require(text(actual[key]) and actual[key] == replay[key], "Different replay context")
    return "unchanged" if same_value(actual["action"], replay["action"]) else "changed"


class Evidence:
    """One registered claim. Unit, origin, comparison and error are explicit."""

    @classmethod
    def inherited(cls, training, view, claim_id, *, origin, target, error, baseline=None):
        """Link a tested claim to the actual selected bytes available to this view."""
        audit = training.audit()
        require(view in ("R", "H") and view in audit["views"], "No inherited law in this view")
        claims = audit.get("disclosure", {}).get("claims", ())
        claim = next((c for c in claims if c["claim_id"] == claim_id), None)
        require(claim is not None, "Not a claim of the selected version")
        files = audit["views"][view]["files"]
        names = [claim["note"], *claim["attachments"]]
        require(set(names) <= set(files), "Claim not available to this view")
        evidence = cls(
            claim_id=claim_id,
            version=audit["selected"],
            origin=origin,
            target=target,
            condition=claim["condition"],
            falsifier=claim["falsifier"],
            error=error,
            baseline=baseline,
        )
        phases = {event["event_hash"]: event["phase"] for event in audit["events"]}
        basis = {m["key"]: m["evidence"] for m in audit["material_reviews"]}
        evidence.header["handoff"] = {
            "snapshot": audit["snapshot"],
            "view": view,
            "prediction": claim["prediction"],
            "files": {name: files[name]["sha256"] for name in names},
            "basis": {name: {h: phases[h] for h in basis[name]} for name in names},
            "origin_is_reviewer_judgment": True,
        }
        evidence.head = sha(encode(evidence.header))
        return evidence

    def __init__(
        self, *, claim_id, version, origin, target, condition, falsifier, error, baseline=None
    ):
        require(
            all(text(x) for x in (claim_id, version, origin, target, condition, falsifier)),
            "Incomplete claim description",
        )
        require(error in ("absolute", "misclassification"), "Use a registered prediction error")
        require(baseline is None or text(baseline), "Baseline description")
        self.header = {
            "claim": claim_id,
            "version": version,
            "origin": origin,
            "target": target,
            "condition": condition,
            "falsifier": falsifier,
            "error": error,
            "baseline": baseline,
        }
        self.observations = []
        self.seen = set()
        self.pending = None
        self.head = sha(encode(self.header))

    def before(self, *, case, step, visible, applicable, prediction=None, comparison=None):
        require(
            self.pending is None and text(case) and type(step) is int and step >= 0,
            "Pending or invalid step",
        )
        require((case, step) not in self.seen, "Duplicate claim at one decision")
        require(type(applicable) is bool and (applicable or prediction is None), "Outside scope")
        require(
            (comparison is not None)
            == (self.header["baseline"] is not None and prediction is not None),
            "Missing or unregistered comparator",
        )
        if self.header["error"] == "absolute":
            for v in (prediction, comparison):
                if v is not None:
                    number(v)
        event = {
            "case": case,
            "step": step,
            "visible": payload(visible),
            "applicable": applicable,
            "prediction": deepcopy(prediction),
            "comparison": deepcopy(comparison),
        }
        token = sha(encode([self.head, event]))
        self.pending = (token, event)
        return token

    def after(
        self,
        token,
        *,
        observation,
        action_status,
        code_location,
        counterexample,
        actual=None,
        replay=None,
    ):
        require(self.pending and self.pending[0] == token, "Stale or absent prediction")
        require(
            action_status in ("not_called", "called_only", "changed", "unchanged")
            and text(code_location),
            "Decision trace required",
        )
        require(type(counterexample) is bool or counterexample is None, "Flag or unknown")
        event = self.pending[1]
        if counterexample is True:
            require(
                event["applicable"] and event["prediction"] is not None and observation is not None,
                "A counterexample needs a relevant prediction and outcome",
            )
        if action_status != "not_called":
            require(
                event["applicable"]
                and type(actual) is dict
                and actual.get("history") == event["visible"]
                and "action" in actual,
                "Call evidence must be tied to an applicable decision",
            )
        if action_status in ("changed", "unchanged"):
            require(
                type(actual) is dict
                and type(replay) is dict
                and actual.get("history") == event["visible"],
                "Match the registered prefix and provide both actions",
            )
            require(
                decision(called=True, actual=actual, replay=replay) == action_status,
                "Replay disagrees",
            )
        else:
            require(replay is None, "Unverified alternative action")

        def err(pred):
            if pred is None or observation is None:
                return None
            if self.header["error"] == "absolute":
                return number(abs(number(pred) - number(observation)))
            return int(not same_value(pred, observation))

        row = {
            **event,
            "registration": token,
            "actual": deepcopy(actual),
            "replay": deepcopy(replay),
            "observation": deepcopy(observation),
            "use": action_status,
            "code": code_location,
            "counterexample": counterexample,
            "error": err(event["prediction"]),
            "baseline_error": err(event["comparison"]),
        }
        self.head = sha(encode([token, row]))
        self.observations.append(row)
        self.seen.add((event["case"], event["step"]))
        self.pending = None

    def report(self):
        require(self.pending is None, "Unresolved prediction")
        records = self.observations
        out = {
            "header": deepcopy(self.header),
            "records": deepcopy(records),
            "digest": self.head,
            "applicable": sum(r["applicable"] for r in records),
            "predictions": sum(r["prediction"] is not None for r in records),
            "counterexamples": sum(r["counterexample"] is True for r in records),
            "changed": sum(r["use"] == "changed" for r in records),
            "changed_with_checked_prediction": sum(
                r["use"] == "changed" and r["error"] is not None for r in records
            ),
        }
        for field in ("error", "baseline_error"):
            matched = [r[field] for r in records if r[field] is not None]
            out[field] = {"n": len(matched), "mean": fmean(matched) if matched else None}
        return out
