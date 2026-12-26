"""Non-executing tools for the host. There is deliberately no dispatch command."""

import argparse
import json
from pathlib import Path

from .design import INDEX


def main():
    parser = argparse.ArgumentParser(description="BBOB protocol materials and receipt reduction")
    sub = parser.add_subparsers(dest="mode", required=True)
    plan = sub.add_parser("plan", help="Write host-only schedules and public text")
    plan.add_argument("--index", type=Path, default=INDEX)
    plan.add_argument("--out", type=Path, required=True, help="New directory")
    report = sub.add_parser("report", help="Read already committed native receipts")
    report.add_argument("--input", type=Path, required=True, help="Host JSONL")
    report.add_argument("--out", type=Path, required=True, help="New directory")
    args = parser.parse_args()
    if args.mode == "plan":
        from .plan import make

        data = make(args.out, args.index)
    else:
        from .report import make

        data = make(args.input, args.out)
    print(json.dumps(data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
