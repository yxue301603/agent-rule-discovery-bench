"""Make or verify a local source bundle. Never include data caches, accounts or private session history."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
from transfer_review.checks.common import REPO, require, digest
from transfer_review.plan import verify

BASE = "867a2e6160cba1722a76b146f67fa1e4941e47ac"
PREFIX = "agent-rule-discovery-bench/"
ROSTER = Path(__file__).with_name("bundle-files.txt")
TOP = ("protocols", "transfer", "transfer_review")
START = """# 新机测前代码包

从本目录执行以下命令，Python 3.11 及以上即可。它们核查已有证据、执行本机准备脚本的单元测试并打印两项参考复现计划。不会启动实验。

```bash
python3 -B -m transfer_review check
python3 -B -m unittest preflight.test_preflight
python3 -B -m preflight.priority both
```

[准备和验证](preflight/README.md) · [上游协议审议稿](transfer_review/protocol.md) · [原始设置](transfer/tasks.md)

此包在公开提交 867a2e6 的三个相关目录基础上增加了本机准备脚本。原有参考存档含评测端数据，不能将本压缩包直接用作参测程序的工作目录。没有捆绑新机本地数据集、运行环境、聊天历史、凭据或正式实验任务。新机核查结果和讨论页面另存在工作目录。
"""


def base_files():
    cmd = ["git", "ls-tree", "-r", "-z", "--name-only", BASE, "--", *TOP]
    files = subprocess.check_output(cmd, cwd=REPO).decode().split("\0")
    require(files.pop() == "" and len(files) == 124, "Different source baseline")
    require(
        subprocess.run(["git", "diff", "--quiet", BASE, "--", *TOP], cwd=REPO).returncode == 0,
        "Original release changed",
    )
    return files


def extension_files():
    items = ROSTER.read_text().splitlines()
    require(len(items) == len(set(items)) and ROSTER.name in items, "Check explicit source list")
    for name in items:
        p = PurePosixPath(name)
        require(
            str(p) == name and not p.is_absolute() and not any(k.startswith(".") for k in p.parts),
            "Invalid package path",
        )
        file = ROSTER.parent / name
        require(file.resolve() == file and file.is_file(), "Only regular source files are permitted")
        source = file.read_text()
        require(
            not re.search(
                r"BEGIN [A-Z ]*PRIVATE KEY|\bsk-[a-zA-Z0-9_-]{16,}|/[U]sers/[^/\s'\"]{2,}/", source
            ),
            "Local-only data in " + name,
        )
        yield "preflight/" + name


def write(archive):
    verify()
    files = base_files() + list(extension_files())
    payload = {file: (REPO / file).read_bytes() for file in files}
    payload["README.md"] = START.encode()
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in payload.items()}
    manifest = dict(upstream=BASE, sha256=hashes)
    payload["BUNDLE.json"] = (
        json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    ).encode()
    with ZipFile(archive, "x") as z:
        for name, content in sorted(payload.items()):
            info = ZipInfo(PREFIX + name)
            info.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
            z.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)


def check(archive):
    with ZipFile(archive) as z:
        require(not z.testzip(), "Source zip CRC")
        doc = json.loads(z.read(PREFIX + "BUNDLE.json"))
        require(doc["upstream"] == BASE, "Code origin")
        expected = set(doc["sha256"]) | {"BUNDLE.json"}
        files = z.namelist()
        require(
            set(files) == {PREFIX + x for x in expected} and len(expected) == len(files), "Bundle roster"
        )
        for name in expected:
            path = PurePosixPath(name)
            require(
                not path.is_absolute()
                and ".." not in path.parts
                and "\\" not in name
                and (path.parts[0] in (*TOP, "preflight") or name in ("README.md", "BUNDLE.json")),
                "Invalid package entry",
            )
            if name == "BUNDLE.json":
                continue
            raw = z.read(PREFIX + name)
            require(hashlib.sha256(raw).hexdigest() == doc["sha256"][name], "File checksum")
            if name == "README.md":
                require(raw == START.encode(), "Different quick start")
            else:
                require(raw == (REPO / name).read_bytes(), "Archive does not match the reviewed sources")
        require(
            {s for s in expected if s.startswith("preflight/")} == set(extension_files()),
            "Wrong local files",
        )
        require(sum(s.split("/")[0] in TOP for s in expected) == 124, "Incomplete release")
        with TemporaryDirectory() as tmp:
            z.extractall(tmp)
            cwd = Path(tmp) / PREFIX
            for args in (
                ("transfer_review", "check"),
                ("unittest", "preflight.test_preflight"),
                ("unittest", "discover", "-s", "transfer_review", "-t", "."),
                ("unittest", "discover", "-s", "transfer", "-t", "."),
                ("preflight.priority", "both"),
            ):
                proc = subprocess.run(
                    [sys.executable, "-E", "-s", "-B", "-m", *args], cwd=cwd, capture_output=True
                )
                require(proc.returncode == 0, proc.stderr.decode(errors="replace")[-1600:])
                print("OK", *args, flush=True)
    return dict(
        files=len(files), source_revision=BASE, sha256=digest(archive), bytes=archive.stat().st_size
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--build", action="store_true", help="Create and verify a new local source bundle")
    a = p.parse_args()
    if a.build:
        write(a.archive)
    print(json.dumps(check(a.archive)))
