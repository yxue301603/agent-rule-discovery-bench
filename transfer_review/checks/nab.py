"""Review archived ARTime with the native scorer and the approved Dev-only threshold."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
import io
import importlib.util
from hashlib import sha256
import itertools
from tempfile import TemporaryDirectory
import json
import math
from pathlib import Path
from zipfile import ZipFile

from .common import BASE, digest, index, publish, require


REV = 'ea702d75cc2258d9d7dd35ca8e5e2539d71f3140'
MEMBERS = BASE/'reference'/'nab_members.json'
SWEEPER = '281b616a795d17ae517d048a48da2b75db247f7b691b6761f724bd12d8f85255'


def reader(z):
    """Old branch and commit ZIPs differ in their root name and container bytes."""
    manifest = json.loads(MEMBERS.read_bytes())
    roots = {name.split('/')[0] for name in z.namelist()}
    require(len(roots)==1 and len(manifest)==122,'Unexpected NAB archive')
    prefix = roots.pop()+'/'
    counts = Counter(z.namelist())
    require(all(counts[prefix+name]==1 for name in manifest),'Missing or duplicate NAB member')
    def raw(name):
        require(name in manifest,'No pinned member: '+name)
        content = z.read(prefix+name)
        require(sha256(content).hexdigest()==manifest[name],'Changed NAB member: '+name)
        return content
    return raw


def check_archive(path):
    with ZipFile(path) as z:
        raw=reader(z)
        for name in json.loads(MEMBERS.read_bytes()):
            raw(name)


def choose_thresholds(mod, profiles, dev):
    expected = {r['case_id']:int(r['native_or_project_limit']) for r in index('nab') if r['part']=='dev'}
    require(len(dev)==len(expected) and [v[3] for v in dev]==list(expected),
            'Calibration requires the archived Dev stream order')
    for times,values,windows,key in dev:
        require(len(times)==len(values)==expected[key] and
                all(type(v) in (float,int) and 0<=v<=1 for v in values),'Invalid Dev predictions')
    locks={}
    for k,v in profiles.items():
        sweep=mod.Sweeper(probationPercent=.15,costMatrix=v['CostMatrix'])
        points=list(itertools.chain.from_iterable(sweep.calcSweepScore(*d) for d in dev))
        # Stable ordering matches the upstream optimizer.
        locks[k]=sorted(sweep.calcScoreByThreshold(points),key=lambda x:x.score,reverse=True)[0].threshold
    return locks


def calibration(data, predictions):
    """Host-only. Recalculate from ordered Dev score vectors, never accept arbitrary thresholds."""
    expected = [r['case_id'] for r in index('nab') if r['part']=='dev']
    require(type(predictions) is dict and set(predictions)==set(expected),'Expected exact Dev roster')
    with ZipFile(data/'nabsrc.zip') as z, TemporaryDirectory() as folder:
        raw = reader(z)
        mod = scorer(raw,folder)
        windows=json.loads(raw('labels/combined_windows.json'))
        profiles=json.loads(raw('config/profiles.json'))
        dev=[]
        for key in expected:
            times=tuple(datetime.fromisoformat(r['timestamp']) for r in
                        csv.DictReader(io.StringIO(raw('data/'+key).decode('utf-8-sig'))))
            w=tuple(tuple(datetime.fromisoformat(v) for v in pair) for pair in windows[key])
            require(type(predictions[key]) in (tuple,list),'Dev vectors must be in native row order')
            dev.append((times,tuple(predictions[key]),w,key))
        return choose_thresholds(mod,profiles,dev)


def scorer(raw,folder):
    src=Path(folder)/'sweeper.py'
    src.write_bytes(raw('nab/sweeper.py'))
    require(digest(src)==SWEEPER,'Wrong Sweeper source')
    spec=importlib.util.spec_from_file_location('pinned_sweeper',src)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def audit(data):
    """Lock all Dev thresholds before consuming Test predictions. Normalize on Test."""
    records=list(index('nab'))
    with ZipFile(data/'nabsrc.zip') as z, TemporaryDirectory() as folder:
        raw = reader(z)
        mod=scorer(raw,folder)
        windows=json.loads(raw('labels/combined_windows.json'))
        profiles=json.loads(raw('config/profiles.json'))
        require(len(profiles)==3, 'NAB archive or scorer invariant failed')
        def csvdata(path):
            return csv.DictReader(io.StringIO(raw(path).decode('utf-8-sig')))
        anomalies={}
        def stream_order_audit():
            # The upstream corpus reader preserves file order. A strict sort would
            # change repeated timestamps and one backward jump in the original data.
            for row in records:
                folder,source=row['case_id'].split('/')
                times=[datetime.fromisoformat(q['timestamp']) for q in csvdata('data/'+row['case_id'])]
                archived=[datetime.fromisoformat(q['timestamp']) for q in
                          csvdata(f'results/ARTime/{folder}/ARTime_{source}')]
                require(times==archived and len(times)==int(row['native_or_project_limit']), 'NAB archive or scorer invariant failed')
                count=anomalies.setdefault(row['part'],Counter())
                count['checked_streams']+=1
                count['streams_with_repeated_timestamps']+=int(len(set(times))<len(times))
                count['repeated_timestamps_beyond_first']+=len(times)-len(set(times))
                count['backwards_steps']+=sum(a>b for a,b in itertools.pairwise(times))
        def streams(phase):
            for row in records:
                if row['part']!=phase:
                    continue
                key=row['case_id']
                folder,source=key.split('/')
                w=tuple(tuple(datetime.fromisoformat(v) for v in pair) for pair in windows[key])
                obs=[(datetime.fromisoformat(o['timestamp']),float(o['anomaly_score']))
                     for o in csvdata(f'results/ARTime/{folder}/ARTime_{source}')]
                require(len(obs)==int(row['native_or_project_limit']), 'NAB archive or scorer invariant failed')
                t,values=zip(*obs)
                require(all(0<=q<=1 for q in values), 'NAB archive or scorer invariant failed')
                yield t,values,w,key
        dev=list(streams('dev'))
        require(len(dev)==18, 'NAB archive or scorer invariant failed')
        locks=choose_thresholds(mod,profiles,dev)
        require(locks==calibration(data,{v[3]:v[1] for v in dev}),'Host calibration differs')
        test=list(streams('test'))
        require(len(test)==17 and not {d[-1] for d in dev}&{d[-1] for d in test}, 'NAB archive or scorer invariant failed')
        summary={}
        for k,v in profiles.items():
            costs=v['CostMatrix']
            sweep=mod.Sweeper(probationPercent=.15,costMatrix=costs)
            threshold=locks[k]
            rows=[sweep.scoreDataSet(*d,threshold)[1] for d in test]
            require(all(q is not None for q in rows), 'No native score at locked Dev threshold. Stop here.')
            scores=math.fsum(q.score for q in rows)
            test_ids={d[-1] for d in test}
            nullrows=[q for q in csvdata('results/null/null_'+k+'_scores.csv') if q['File'] in test_ids]
            require(len(nullrows)==len({q['File'] for q in nullrows})==len(test), 'NAB archive or scorer invariant failed')
            null=math.fsum(float(q['Score']) for q in nullrows)
            nw=sum(len(windows[t]) for t in test_ids)
            require(math.isclose(null,-nw*costs['fnWeight']), 'NAB archive or scorer invariant failed')
            perfect=nw*costs['tpWeight']
            require(perfect>null, 'NAB archive or scorer invariant failed')
            summary[k]=dict(dev_threshold=threshold,test_windows=nw,raw=scores,null=null,perfect=perfect,
                            normalized=100*(scores-null)/(perfect-null))
        stream_order_audit()
        # Reproduce a missing return value on a constant unit-test stream.
        # The synthetic input is not a dataset, model score or proposed threshold.
        sw = mod.Sweeper(costMatrix=dict(tpWeight=1.,fnWeight=1.,fpWeight=.2))
        times = [datetime(2000,1,1)+timedelta(days=i) for i in range(10)]
        missing = sw.scoreDataSet(times,[.6]*len(times),[],'unit',.4)[1] is None
        require(missing,'Unexpected behavior on the out-of-range threshold check')
        return dict(task='nab',missing_score_reproduced_on_unit_fixture=missing,
            missing_score_on_archived_test=False, source='Archived ARTime outputs, only Dev calibrated, not an Agent result.',
            original_row_order_unchanged=anomalies,
            dev_streams=len(dev),test_streams=len(test),dev_points=sum(len(d[0]) for d in dev),
            test_points=sum(len(d[0]) for d in test),profiles=summary,
            sweeper_sha256=SWEEPER,members_sha256=digest(MEMBERS),archive_sha256=digest(data/'nabsrc.zip'))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args()
    publish(audit(args.data),args.out)
