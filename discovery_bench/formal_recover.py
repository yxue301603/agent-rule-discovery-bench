"""Supplement only slots with two generation failures. Preserve both primary attempts."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from formal_five import OUT, protocol
from harness import author
from seven_pilot import dump


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--keys",type=Path,required=True)
    p.add_argument("--workers",type=int,default=3)
    p.add_argument("--wave",type=int,default=1)
    args=p.parse_args()
    prompts=protocol()
    def recover(d):
        task,model,arm,_=d.relative_to(OUT/"runs").parts
        dest=d/f"recovery-{args.wave}.json"
        if (d/"policy.json").exists() or dest.exists():
            return
        try:
            obj=author(model,prompts[task][arm],args.keys)
        except (ValueError,OSError,RuntimeError) as exc:
            dump(dest,{"status":"generation_failure","error":str(exc)[:400]})
        else:
            dump(dest,{"status":"received","wave":args.wave})
            dump(d/"policy.json",obj)
    dirs=sorted(p.parent for p in (OUT/"runs").rglob("failure-2.json") if not (p.parent/"policy.json").exists())
    if args.wave>1:
        dirs=[d for d in dirs if (d/f"recovery-{args.wave-1}.json").is_file()]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        fs={pool.submit(recover,d):d for d in dirs}
        for f in as_completed(fs):
            f.result()
            print(fs[f].relative_to(OUT),flush=True)

if __name__=="__main__":
    main()
