"""List, check, account for or execute the original offline protocol entry points."""
import argparse
import ast
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parent
TRACKS = json.loads((BASE / 'catalogue.json').read_bytes())
MODELS = ('claude', 'codex', 'dsh')
ARMS = ('plain', 'general', 'directed')
DRAWS = 3
NATIVE = {'alchemy': 1000, 'bbob': 2160, 'macro': 24, 'hpob': 430, 'boptest': 60,
          'database': 240, 'ab-bbob': 48, 'ab-hpo': 50}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def script(name):
    folder = 'agentic_bbo' if 'family' in TRACKS[name] else name
    return BASE / folder / 'run.py'


def literals(path):
    nodes = ast.parse(path.read_bytes(), filename=str(path))
    result = {}
    for node in nodes.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                result[node.targets[0].id] = ast.literal_eval(node.value)
            except (SyntaxError, ValueError, TypeError):
                pass
    return result


def check():
    require(TRACKS.keys() == NATIVE.keys(), 'Missing or unregistered track')
    for path in sorted(BASE.rglob('*.py')):
        compile(path.read_bytes(), str(path), 'exec')
    for name, row in TRACKS.items():
        fields = ('source', 'scope', 'unit', 'initial', 'action', 'feedback', 'memory', 'stop', 'metric')
        require(all(isinstance(row[k], str) and row[k].strip() for k in fields), name)
        require(all(type(v) is int and v > 0 for v in row['factors'].values()), name)
        require(math.prod(row['factors'].values()) == NATIVE[name], 'Workload drift: ' + name)
        require(row['kind'] in ('maximum', 'exact', 'solver-dependent'), name)
        require((row['steps'] is None and row['kind'] == 'solver-dependent') or
                (type(row['steps']) is int and row['steps'] > 0 and row['kind'] != 'solver-dependent'), name)
        runner = script(name)
        config = literals(runner)
        if name == 'alchemy':
            config = literals(runner.with_name('assets.py'))
        revision = {'database': 'REVISION', 'bbob': 'EXPERIMENT_REV', 'boptest': 'VERSION'}.get(name, 'REV')
        require(row['source'].endswith('/' + config[revision]), 'Release drift: ' + name)
        if 'family' in row:
            n, initial, added, _ = config['CONTRACT'][row['family']]
            require((n, added) == (row['factors']['tasks'], row['steps'])
                    and row['initial'].startswith(str(initial) + ' '), 'Panel mismatch: ' + name)
        if name == 'hpob':
            require(row['steps'] == config['TRIALS'], 'HPO-B horizon mismatch')
    return len(TRACKS)


def plan(name, costs=None):
    row = TRACKS[name]
    multiplier = len(MODELS) * len(ARMS) * DRAWS
    n = math.prod(row['factors'].values())
    count = None if row['steps'] is None else n * row['steps']
    result = dict(track=name, **row, native_units=n, native_steps=count,
                  hypothetical_outer_repetitions=multiplier,
                  projected_units=n * multiplier,
                  projected_steps=None if count is None else count * multiplier,
                  api_calls=None, projected_cost=None)
    if 'terminal_operation' in row:
        result.update(native_terminal_operations=n, projected_terminal_operations=n*multiplier)
    if costs is not None:
        # Explicit external estimates per complete native pass of one arm.
        # No FE-to-token conversion and no assumed number of model calls.
        prices = costs[name]
        require(set(prices) == set(MODELS), 'Supply all three CLI rates')
        totals = {}
        for key, value in prices.items():
            require(set(value) == set(ARMS), 'Supply all three arm estimates')
            rates = [Decimal(str(value[arm])) for arm in ARMS]
            require(all(r.is_finite() and r >= 0 for r in rates), 'Invalid cost')
            totals[key] = sum(rates) * DRAWS
        result['projected_cost'] = dict(by_cli={k: str(v) for k, v in totals.items()},
                                       total=str(sum(totals.values())))
    return result


def execute(name, interpreter, argv):
    family = TRACKS[name].get('family')
    if family:
        require(not any(v.startswith('--fam') for v in argv), 'Choose a track instead of overriding its family')
        argv = [*argv, '--family', family]
    flags = ['-I', '-B', '-X', 'utf8'] if name=='database' else []
    return subprocess.call([interpreter, *flags, str(script(name)), *argv])


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = p.add_subparsers(dest='mode', required=True)
    commands.add_parser('list', help='Show pinned tracks')
    commands.add_parser('check', help='Check local code and registry only, no external dependencies')
    cost = commands.add_parser('plan', help='Print work counts only, never run a model')
    cost.add_argument('track', choices=[*TRACKS, 'all'], default='all', nargs='?')
    cost.add_argument('--costs', type=Path, help='Optional JSON estimates per native pass per CLI and arm')
    run = commands.add_parser('execute', help='Pass remaining options to a track runner')
    run.add_argument('--python', default=sys.executable, help='Python in the track-specific environment')
    run.add_argument('track', choices=TRACKS)
    run.add_argument('args', nargs=argparse.REMAINDER)
    args = p.parse_args()
    try:
        if args.mode == 'execute':
            return execute(args.track, args.python, args.args)
        count = check()
        if args.mode == 'check':
            print(f'{count} offline protocol entries consistent. Upstream data and results need separate checks.')
        elif args.mode == 'list':
            for name, row in TRACKS.items():
                print(f'{name:10} {NATIVE[name]:5} {row["unit"]:22} {row["scope"]}')
        elif args.mode == 'plan':
            costs = json.loads(args.costs.read_bytes(), parse_float=Decimal) if args.costs else None
            tracks = TRACKS if args.track == 'all' else [args.track]
            print(json.dumps([plan(t, costs) for t in tracks], indent=2, allow_nan=False))
    except (ValueError, KeyError, TypeError, OSError, InvalidOperation) as exc:
        p.error(str(exc))
    return 0


if __name__ == '__main__':
    sys.exit(main())
