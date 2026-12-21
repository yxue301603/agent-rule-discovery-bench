"""Shared I/O for reproducible, host-side checks."""
import csv
from hashlib import sha256
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
REPO = BASE.parent
INDEX = REPO / 'transfer' / 'index'
ARCHIVE = REPO / 'protocols' / 'evidence'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as stream:
        h = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
        return h.hexdigest()


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from csv.DictReader(stream)


def index(task):
    path = INDEX / (task + '.csv')
    locked = json.loads((INDEX.parent / 'lock.json').read_bytes())
    require(digest(path) == locked['index/' + path.name], 'Assignment differs from frozen archive')
    yield from rows(path)


def lock_input(path, *, as_name=None):
    """Verify a historical input against the original index, not its current hash alone."""
    name = as_name if as_name is not None else path.name
    records = [r for r in index('sources') if r['input'].endswith('/'+name)]
    require(len(records)==1, 'No unique archived source for '+name)
    require(digest(path)==records[0]['sha256'], 'Changed reference: '+name)
    return records[0]['sha256']


def publish(data, path):
    """Supplied output path is always new to prevent overwriting another audit."""
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True) + '\n'
    if path is None:
        print(text, end='')
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8', newline='\n') as stream:
        stream.write(text)
    print('Wrote', path.name)
