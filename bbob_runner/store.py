"""Private, write-through run files. Never deserialize arbitrary Python objects."""

from __future__ import annotations

import base64
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from bbob_crossgroup.handoff import snapshot


class Stop(RuntimeError):
    """A host or authorization issue. Preserve the run and stop dispatching."""


class Invalid(ValueError):
    """Participant can revise the current action without a new task."""


class Failed(RuntimeError):
    """An explicit non-retriable failure of one participant or program."""


def must(ok, message):
    if not ok:
        raise Stop(message)


def now():
    return datetime.now(UTC).isoformat()


def pack(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def sha(data):
    if not isinstance(data, bytes):
        data = pack(data)
    return sha256(data).hexdigest()


def load(p):
    return json.loads(Path(p).read_bytes())


def write(p, obj, *, replace=False):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = obj if isinstance(obj, bytes) else pack(obj) + b"\n"
    fd, tmp = tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(tmp, p)
        else:
            os.link(tmp, p)
        d = os.open(p.parent, os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def locked(path):
    import fcntl

    with Path(path).open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Stop("Another process is using this run or budget") from exc
        yield


def unpack_file(value):
    if isinstance(value, str):
        return value.encode()
    if type(value) is dict and set(value) == {"base64"} and isinstance(value["base64"], str):
        return base64.b64decode(value["base64"], validate=True)
    raise Invalid("文件须为文字或只含 base64 字段的对象。")


class Blobs:
    """A run-private content store. Only explicitly projected files are mounted."""

    def __init__(self, root):
        self.home = Path(root) / "objects"

    def put(self, raw):
        key = sha(raw)
        p = self.home / key[:2] / key
        if not p.exists():
            write(p, raw)
        return key

    def get(self, key):
        must(
            isinstance(key, str) and len(key) == 64 and all(c in "0123456789abcdef" for c in key),
            "Invalid object id",
        )
        raw = (self.home / key[:2] / key).read_bytes()
        must(sha(raw) == key, "Object changed")
        return raw

    def files(self, items):
        return {n: self.put(b) for n, b in snapshot(items)}

    def materialize(self, entries):
        return dict(snapshot({name: self.get(key) for name, key in entries.items()}))


def write_public(directory, files):
    """The directory is new, private on the host and mounted read-only in a fresh namespace."""
    directory.mkdir(mode=0o755, parents=True, exist_ok=False)
    directory.chmod(0o755)
    for name, raw in snapshot(files):
        p = directory / name
        p.parent.mkdir(parents=True, exist_ok=True)
        for parent in p.parents:
            if parent == directory:
                break
            parent.chmod(0o755)
        with p.open("xb") as h:
            h.write(raw)
        p.chmod(0o444)
