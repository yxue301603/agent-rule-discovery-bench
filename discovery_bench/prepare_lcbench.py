"""Fetch only the frozen learning-curve array needed by the pilot."""
from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

FOLDER = Path(__file__).resolve().parents[1]/"selector-release/.cache/tabular/lcbench"
REVISION = "995af6f66f6036c038191cd9ee7e7ce844440922"
EXPECTED = "fbbea3f237479c1ca59c6814230a34f65ce1697d25b2ba6e520fe5f6c6312f98"

def digest(path):
    with path.open("rb") as src:
        return file_digest(src,"sha256").hexdigest()

if __name__ == "__main__":
    FOLDER.mkdir(parents=True,exist_ok=True)
    target=FOLDER/"objectives_evaluations.npy"
    if target.is_file() and digest(target)==EXPECTED:
        print("Frozen LCBench data verified.")
    else:
        url=f"https://huggingface.co/datasets/synetune/blackbox-repository/resolve/{REVISION}/lcbench/{target.name}"
        with NamedTemporaryFile(dir=FOLDER,delete=False,suffix=".download") as f:
            partial=Path(f.name)
        try:
            with urlopen(url,timeout=90) as response, partial.open("wb") as out:
                copyfileobj(response,out)
            if digest(partial)!=EXPECTED:
                raise ValueError("LCBench checksum mismatch")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
