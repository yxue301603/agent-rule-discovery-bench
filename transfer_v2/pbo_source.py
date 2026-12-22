"""Install a content-verified 2019 IOHexperimenter source tree outside the checkout.

Use --zip for an offline codeload archive or explicitly --fetch. GitHub may
repack ZIP containers, so verify the path list and every blob, not timestamps.
"""

import argparse
import json
from hashlib import sha1
from io import BytesIO
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from preflight.legacy import RELEASES, verify_source
from transfer_review.checks.common import require
from transfer_review.review import encode, sha

RELEASE = "IOH-20191220"

CATALOG, REV = RELEASES[RELEASE]
INVENTORY = "eb7fa8eae3f037ec582a58455f866639c63c1e22154c32ce6a2f4b5c3f9a9771"
URL = "https://codeload.github.com/IOHprofiler/IOHexperimenter/zip/" + REV


def check_tree(tree):
    pairs = sorted((row["path"], row["sha"]) for row in tree if row["type"] == "blob")
    require(len(pairs) == 99 and sha(encode(pairs)) == INVENTORY, "Unexpected IOH source inventory")


def check_existing(refs):
    check_tree(json.loads((refs / CATALOG).read_bytes())["tree"])
    return verify_source(refs, RELEASE)


def install(refs, archive):
    root = refs / RELEASE
    require(
        not root.exists() and not (refs / CATALOG).exists(), "Refuse to replace an existing source tree"
    )
    refs.mkdir(parents=True, exist_ok=True)
    expected = "IOHexperimenter-" + REV + "/"
    with ZipFile(archive) as z, TemporaryDirectory(dir=refs) as temporary:
        base = Path(temporary)
        contents = {}
        tree = []
        for item in z.infolist():
            if item.is_dir():
                continue
            require(item.filename.startswith(expected), "Wrong source revision")
            relative = item.filename[len(expected) :]
            path = PurePosixPath(relative)
            require(
                path.as_posix() == relative
                and not path.is_absolute()
                and ".." not in path.parts
                and relative not in contents,
                "Invalid source path",
            )
            raw = z.read(item)
            oid = sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            tree.append({"path": relative, "type": "blob", "sha": oid})
            contents[relative] = raw
        check_tree(tree)
        for name, value in contents.items():
            target = base / RELEASE / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(value)
        (base / CATALOG).write_bytes(encode({"sha": REV, "tree": tree, "truncated": False}))
        check_existing(base)
        (base / RELEASE).rename(root)
        (base / CATALOG).rename(refs / CATALOG)
    return check_existing(refs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refs", type=Path, required=True)
    methods = parser.add_mutually_exclusive_group()
    methods.add_argument("--zip", type=Path)
    methods.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    if (args.refs / RELEASE).exists():
        count = check_existing(args.refs)
    elif args.zip:
        count = install(args.refs, args.zip)
    elif args.fetch:
        with urlopen(URL, timeout=120) as stream:
            count = install(args.refs, BytesIO(stream.read()))
    else:
        parser.error("Select --zip or --fetch to populate the source tree")
    print(REV, count)
