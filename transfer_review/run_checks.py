"""Run selected host-side reference checks only. No model or formal Test runner."""
import argparse
from pathlib import Path
import subprocess
import sys

from .checks.common import REPO, require
from .plan import verify
from .review import TASKS


def commands(tasks, cache, output):
    """Separate processes prevent accidental reuse of imported benchmark state."""
    require(tasks and set(tasks)<=set(TASKS) and len(set(tasks))==len(tasks),'Missing or duplicate task')
    result=[]
    for task in tasks:
        root=cache/task
        if task=='macro':
            args=['--upstream',root/'upstream']
        elif task=='alchemy':
            args=['--cache',root/'cache','--events',root/'agent_events.tar.gz']
        elif task=='boptest':
            args=['--source',root]
        elif task in ('hpob','nab','m4'):
            args=['--data',root]
        elif task in ('pbo','bbob'):
            args=[]
        elif task in ('aslib','movielens'):
            continue
        else:
            raise ValueError('Missing check')
        result.append((task,args))
    cv=[]
    if 'aslib' in tasks:
        cv+=['--data',cache/'aslib']
    if 'movielens' in tasks:
        cv+=['--movies',cache/'movielens'/'ml-100k-selection.zip']
    if cv:
        result.append(('folds',cv))
    commands=[]
    for task,args in result:
        dest=output/(task+'.json')
        require(not dest.exists(),'Already exists: '+str(dest))
        commands.append([sys.executable,'-X','utf8','-B','-m','transfer_review.checks.'+task,
                         *map(str,args),'--out',str(dest)])
    return commands


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache',required=True,type=Path)
    parser.add_argument('--tasks',nargs='+',required=True,choices=TASKS)
    parser.add_argument('--out',required=True,type=Path,help='New output files, existing files never replaced')
    args=parser.parse_args()
    try:
        verify()
        directory=args.out.resolve()
        require(not directory.is_relative_to(REPO/'transfer_review'),'Keep reports outside the locked release')
        for cmd in commands(args.tasks,args.cache.resolve(),directory):
            print('Host check:',cmd[5],flush=True)
            subprocess.run(cmd,check=True,cwd=REPO)
    except (OSError,ValueError,subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
