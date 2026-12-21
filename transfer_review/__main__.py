"""Protocol review only. No API or formal experiment command."""
import argparse
import json
from pathlib import Path

from .checks.common import BASE
from .plan import budgets, read, rehearse, review_status, slots, verify
from .review import TASKS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('check',help='Verify frozen public inputs and evidence')
    commands.add_parser('rehearse',help='Offline control-flow fixture, no solver')
    commands.add_parser('budgets',help='All original assignments, no fold selection')
    commands.add_parser('questions',help='List open items and explanations')
    plan = commands.add_parser('plan',help='Count or enumerate potential positions, no jobs')
    plan.add_argument('--tasks',nargs='+',required=True,choices=TASKS)
    plan.add_argument('--details',action='store_true')
    lint = commands.add_parser('review',help='Check a private review file without printing values')
    lint.add_argument('file',type=Path)
    args = parser.parse_args()
    try:
        if args.command=='plan':
            records=slots(args.tasks)
            result=dict(mode='conditional_only',launch_enabled=False,positions=len(records),
                        tasks=args.tasks,model_calls=None,programs=None)
            if args.details:
                result['slots']=records
        elif args.command=='review':
            result=review_status(args.file)
        elif args.command=='questions':
            result=read(BASE/'questions.json')
        else:
            result={'check':verify,'budgets':budgets,'rehearse':rehearse}[args.command]()
        print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))
    except (ValueError,OSError,KeyError,TypeError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
