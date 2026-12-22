"""Host-only v2 tools. No model endpoint, authorized configuration or Test launcher."""

import argparse
from pathlib import Path

from transfer_review.checks.common import publish
from transfer_review.plan import read

from .plan import prepare
from .rehearse import rehearse
from .scores import pair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="verb", required=True)
    for name in ("check", "prepare", "rehearse"):
        cmd = commands.add_parser(name)
        cmd.add_argument(
            "--cache",
            type=Path,
            required=name == "prepare",
            help="Local cache containing locked public macro fields",
        )
        if name == "prepare":
            cmd.add_argument("--out", type=Path, required=True, help="New host-side directory")
    results = commands.add_parser("pair", help="Summarize already aggregated native metrics")
    results.add_argument("--input", type=Path, required=True)
    results.add_argument("--out", type=Path)
    verify = commands.add_parser(
        "verify-local", help="Read completed reference receipts without running solvers"
    )
    verify.add_argument("--cache", type=Path, required=True)
    verify.add_argument("--results", type=Path, required=True)
    verify.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.verb == "rehearse":
        publish(rehearse(args.cache), None)
    elif args.verb == "pair":
        publish(pair(read(args.input)), args.out)
    elif args.verb == "verify-local":
        from .verify import verify_all

        publish(verify_all(args.cache.resolve(), args.results.resolve()), args.out)
    else:
        data = prepare(args.cache, getattr(args, "out", None))
        if args.verb == "prepare":
            print("Host-only package written to", args.out)
        publish({k: v for k, v in data.items() if k != "workloads"}, None)


if __name__ == "__main__":
    main()
