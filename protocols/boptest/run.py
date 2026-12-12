"""BOPTEST v0.9.0 baseline protocol. CPU only. No model client or leaderboard submission."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import itertools
import json
import math
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
MANIFEST = json.loads((HERE / 'upstream.json').read_bytes())
FILES = MANIFEST['files']
VERSION = 'v0.9.0'
BASE = 'https://raw.githubusercontent.com/ibpsa/project1-boptest/' + VERSION + '/'
PRICES = ('constant', 'dynamic', 'highly_dynamic')
KPI = ('tdis_tot', 'idis_tot', 'ener_tot', 'cost_tot', 'emis_tot', 'pele_tot', 'pgas_tot', 'pdih_tot', 'time_rat')
DAY = 86400
PEAK_SOURCES = {'pele_tot':'ElectricPower', 'pgas_tot':'GasPower', 'pdih_tot':'DistrictHeatingPower'}


def require(value, message):
    if not value:
        raise ValueError(message)


def check_blob(path, key):
    data = path.read_bytes()
    oid = hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
    require(oid == FILES[key], f'Unexpected upstream file {key}. Check tag and line endings.')


def publish(partial, dest):
    if os.name=='nt':
        # Exclusive creation also works on Windows filesystems without hard links.
        with partial.open('rb') as src, dest.open('xb') as target:
            shutil.copyfileobj(src, target)
    else:
        os.link(partial, dest)


def fetch(root):
    for key in FILES:
        dest = root / key
        if not dest.exists():
            dest.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                partial = Path(tmp) / 'download'
                with urlopen(BASE + key, timeout=180) as stream:
                    partial.write_bytes(stream.read())
                check_blob(partial, key)
                # Never replace a user file on a concurrent download.
                publish(partial, dest)
        check_blob(dest, key)


def schedule(root):
    require(MANIFEST['tag']==VERSION, 'Wrong BOPTEST release')
    for key in FILES:
        check_blob(root / key, key)
    config = json.loads((root/'baselines/config.json').read_bytes())
    require(config['run_user_defined_test'] is False, 'Not the published representative plan')
    result = []
    for building, plan in config.items():
        if not isinstance(plan, dict) or 'time_period' not in plan:
            continue
        require(tuple(plan['electricity_price']) == PRICES, 'Price list changed')
        days = json.loads((root/'testcases'/building/'models/days.json').read_bytes())
        require(set(plan['time_period']) == days.keys(), 'Period list changed')
        with ZipFile(root/'testcases'/building/'models/wrapped.fmu') as model:
            require(days == json.loads(model.read('resources/days.json')), 'Embedded days differ')
            mapping = json.loads(model.read('resources/kpis.json'))
            for k, source in PEAK_SOURCES.items():
                require((source in mapping)==has_supply(building,k), 'Energy supply mismatch')
        for price, period in itertools.product(PRICES, plan['time_period']):
            result.append((building, price, period, days[period]))
    require(len(result) == len(set(result)) == 60, 'Unexpected representative scenario count')
    return result


def reference(root, case):
    building, price, period, day = case
    ref = root/'baselines/csv'/f'df_kpi_{building}.csv'
    with ref.open(encoding='utf-8-sig', newline='') as fp:
        rows = [z for z in csv.DictReader(fp) if z['test_day'] == period and
                z['Scenario'] == f'{price}+Day{day}']
    if len(rows) != 1:
        return None
    return {k: float(rows[0][k]) if rows[0][k] else None for k in KPI}


def call(result):
    code, message, payload = result
    if code != 200:
        raise RuntimeError(f'BOPTEST {code}: {message}')
    return payload


def run_case(root, case):
    # Each job has its own cwd. PyFMI writes files with common names.
    building, price, period, day = case
    sys.path.insert(0, str(root))
    from testcase import TestCase
    from examples.python.controllers import baseline
    tc = TestCase(fmupath=str(root/'testcases'/building/'models/wrapped.fmu'),
                  forecast_uncertainty_params_path=str(root/'forecast/forecast_uncertainty_params.json'))
    require(tc.name == building and tc.days_json[period] == day, 'Wrong building or period')
    call(tc.set_scenario(dict(time_period=period, electricity_price=price,
                              temperature_uncertainty=None, solar_uncertainty=None, seed=None)))
    require(tc.initial_time == (day - 7)*DAY and tc.end_time == (day + 7)*DAY,
            'Unexpected official time boundaries')
    # run_baselines.run_single_case passes its default length as communication step.
    call(tc.set_step(DAY))
    u = baseline.initialize()
    count = 0
    while tc.start_time < tc.end_time:
        before = tc.start_time
        y = call(tc.advance(u))
        require(y and tc.start_time == before + DAY, 'Missing observation or stalled clock')
        count += 1
        u = baseline.compute_control(y)
    require(count == 14 and tc.start_time == tc.end_time, 'Incomplete evaluation')
    # interface.control_test makes one last request and receives an empty result.
    # This adds the final controller timing sample, not another simulation day.
    terminal = call(tc.advance(u))
    samples = len(tc.elapsed_control_time_ratio)
    require(terminal == {} and tc.start_time == tc.end_time and samples == count,
            'Unexpected terminal response or controller timing count')
    return dict(case=case, advances=count, terminal_probes=1, timing_samples=samples,
                step=tc.step, start=tc.initial_time,
                finish=tc.start_time, kpis=call(tc.get_kpis()))


def has_supply(building, key):
    if key=='pgas_tot':
        return building in ('bestest_air','bestest_hydronic','multizone_residential_hydronic')
    if key=='pdih_tot':
        return building=='singlezone_commercial_hydronic'
    return True


def validate(record, case):
    require(tuple(record['case']) == case, 'Wrong scenario')
    require(record['advances'] == 14 and record['step'] == DAY, 'Wrong control step')
    require(record['terminal_probes']==1 and record['timing_samples']==14,
            'Missing terminal probe or incomplete control timing')
    require((record['start'], record['finish']) == ((case[3]-7)*DAY, (case[3]+7)*DAY),
            'Wrong scoring window')
    kpis = record['kpis']
    require(set(kpis) == set(KPI), 'Missing or extra KPIs')
    for k, v in kpis.items():
        if not has_supply(case[0],k):
            require(v is None, f'Unexpected supply KPI {k}')
            continue
        require(type(v) in (int, float) and math.isfinite(v), f'Invalid KPI {k}')
    require(kpis['time_rat'] >= 0, 'Invalid control time')


def write(path, data):
    payload = json.dumps(data, indent=2, allow_nan=False) + '\n'
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        partial = Path(tmp) / 'row'
        partial.write_text(payload,encoding='utf8')
        publish(partial, path)


def case_file(out, case):
    return out / ('__'.join(case[:3]) + '.json')


def summarize(root, cases, out):
    result = []
    for case in cases:
        path = case_file(out, case)
        record = json.loads(path.read_bytes())
        validate(record, case)
        ref = reference(root, case)
        actual = record['kpis']
        # A difference is for engineering inspection, not a new pass threshold.
        diff = {k: actual[k]-ref[k] for k in KPI if ref and k != 'time_rat'
                and actual[k] is not None and ref[k] is not None}
        result.append(dict(**record, reference_available=bool(ref), difference=diff))
    return dict(version=VERSION, route='TestCase baseline', scenarios=len(result), rows=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('fetch', 'check', 'run', 'verify'))
    parser.add_argument('--root', type=Path, required=True, help='Dedicated upstream cache')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--building', help='One original testcase, all its configured scenarios')
    parser.add_argument('--resume', action='store_true', help='Validate existing rows, then run missing ones')
    parser.add_argument('--jobs', type=int, default=1, help='Parallel independent FMUs. Affects local time_rat.')
    args = parser.parse_args()
    if args.resume and args.mode!='run':
        parser.error('--resume is only valid for run')
    if args.jobs<1 or (args.jobs!=1 and args.mode!='run'):
        parser.error('Use a positive --jobs value with run')
    if args.mode in ('fetch','check') and args.output:
        parser.error('--output is only valid for run or verify')
    root = args.root.resolve()
    if args.mode == 'fetch':
        fetch(root)
    cases = schedule(root)
    if args.building:
        cases = [t for t in cases if t[0] == args.building]
        require(cases, 'Not a configured representative building')
    if args.mode in ('check', 'fetch'):
        print(json.dumps(dict(version=VERSION, buildings=len({v[0] for v in cases}),
                              scenarios=len(cases), csv_matched=sum(reference(root,c) is not None for c in cases))))
        return
    if not args.output:
        parser.error('Supply --output')
    out = args.output.resolve()
    require(not out.is_relative_to(root), 'Keep results outside the source cache')
    expected = {case_file(out,c).name for c in cases}
    if args.mode == 'run':
        out.mkdir(parents=True, exist_ok=args.resume)
        require(all(p.name in expected | {'summary.json'} and not p.is_symlink() for p in out.iterdir()),
                'Use a clean directory or resume the matching building inventory')
        def evaluate(case):
            dest = case_file(out, case)
            if args.resume and dest.exists():
                validate(json.loads(dest.read_bytes()), case)
                return
            with tempfile.TemporaryDirectory(prefix='boptest-') as work:
                Path(work,'version.txt').write_bytes((root/'version.txt').read_bytes())
                # Only parent verified entries from config.json are sent to the worker.
                payload = json.dumps([str(root), case, str(Path(work)/'row.json')])
                seconds = time.perf_counter()
                worker = subprocess.run([sys.executable, str(HERE/'run.py'), '_worker', payload],
                                        cwd=work, capture_output=True)
                if worker.returncode:
                    raise RuntimeError(f'{case}: worker exit {worker.returncode}\n' +
                        (worker.stdout[-1400:]+worker.stderr[-1600:]).decode(errors='replace'))
                record = json.loads(Path(work,'row.json').read_bytes())
                validate(record, case)
                write(dest, record)
                print(dest.name, round(time.perf_counter()-seconds, 2), flush=True)
        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            list(executor.map(evaluate, cases))
    require({p.name for p in out.glob('*__*.json')} == expected,
            'Incomplete or mixed building inventory')
    result = summarize(root, cases, out)
    summary = out/'summary.json'
    if args.mode == 'run' and not summary.exists():
        write(summary, result)
    require(json.loads(summary.read_bytes()) == result, 'Incorrect summary')
    print(json.dumps({'verified_scenarios': result['scenarios'], 'buildings': len({c[0] for c in cases})}))


if __name__ == '__main__':
    if sys.argv[1:2] == ['_worker']:
        root, case, dest = json.loads(sys.argv[2])
        require(tuple(case) in schedule(Path(root)), 'Unregistered case')
        write(Path(dest), run_case(Path(root), case))
    else:
        main()
