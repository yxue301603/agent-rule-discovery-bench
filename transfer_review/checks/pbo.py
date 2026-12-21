"""Check the IOH PBO main-panel identities and host-only objective scales."""
import argparse
from collections import Counter, defaultdict
from importlib.metadata import version
import itertools
from pathlib import Path
import sys

from .common import index, publish, require


def audit(library=None):
    if library:
        sys.path.insert(0, str(library.resolve()))
    import ioh
    require(version('ioh')=='0.4.2','Expected IOH 0.4.2')
    if library:
        require(Path(ioh.__file__).resolve().is_relative_to(library.resolve()),'Wrong IOH location')
    panel = set(itertools.product(range(1,24),(16,64,100,625),(*range(1,7),*range(51,56))))
    parts = defaultdict(Counter)
    groups = defaultdict(set)
    probes = {}
    for row in index('pbo'):
        f,n,i = [int(x[1:]) for x in row['case_id'].split('/')]
        require((f,n,i) in panel,'Unexpected or repeated case ID')
        panel.remove((f,n,i))
        part = row['part']
        groups[f].add(part)
        limit = (5 if n==625 else 100)*n*n
        require(int(row['native_or_project_limit'])==limit,'Budget mismatch')
        obj = ioh.get_problem(f,i,n,ioh.ProblemClass.PBO)
        meta = obj.meta_data
        require((meta.problem_id,meta.n_variables,meta.instance)==(f,n,i),'Wrong IOH instance')
        require(meta.optimization_type==ioh.OptimizationType.MAX,'Unexpected direction')
        parts[part]['instances'] += 1
        parts[part]['budget_sum'] += limit
        # F1 only. This is a scale diagnostic on two Fit instances. Neither
        # the internal score nor the target can enter the feedback channel.
        if f==1 and n==16 and i in (1,55):
            require(part=='fit','Probe outside Fit')
            returned = obj([0]*n)
            probes[str(i)] = dict(returned=returned, internal=obj.state.current_internal.y)
    require(not panel and all(len(v)==1 for v in groups.values()), 'Incomplete panel or split leakage')
    require(probes['1']['returned']==probes['1']['internal']==probes['55']['internal']==0
            and probes['55']['returned']>16, 'Changed objective transformation')
    return dict(task='pbo', package=version('ioh'), by_part=parts,
                one_max_length_16_zero_input=probes, fresh_test_queries=0,
                scope='Multi-instance panel only. No algorithm run or choice of targets. Never compare a raw target to a transformed score.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library',type=Path)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    publish(audit(args.library),args.out)
