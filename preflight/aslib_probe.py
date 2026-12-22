"""Offline field-order probe. It has no runtimes, instance names or solver matrix."""
import json
from hashlib import sha256
import sys
from pathlib import Path

assert not any(Path(p).exists() for p in ("/source","/cache","/data","/out"))
assert {p.parent.name for p in Path("/sys/class/net").glob("*/flags") if int(p.read_text(),16)&1}=={"lo"}
known=[]
for raw in sys.stdin.buffer:
    message=json.loads(raw)
    if "steps" in message:
        assert not known and set(message)=={"steps","cutoff"}
        order=message["steps"]
        assert order==["Pre","Basic","KLB","CG"] and message["cutoff"]==1200
        suggestion=order[0]
    else:
        assert set(message)=={"group","cost","status","values","elapsed"}
        assert message["group"]==order[len(known)] and message["cost"]>=0
        assert isinstance(message["values"],dict)
        known.append(message["group"])
        if message["status"]=="presolved" or message["elapsed"]>=1200 or len(known)==len(order):
            known=[]
            suggestion=None
        else:
            suggestion=order[len(known)]
    print(json.dumps([suggestion,sha256(raw).hexdigest()]),flush=True)
assert not known
