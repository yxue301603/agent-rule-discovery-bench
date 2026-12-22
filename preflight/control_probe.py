"""Fixed actor-side interface checks only. No project, archive, instance ID or score access."""
import json
from pathlib import Path
import socket
import sys


def receive_alchemy(frame, position):
    assert set(frame)=={"step_type","reward","discount","observation"}
    assert set(frame["observation"])=={"symbolic_obs"}
    assert len(frame["observation"]["symbolic_obs"])==39
    assert frame["step_type"]==(0 if position==0 else 2 if position==200 else 1)
    assert (frame["reward"] is None)==(position==0)
    assert (frame["discount"] is None)==(position==0)
    # No-op, the original action zero. This exercise only checks reset/timing.
    return None if position==200 else 0


def run(kind):
    assert not any(Path(p).exists() for p in ("/source","/native","/deps","/out","/var/run/docker.sock"))
    assert {p.parent.name for p in Path("/sys/class/net").glob("*/flags") if int(p.read_text(),16)&1}=={"lo"}
    if kind=="boptest":
        sys.path.insert(0,"/")
        import baseline
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.connect("/wire/control.sock")
        with s.makefile("rb") as recv:
            n=0
            for line in recv:
                frame=json.loads(line)
                if kind=="alchemy":
                    answer=receive_alchemy(frame,n)
                else:
                    assert kind=="boptest"
                    if n==0:
                        assert frame is None
                        answer=baseline.initialize()
                    else:
                        assert isinstance(frame,dict) and frame
                        answer=baseline.compute_control(frame)
                s.sendall(json.dumps(answer,allow_nan=False).encode()+b"\n")
                n+=1
            assert n==(201 if kind=="alchemy" else 15)


if __name__=="__main__":
    run(sys.argv[1])
