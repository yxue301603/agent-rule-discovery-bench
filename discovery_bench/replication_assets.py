"""Fetch three previously unused circuit bundles from the already pinned upstream revision."""
import hashlib
import json
from pathlib import Path
from urllib.request import Request,urlopen
from replication_design import CASES

ROOT=Path(__file__).resolve().parents[1]
REV="a93ba3fc1b53246a81646552f1af54881c349493"
DIR="bbo/tasks/bboplace/assets/repair_bundles/"
def fetch(url):
    with urlopen(Request(url,headers={"User-Agent":"benchmark-replication"}),timeout=60) as r:
        return r.read()

if __name__=="__main__":
    tree=json.loads(fetch(f"https://api.github.com/repos/lamda-bbo/agentic-bbo/git/trees/{REV}?recursive=1"))
    assert not tree["truncated"]
    blobs={r["path"]:r["sha"] for r in tree["tree"]}
    hashes={}
    for name in CASES["macro"]:
        filename=name+"__s2.json"
        path=ROOT/"bbob-api/outputs/agentic_assets"/filename
        url=f"https://raw.githubusercontent.com/lamda-bbo/agentic-bbo/{REV}/{DIR}{filename}"
        body=path.read_bytes() if path.exists() else fetch(url)
        digest=hashlib.sha1(b"blob "+str(len(body)).encode()+b"\0"+body).hexdigest()
        assert digest==blobs[DIR+filename]
        data=json.loads(body)
        assert data["benchmark"]==name and data["seed"]==2 and len(data["initializations"])==50
        if not path.exists(): path.write_bytes(body)
        hashes[name]=hashlib.sha256(body).hexdigest()
        print(name,hashes[name],flush=True)
    dest=Path(__file__).parent/"replication_20261130/circuit_hashes.json"
    if dest.exists(): assert json.loads(dest.read_text())==hashes
    else: dest.write_text(json.dumps(hashes,indent=2),encoding="utf8")
