"""Prepare the pinned native Linux scoring assets; no root or model key required."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
from urllib.request import Request,urlopen
import zipfile

FB="https://dl.fbaipublicfiles.com/compiler_gym/"
UB="https://archive.ubuntu.com/ubuntu/pool/"
FILES={
    "llvm.tar.bz2":(FB+"llvm-v0-linux.tar.bz2","59c3f328efd51994a11168ca15e43a8d422233796c6bc167c9eb771c7bd6b57e"),
    "cbench.tar.bz2":(FB+"llvm_bitcodes-10.0.0-cBench-v1-linux.tar.bz2","601fff3944c866f6617e653b6eb5c1521382c935f56ca1f36a9f5cf1a49f3de5"),
    "wrapped.fmu":("https://raw.githubusercontent.com/ibpsa/project1-boptest/v0.9.0/testcases/bestest_hydronic_heat_pump/models/wrapped.fmu","674b9500c1c89fdbec64f2c053af8ddcd06afebe63bd7c1b7fc708692a11863e"),
    "libtinfo5_6.1-1ubuntu1.18.04.1_amd64.deb":(UB+"main/n/ncurses/libtinfo5_6.1-1ubuntu1.18.04.1_amd64.deb","f7a59966bba0f997dd1bee0994c43cd563026a81e791cacc6540a2a8c9a49e53"),
    "libgfortran4_7.5.0-6ubuntu2_amd64.deb":(UB+"universe/g/gcc-7/libgfortran4_7.5.0-6ubuntu2_amd64.deb","9191a744ea8e1cb877c26bfb1cb6efa06305be49c7053eecfee5f1037a8005d5"),
    "libquadmath0_12.3.0-1ubuntu1~22.04.3_amd64.deb":(UB+"main/g/gcc-12/libquadmath0_12.3.0-1ubuntu1~22.04.3_amd64.deb","c4c59e67e76674c8c494ce5e0415b71d770a759b48893c0d3cbabddceeb690b2"),
}


def prepare(out,cache):
    cache.mkdir(parents=True,exist_ok=True)
    out.mkdir(parents=True,exist_ok=True)
    for name,(url,digest) in FILES.items():
        dest=cache/name
        if not dest.is_file():
            tmp=dest.with_suffix(".partial")
            with urlopen(Request(url,headers={"User-Agent":"discovery-benchmark/1"}),timeout=120) as src,tmp.open("wb") as sink:
                shutil.copyfileobj(src,sink)
            if hashlib.sha256(tmp.read_bytes()).hexdigest()!=digest:
                raise ValueError("Download checksum mismatch: "+name)
            tmp.replace(dest)
        if hashlib.sha256(dest.read_bytes()).hexdigest()!=digest:
            raise ValueError("Cache checksum mismatch: "+str(dest))
        if name.endswith(".deb"):
            subprocess.run(["dpkg-deb","-x",str(dest),str(out/"compat")],check=True)
    programs = ["qsort", "bitcount", "dijkstra", "susan", "crc32", "patricia", "stringsearch", "adpcm", "sha", "blowfish"]
    for archive,files in [("llvm.tar.bz2",["bin/opt"]),("cbench.tar.bz2",[f"cBench-v1/{p}.bc" for p in programs])]:
        with tarfile.open(cache/archive) as tar:
            for name in files:
                with tar.extractfile(name) as src,(out/Path(name).name).open("wb") as sink:
                    shutil.copyfileobj(src,sink)
    (out/"opt").chmod(0o755)
    with zipfile.ZipFile(cache/"wrapped.fmu") as f:
        f.extractall(out/"fmu")
    print("Assets prepared at",out.resolve())


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=Path(__file__).parent/"assets")
    parser.add_argument("--cache",type=Path,default=Path(__file__).parent/"downloads")
    a=parser.parse_args()
    prepare(a.out,a.cache)
