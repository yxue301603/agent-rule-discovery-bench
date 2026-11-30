"""Exploratory same-code checks of the first new Codex targeted draw in each core task."""
from hashlib import sha256
from formal_five import CASES,OUT,folder,protocol,AMENDED
from seven_pilot import read,dump

EDITS={
 "macro":("f[k]=Math.abs(a[i]-a[j])+Math.abs(a[i+N]-a[j+N]);","f[k]=0;"),
 "wfg":("const metric = Array.from(sensitivity, value =>",
        "shared.set(Array.from(shared,(_,j)=>shared[(j+6)%D])); const metric = Array.from(sensitivity, value =>")}
def main():
    assert AMENDED
    protocol()
    for task,(old,new) in EDITS.items():
        if task=="macro":
            from formal_five_env import score,audit
        else:
            from formal_extension_env import score,audit
        code=read(folder(task,"codex","targeted",1)/"policy.json")["code"]
        assert code.count(old)==1
        for case in CASES[task]:
            for label,submitted in (("intact",code),("ablated",code.replace(old,new))):
                dest=OUT/"fresh_edits"/task/(case+"-"+label+".json")
                if dest.exists(): continue
                rec=score(task,case,submitted,False)
                audit(task,case,rec)
                rec.update(old=old,new=new,model="codex",arm="targeted",draw=1,code_sha256=sha256(submitted.encode()).hexdigest())
                dump(dest,rec)
                print(task,case,label,rec["status"],rec["score"],flush=True)
if __name__=="__main__": main()
