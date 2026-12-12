"""Prepare the official, version-locked cocopp archive *catalogs*, not result data.

cocopp imports eight catalogs even when processing a local directory. Separate
that one-time dependency fetch from the offline experiment. Keep the user's own
platformdirs cache untouched, including on Windows.
"""
from __future__ import annotations

import ast
from contextlib import contextmanager
import hashlib
from pathlib import Path
import tempfile
import time
from unittest.mock import patch
import urllib.request

ARCHIVE_REV = "440fd72f07e90537b18b6f39866a906e0506dc70"
RAW = f"https://raw.githubusercontent.com/numbbo/data-archive/{ARCHIVE_REV}/data-archive"
REMOTE = "https://numbbo.github.io/data-archive/data-archive"
FILENAME = "coco_archive_definition.txt"
SHA256 = {
    "": "220eb0867b52a8b5426f603442653624699af2b6fad635dd08e14a362d445f82",
    "bbob": "a841ce34af0687e4302ee2dfcb0a54e705f2f9da929eb0c14053237ca93b3f33",
    "bbob-biobj": "f8416ccd03813be11a35f5088270bde8743ae302b8edeb26fad44fee6a98cede",
    "bbob-boxed": "8d5428740707a4437751717acd2b2b68c73225ef73d09888671d06c9d4b467bf",
    "bbob-constrained": "34be44144be84ed52131558e9ccfdcfe70cbaff5d9b59a6c6be1726dcc7be84f",
    "bbob-largescale": "095564a0ee264baabbe379ee2c8140f1d8ecf060b02ca6a6ad61fc43e58658c9",
    "bbob-mixint": "eef40f2ac459b6440f8f16544671cd62a0b681f9c619ec64ad98333f9bde7209",
    "bbob-noisy": "ce72faa8048a4a467df7e37789dd9bbc2fdbf92e4947a1c04b8a75e0c5263ddc",
}


def checked(name: str, data: bytes) -> bytes:
    if hashlib.sha256(data).hexdigest() != SHA256[name]:
        raise ValueError(f"corrupt cocopp index for {name or 'all'}, use a fresh --cache")
    return data


def prepare(cache: Path) -> None:
    for name in SHA256:
        relative = Path(name) / FILENAME
        target = cache / relative
        if target.exists():
            checked(name, target.read_bytes())
            continue
        url = RAW + "/" + relative.as_posix()
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    data = checked(name, r.read())
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as f:
            f.write(data)


def load_catalogs(cache: Path) -> dict[str, bytes]:
    try:
        return {name: checked(name, (cache / name / FILENAME).read_bytes()) for name in SHA256}
    except FileNotFoundError as exc:
        raise FileNotFoundError("run 'prepare' first or supply the prepared --cache directory") from exc


@contextmanager
def local_cocopp(catalogs: dict[str, bytes]):
    """Match cocopp.archiving._url_add, in a fresh disposable cache."""
    import platformdirs

    original = platformdirs.user_cache_dir
    with tempfile.TemporaryDirectory() as temp:
        for name, data in catalogs.items():
            filename = Path(temp) / "das" / "da" / name / FILENAME
            filename.parent.mkdir(exist_ok=True, parents=True)
            entries = ast.literal_eval(checked(name, data).decode("utf-8"))
            entries.append(("_url_", (REMOTE + "/" + name).rstrip("/")))
            entries.sort(key=lambda item: (item[0].split("/")[0], item))
            filename.write_text(repr(entries).replace("(", "\n("), encoding="utf-8")

        def cache_dir(appname=None, *args, **kwargs):
            if appname == "cocopp":
                return temp
            return original(appname, *args, **kwargs)

        with patch.object(platformdirs, "user_cache_dir", cache_dir):
            import cocopp
        yield cocopp
