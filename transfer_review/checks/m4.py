"""M4 Naive2 compatibility audit, using only original train files and an archived forecast.
Does not read any official Test target values. A shortened history is the existing project Fit.
"""
import argparse
from collections import Counter
import csv
import math
from pathlib import Path

from .common import digest, index, publish, require

# Frequencies used for seasonal scaling in the selected M4 protocol.
PERIODS = {'Yearly':1,'Quarterly':4,'Monthly':12,'Weekly':1,'Daily':1,'Hourly':24}
REFERENCE_SHA = 'f9610c625d6dee654ec458dcd07fb39373d065efc33b4f17d94c50b2aef00ef9'


def numeric(path):
    with path.open(encoding='utf-8-sig', newline='') as h:
        next(h)
        for line in h:
            seq = next(csv.reader([line.rstrip('\r\n,')]))
            while seq[-1] in ('NA',''):
                seq.pop()
            values = [float(v) for v in seq[1:]]
            require(values and all(map(math.isfinite,values)), 'Missing/nonfinite internal value')
            yield seq[0], values


def naive2(x, h, period):
    """Re-express Mcompetitions' Benchmarks and Evaluation.R, not a new baseline.

    Uses the source's 1.645 seasonality test and multiplicative classical decomposition.
    Returns *unrounded* predictions for comparison against the supplied decimal CSV.
    """
    import numpy as np
    n = len(x)
    if period == 1 or n < 3*period or math.floor(10*math.log10(n)) < period:
        return np.repeat(x[-1],h)
    dx = x - x.mean()
    norm = float(dx @ dx)
    if norm == 0.0:
        return np.repeat(x[-1],h)
    acf = [(dx[i:] @ dx[:-i])/norm for i in range(1,period+1)]
    boundary = (1.645/math.sqrt(n))*math.sqrt(1+2*math.fsum(t*t for t in acf[:-1]))
    if not abs(acf[-1]) > boundary:
        return np.repeat(x[-1],h)
    require(period % 2 == 0, 'The selected M4 seasonal periods must be even')
    kernel = np.ones(period+1)
    kernel[[0,-1]] = .5
    trend = np.convolve(x,kernel/period,mode='valid')
    require(np.all(trend>0), 'Undefined seasonal factors')
    k = period//2
    ratios = x[k:-k]/trend
    positions = np.arange(k,n-k) % period
    factors = np.bincount(positions,weights=ratios)/np.bincount(positions)
    factors /= factors.mean()
    return x[-1]/factors[(n-1)%period] * factors[np.arange(n,n+h)%period]


def audit(data):
    import numpy as np
    src = {r['input'].rsplit('/',1)[-1]:r['sha256'] for r in index('sources')}
    reference = data/'submission-Naive2.csv'
    require(digest(reference)==REFERENCE_SHA, 'Use the original Naive2 submission file')
    published = dict(numeric(reference))
    manifest = {r['series_id']:r for r in index('m4')}
    require(published.keys()==manifest.keys() and len(manifest)==100000, 'Incomplete reference')
    findings = {}
    allsmape = []
    for name,period in PERIODS.items():
        train = data / (name+'Train.csv')
        require(digest(train)==src[train.name], 'Incorrect training data: '+name)
        counts = Counter(dev_scale_zero=0, test_scale_zero=0, dev_inf_terms=0, dev_nan_terms=0)
        peak_delta = 0.
        seen = set()
        for series, values in numeric(train):
            require(series not in seen, 'Duplicate series')
            seen.add(series)
            spec = manifest[series]
            h = int(spec['horizon'])
            require(spec['frequency']==name and len(published[series])==h and
                    len(values)==int(spec['dev_last']) and len(values)-h==int(spec['fit_last']) and
                    int(spec['dev_first'])==len(values)-h+1 and int(spec['test_first'])==len(values)+1,
                    'Wrong time boundary')
            history = np.asarray(values)
            fit,dev = history[:-h],history[-h:]
            require(len(fit)>period, 'No seasonal differences')
            dev_scale = np.abs(fit[period:]-fit[:-period]).mean()
            # Independent exact check: each seasonal subseries must be constant.
            flat = all(len(set(values[j:len(fit):period]))==1 for j in range(period))
            require((dev_scale==0)==flat, 'MASE denominator check differs')
            counts['dev_scale_zero'] += int(flat)
            counts['test_scale_zero'] += int(np.all(history[period:]==history[:-period]))
            predictions = naive2(fit,h,period)
            require(np.isfinite(predictions).all(), 'Nonfinite baseline output')
            # If scale is zero, leave the error undefined. Do not fill, jitter or discard.
            with np.errstate(divide='ignore',invalid='ignore'):
                mse = np.abs(dev-predictions)/dev_scale
            counts['dev_nan_terms'] += int(np.isnan(mse).sum())
            counts['dev_inf_terms'] += int(np.isinf(mse).sum())
            denom = abs(dev)+abs(predictions)
            require((denom>0).all(),'sMAPE undefined')
            allsmape.append(float((200*abs(dev-predictions)/denom).mean()))
            official_input = naive2(history,h,period)
            errors = np.abs(official_input-np.asarray(published[series]))
            # Diagnostic only. Published decimal precision is not a score tolerance.
            counts['unequal_as_floats'] += int(np.count_nonzero(errors))
            counts['unequal_after_10_significant_digits'] += sum(
                float(format(x, '.10g')) != y
                for x,y in zip(official_input,published[series],strict=True))
            peak_delta = max(peak_delta, float(errors.max()))
            counts['series'] += 1
            counts['forecast_points'] += h
        require(seen=={k for k,v in manifest.items() if v['frequency']==name},'Incomplete frequency')
        findings[name] = dict(counts, max_abs_difference_vs_original_forecast=peak_delta)
    return {'task':'m4', 'reference_sha256':REFERENCE_SHA, 'official_test_targets_opened':False,
            'comparison':'Full histories vs published Naive2. Ten significant digits is a diagnostic, not a matching criterion.',
            'by_frequency':findings, 'dev_naive2_smape_check_only':math.fsum(allsmape)/len(allsmape),
            'dev_MASE':None,'dev_OWA':None, 'dev_series':len(allsmape),
            'reason':'Original MASE denominator may be zero after shifting the origin. No imputation or new Dev score policy.'}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,required=True)
    p.add_argument('--out',type=Path)
    opts = p.parse_args()
    publish(audit(opts.data),opts.out)
