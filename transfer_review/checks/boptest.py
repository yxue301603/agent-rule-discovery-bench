"""Validate original schedules, frozen local KPI logs and published reference keys."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from protocols.boptest import run
from .common import ARCHIVE, index, lock_input, publish, require, rows


def audit(root, logs=None):
    archive = ARCHIVE/'boptest.csv'
    sha = lock_input(archive)
    cases = run.schedule(root)
    manifest = {v['case_id']:v for v in index('boptest')}
    table = list(rows(archive))
    records = {(v['building'], v['price'], v['period'], int(v['day'])):v for v in table}
    require(len(records)==len(table)==len(manifest)==60 and set(records)==set(cases),'Scenario roster')
    metrics = defaultdict(list)
    stats = defaultdict(Counter)
    unavailable = []
    # The public CSV is sufficient for the comparison. Only the exact historical
    # logs can be audited for byte-for-byte numerical provenance, including time.
    if logs is not None:
        for sample in run.summarize(root, cases, logs)['rows']:
            old = records[tuple(sample['case'])]
            for k in ('advances','terminal_probes','timing_samples','step','start','finish','reference_available'):
                require(sample[k]==float(old[k]), 'Different historical log: '+k)
            for label, value in sample['kpis'].items():
                require(value==(float(old[label]) if old[label] else None),'Different historical KPI: '+label)
    for key in cases:
        b, price, period, day = key
        old = records[key]
        item = manifest[f'{b}/{period}/{day}/{price}']
        actual = {k:float(old[k]) if old[k] else None for k in run.KPI}
        fields = ('advances','terminal_probes','timing_samples','step','start','finish')
        sample = dict(case=key,kpis=actual,**{k:float(old[k]) for k in fields})
        run.validate(sample,key)
        ref = run.reference(root,key)
        require(int(old['reference_available'])==int(ref is not None),'Publication reference changed')
        sample['reference_available'] = ref is not None
        sample['difference'] = {k:actual[k]-ref[k] for k in run.KPI if ref and k!='time_rat'
                                and actual[k] is not None and ref[k] is not None}
        require(int(item['native_or_project_limit'])==sample['advances'], 'Wrong original interval count')
        part = item['part']
        stats[part]['scenarios'] += 1
        stats[part]['matched_published_key'] += int(sample['reference_available'])
        stats[part]['advances'] += int(sample['advances'])
        stats[part]['terminal_probes'] += int(sample['terminal_probes'])
        if not sample['reference_available']:
            unavailable.append(b+'/'+period+'/'+price)
        for metric, delta in sample['difference'].items():
            metrics[metric].append(abs(delta))
    return dict(task='boptest',version=run.VERSION,archive_sha256=sha,by_part=stats,
                unavailable_reference_keys=sorted(unavailable), fresh_simulations=0,
                difference_to_published_where_available={
                    k:dict(pairs=len(v),exact=sum(d==0 for d in v),max_abs_difference=max(v))
                    for k,v in metrics.items()},
                interpretation='Frozen CSV checked against source schedule. Published reference keys are not proof of KPI equality. Timing excluded from reference comparison.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--logs',type=Path,help='Optional: identical historical logs only, not a fresh simulation')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    publish(audit(args.source,args.logs),args.out)
