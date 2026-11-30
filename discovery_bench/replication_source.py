"""Replay the six specific, previously published policy edits on the frozen new panel."""
import hashlib
import sys
from formal_five import HERE, CASES, OUT, REPLICATION, protocol
from replication_design import SOURCE_TESTS
from seven_pilot import read,dump

def replay(task, timing_check=False):
    assert REPLICATION
    protocol()
    if task=="macro":
        from formal_five_env import score,audit
    else:
        from formal_extension_env import score,audit
    for panel,policy_path,old_record in SOURCE_TESTS[task]:
        policy=read(HERE/panel/policy_path)
        change=read(HERE/panel/old_record)
        original=policy["code"]
        assert original.count(change["old"])==1
        source=original.replace(change["old"],change["new"])
        for case in CASES[task]:
            for label,code in (("intact",original),("ablated",source)):
                dest=OUT/("timing_check" if timing_check else "transfer")/task/old_record.split("/")[1]/(case+"-"+label+".json")
                digest=hashlib.sha256(code.encode()).hexdigest()
                if dest.exists():
                    assert read(dest)["code_sha256"]==digest
                    continue
                rec=score(task,case,code,False)
                audit(task,case,rec)
                rec.update(code_sha256=digest,policy_path=panel+"/"+policy_path,edit_path=panel+"/"+old_record)
                dump(dest,rec)
                print(task,dest.parent.name,case,label,rec["status"],rec["score"],flush=True)

if __name__=="__main__":
    for task in (a for a in sys.argv[1:] if a!="--timing-check"): replay(task,"--timing-check" in sys.argv)
