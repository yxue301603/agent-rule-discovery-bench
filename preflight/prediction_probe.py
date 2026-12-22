"""Run only inside the offline smoke-test container. No benchmark files or labels."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys


def emit(v):
    print(json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(",",":")),flush=True)


def next_row():
    return json.loads(sys.stdin.buffer.readline())


def check():
    assert not any(x in os.environ for x in ("ANTHROPIC_API_KEY","OPENAI_API_KEY","DEEPSEEK_API_KEY",
                                            "PROBE_HOST_ONLY","CODEX_HOME","DSH_HOME"))
    assert {p.parent.name for p in Path("/sys/class/net").glob("*/flags") if int(p.read_text(),16)&1}=={"lo"}
    assert not any(Path(p).exists() for p in ("/source","/cache","/data","/out","/var/run/docker.sock"))
    emit({"empty":True})


def main():
    check()
    sys.path.insert(0,"/tmp")
    sys.path.insert(0,"/deps")
    sys.path.insert(0,"/public")
    kind=sys.argv[1]
    if kind=="movielens":
        from method import predict
        data=next_row()
        assert set(data)=={"history","queries"}
        assert all(len(r)==3 for r in data["history"])
        assert all(len(r)==2 for r in data["queries"])
        emit(predict(data["history"],data["queries"]))
    elif kind=="m4":
        import numpy as np
        from method import naive2
        for line in sys.stdin.buffer:
            # Three frequencies share period 1 in the chosen R reference.
            # A numerical period alone does not identify the original frequency.
            data=json.loads(line)
            assert set(data)=={"history","frequency","period","horizon"}
            ref={"Yearly":(1,6),"Quarterly":(4,8),"Monthly":(12,18),
                 "Weekly":(1,13),"Daily":(1,14),"Hourly":(24,48)}
            assert ref[data["frequency"]]==(data["period"],data["horizon"])
            result=naive2(np.asarray(data["history"],dtype=np.float64),data["horizon"],data["period"])
            emit([data["frequency"],result.tolist()])
    elif kind=="nab":
        # The released NullDetector.handleRecord returns 0.5 for every row.
        from method import score
        for line in sys.stdin.buffer:
            point=json.loads(line)
            assert set(point)=={"timestamp","value"}
            emit(score(point))
    elif kind=="hpob":
        from contextlib import redirect_stdout
        import random
        import numpy as np
        from method import RandomSearch
        with redirect_stdout(sys.stderr):
            algorithm=RandomSearch()
        data=next_row()
        assert set(data)=={"X_obs","y_obs","X_pen","replay_rng"}
        state=data["replay_rng"]
        random.setstate((state[0],tuple(state[1]),state[2]))
        obs=np.array(data["X_obs"],dtype=np.float64)
        y=np.array(data["y_obs"],dtype=np.float64)
        pen=np.array(data["X_pen"],dtype=np.float64)
        assert len(obs)==len(y)==5
        tracker=sha256()
        while True:
            for arr in (obs,y,pen):
                tracker.update(arr.tobytes())
            idx=algorithm.observe_and_suggest(X_obs=obs.copy(),y_obs=y.copy(),X_pen=pen.copy())
            emit([idx,tracker.hexdigest()])
            line=sys.stdin.buffer.readline()
            if not line:break
            result=json.loads(line)
            assert set(result)=={"observation"}
            obs=np.vstack((obs,pen[idx]))
            y=np.vstack((y,np.array(result["observation"]).reshape((1,1))))
            pen=np.delete(pen,idx,axis=0)
    else:
        raise ValueError("Unknown fixed probe")


if __name__=="__main__":
    main()
