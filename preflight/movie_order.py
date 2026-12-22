"""Official row order and a Dev-only wiring check for MovieLens 100K."""
import argparse
from math import fsum, sqrt, isfinite
from pathlib import Path
from zipfile import ZipFile

from transfer.movielens import MovieLens, predict
from transfer_review.checks.common import lock_input, publish, require
from transfer_review.review import encode,sha

def load(data, outer):
    """History is never made by appending two folds. No rating for the
    official outer fold is used by this function."""
    require(type(outer) is int and 1<=outer<=5,"Choose an original outer fold")
    lock_input(data)
    with ZipFile(data) as z:
        def rows(name):
            return (tuple(map(int, row.split())) for row in z.read("ml-100k/"+name).splitlines())
        base=[(u,m,r) for u,m,r,t in rows(f"u{outer}.base")]
        held=[(u,m) for u,m,r,t in rows(f"u{outer}.test")]
        dev=[(u,m,r) for u,m,r,t in rows(f"u{outer%5+1}.test")]
    devkeys={(u,m) for u,m,r in dev}
    fit=[x for x in base if x[:2] not in devkeys]
    require({(u,m,r) for u,m,r in base if (u,m) in devkeys}==set(dev),"Incorrect Dev assignment")
    require(len({r[:2] for r in base}|set(held))==100000 and
            len(base)==80000 and len(held)==len(dev)==len(devkeys)==20000 and len(fit)==60000,"Duplicate or missing rating")
    return fit,dev,base,held

def rmse(predictions,truth):
    def terms():
        for y,r in zip(predictions, truth,strict=True):
            require(type(y) in (int,float) and isfinite(y),"Invalid predicted rating")
            yield (y-r)**2
    return sqrt(fsum(terms())/len(truth))

def audit(data):
    legacy=MovieLens(data)
    result=[]
    for outer in range(1,6):
        fit,dev,base,held=load(data,outer)
        old=legacy.split(outer)
        require(tuple(dev)==old["dev"] and set(old["fit"])==set(fit) and
                [r[:2] for r in old["test"]]==held,"Assignment drift")
        previous=old["fit"]+old["dev"]
        require(set(previous)==set(base),"History changed")
        dev_x=[v[:2] for v in dev]
        prediction=predict(fit,dev_x)
        dev_metric=rmse(prediction,[r[2] for r in dev])
        require(dev_metric==rmse(predict(old["fit"],dev_x),[r[2] for r in dev]),"Mean fixture changed")
        def unseen(history, pairs):
            users={r[0] for r in history}
            films={r[1] for r in history}
            return dict(distinct_users=len({u for u,_ in pairs}),unseen_users=len({u for u,m in pairs}-users),
                        unseen_films=len({m for u,m in pairs}-films),rows_unseen_user=sum(u not in users for u,m in pairs),
                        rows_unseen_film=sum(m not in films for u,m in pairs))
        result.append(dict(outer=outer,matching_positions=sum(a==b for a,b in zip(previous,base,strict=True)),
                     original_train_order=sha(encode(base)),original_query_order=sha(encode(held)),
                     dev_inputs=sha(encode([fit,dev_x])),dev=unseen(fit,dev_x),test=unseen(base,held),
                     dev_reference_RMSE=dev_metric))
    return dict(checked_folds=result,selected_outer=None,model_calls=0,test_predictions=0,
        scope="Proposed original row order. Dev-only host check using the archived mean fixture, no model or fitting.")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache",type=Path,required=True)
    p.add_argument("--out",type=Path)
    args=p.parse_args()
    publish(audit(args.cache/"movielens/ml-100k-selection.zip"),args.out)
