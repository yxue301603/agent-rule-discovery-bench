"""Recover M4 point-score aggregation from the published competition workbook.
Only archived method-level scores and public frequency counts are needed.
"""

import argparse
from collections import Counter
from hashlib import sha1
from math import fsum, isfinite
from pathlib import Path
from string import ascii_uppercase
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from transfer_review.checks.common import digest, publish, require, rows
from transfer_review.checks.m4 import PERIODS


def owa(smape, mase, ref_smape, ref_mase):
    if None in (smape, mase, ref_smape, ref_mase):
        return None
    require(all(isfinite(x) and x >= 0 for x in (smape, mase, ref_smape, ref_mase)), "Undefined M4 metric")
    require(ref_smape > 0 and ref_mase > 0, "Invalid Naive2 reference")
    return (smape / ref_smape + mase / ref_mase) / 2


def contribution(vals, counts):
    """Equal weight per series. vals are the within-frequency means."""
    require(len(vals) == len(counts) and sum(counts) > 0, "M4 weights")
    if None in vals:
        return None
    return fsum(n * x for n, x in zip(counts, vals, strict=True)) / sum(counts)


def read(path):
    with ZipFile(path) as z:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        require(wb.findall(".//{*}sheet")[1].get("name") == "Point Forecasts-Frequency", "Sheet")
        strings = ["".join(v.itertext()) for v in ET.fromstring(z.read("xl/sharedStrings.xml"))]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
        cells = {}
        for c in sheet.findall(".//{*}c"):
            if c.find("{*}v") is None:
                continue
            value = c.findtext("{*}v")
            cells[c.get("r")] = strings[int(value)] if c.get("t") == "s" else float(value)
        require(sheet.find('.//{*}c[@r="V3"]/{*}f').text == "((H3/H$5)+(O3/O$5))/2", "Formula")
        return cells


def audit(refs):
    book = refs / "m4-Evaluation and Ranks.xlsx"
    meta = refs / "m4-M4-info.csv"
    for p, blob in (
        (book, "6872d701afb0af8878d5559fd63243216b6317cd"),
        (meta, "d0986ff35cf03e736efdd6bf1ed46b74d9e52280"),
    ):
        require(
            sha1(f"blob {p.stat().st_size}\0".encode() + p.read_bytes()).hexdigest() == blob, "M4 input"
        )
    counts = Counter(row["SP"] for row in rows(meta))
    require(sum(counts.values()) == 100000 and set(counts) == set(PERIODS), "Series")
    weights = [counts[k] for k in PERIODS]
    cells = read(book)
    require(cells["A5"] == "Naive2", "Denominator")
    for c in range(3):
        require(
            [cells[k + "2"] for k in ascii_uppercase[1 + 7 * c : 8 + 7 * c]] == [*PERIODS, "Total"],
            "Column order",
        )

    def row(i):
        return [cells[k + str(i)] for k in ascii_uppercase[1:22]]

    ref = row(5)
    errors = []
    for i in range(3, 62):
        vals = row(i)
        s, m = vals[:7], vals[7:14]
        gaps = [abs(owa(s[j], m[j], ref[j], ref[j + 7]) - vals[j + 14]) for j in range(7)]
        errors.append(
            dict(
                smape=abs(contribution(s[:6], weights) - s[6]),
                mase=abs(contribution(m[:6], weights) - m[6]),
                owa=max(gaps),
                wrong_if_average_owa=abs(contribution(vals[14:20], weights) - vals[20]),
            )
        )
    return dict(
        methods_checked=len(errors),
        workbook_sha256=digest(book),
        series=counts,
        aggregate_reference={"smape": ref[6], "mase": ref[13]},
        max_abs_difference={k: max(row[k] for row in errors) for k in errors[0]},
        scope="Published workbook point forecast sheet only. No original future labels read, no validation OWA policy.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--refs", type=Path, required=True)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    publish(audit(a.refs), a.out)
