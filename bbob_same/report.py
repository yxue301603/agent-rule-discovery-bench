"""Primary difference H minus P. R is reported separately as an arm, never as a substitute."""

from bbob_crossgroup.design import require
from bbob_crossgroup.metrics import reduce_case
from bbob_crossgroup.records import text
from bbob_crossgroup.report import make as build
from bbob_runner.store import sha
from bbob_runner.tasks import question

from . import design


def check(row):
    slot = design.BY_SLOT[row["slot"]]
    require(
        row["protocol"] == design.PROTOCOL
        and row["arm"] in design.ARMS
        and row["case"] in slot.unit.cases("test")
        and row["part"] == "test"
        and text(row["model"])
        and text(row["run"]),
        "Wrong same-function receipt",
    )
    if row["status"] == "missing":
        fe = row.get("used_fe")
        require(
            text(row.get("reason"))
            and "metrics" not in row
            and (fe is None or type(fe) is int and 0 <= fe <= slot.unit.cap),
            "Invalid missing receipt",
        )
        return None
    require(
        row["status"] == "scored"
        and type(row["seed"]) is int
        and all(text(row[k]) for k in ("environment", "program", "method", "opening"))
        and row["prompt"] == sha(question("same", "test", slot.unit.dimension).encode()),
        "Invalid scored receipt",
    )
    return reduce_case(slot.unit, "test", row)


def make(path, destination):
    return build(path, destination, design=design, checker=check, comparisons=(("H", "P"),))
