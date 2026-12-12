"""Prepare and validate the unmodified DeepMind Alchemy distribution."""
from __future__ import annotations

import hashlib
import importlib.metadata as meta
from pathlib import Path
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

REV = "68a26254b5c0f15e84fa0c15d66bf0c626ede8e0"
RELEASE = "dm_alchemy-" + REV
URL = "https://codeload.github.com/google-deepmind/dm_alchemy/zip/" + REV
ZIP_SHA256 = "857890acdcd6425311d1d1afc1fc298428ecc2a0d4543782f7dc75e390036c6a"
TREE_SHA256 = "39ed89f4c25c3b271356a1272e7f171b4617d6f5b76e8b8a83bb0d6399d83ce1"
BINDINGS_SHA256 = "3c4e7ef34d6013231bb41edb97a42abdcdbc6ad4725185ce574ea00601c92ad2"
DATA = "chemistries/perceptual_mapping_randomized_with_random_bottleneck/chemistries"
DATA_SHA256 = "7a9e4fbfb2328810e557a7f00bac757664b0e8ae0d9cb7e0a44d2c42547500c9"
EVENTS_URL = "https://storage.googleapis.com/dm-alchemy/agent_events.tar.gz"
EVENTS_SHA256 = "86bbafce4b996cbbe3325395cfa65e7c91ebfada7f0f945e696a385dc4e349a5"
LOCK = Path(__file__).with_name("requirements.txt")


def sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def supplemental_events(archive: Path, name: str) -> bytes:
    """Read one member of the official tutorial's separate event bundle, in memory."""
    if archive is None:
        raise ValueError("This replay requires --events-archive downloaded from " + EVENTS_URL)
    if sha(archive) != EVENTS_SHA256:
        raise ValueError("Unexpected agent_events archive SHA-256")
    with tarfile.open(archive, mode="r:gz") as files:
        with files.extractfile("agent_events/" + name) as member:
            return member.read()


def check_dependencies() -> None:
    if sys.version_info[:2] != (3, 11) or sys.implementation.name != "cpython":
        raise ValueError("Use CPython 3.11 and an isolated environment per README.md")
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        spec, _, marker = line.partition(";")
        if marker and sys.platform != "win32":  # pywin32
            continue
        name, expected = spec.split("==")
        try:
            current = meta.version(name)
        except meta.PackageNotFoundError:
            current = "missing"
        if current != expected:
            raise ValueError(f"Need {spec}, found {current}. Install requirements.txt in a clean venv.")


def _digest(root: Path, files: list[Path]) -> str:
    digest = hashlib.sha256()
    for f in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        digest.update(f"{f.relative_to(root).as_posix()} {sha(f)}\n".encode())
    return digest.hexdigest()


def validate(root: Path) -> None:
    if not root.is_dir():
        raise FileNotFoundError(f"Missing {RELEASE}. Run prepare first.")
    if root.is_symlink():
        raise ValueError("Refusing a symlinked source tree")
    bindings, source = [], []
    for f in root.rglob("*"):
        if f.is_symlink():
            raise ValueError("Unexpected symlink in the source tree")
        if f.is_file():
            (bindings if f.name.endswith("_pb2.py") else source).append(f)
    if _digest(root, source) != TREE_SHA256 or _digest(root, bindings) != BINDINGS_SHA256:
        raise ValueError("Source tree or generated protobufs changed. Prepare a fresh cache.")
    if sha(root / "dm_alchemy" / DATA) != DATA_SHA256:
        raise ValueError("Official evaluation data mismatch")


def prepare(cache: Path, archive: Path | None) -> Path:
    """The only operation that may fetch anything, and only on a cache miss."""
    cache.mkdir(parents=True, exist_ok=True)
    root = cache / RELEASE
    if root.exists():
        validate(root)
        return root
    import grpc_tools
    from grpc_tools import protoc

    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        target = Path(scratch).resolve()
        if archive is None:
            archive = target / "source.zip"
            with urllib.request.urlopen(URL, timeout=120) as response:
                archive.write_bytes(response.read())
        if sha(archive) != ZIP_SHA256:
            raise ValueError("Unexpected upstream archive SHA-256")
        stage = target / RELEASE
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                if not (target / name).resolve().is_relative_to(stage):
                    raise ValueError("Invalid release archive path")
            z.extractall(target)
        includes = Path(grpc_tools.__file__).parent / "_proto"
        protos = sorted((stage / "dm_alchemy").rglob("*.proto"))
        if protoc.main(["protoc", "-I" + str(stage), "-I" + str(includes),
                        "--python_out=" + str(stage), *map(str, protos)]):
            raise RuntimeError("Upstream protobuf compilation failed")
        validate(stage)
        stage.rename(root)
    return root


def activate(cache: Path) -> None:
    root = (cache / RELEASE).resolve()
    validate(cache / RELEASE)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    import dm_alchemy
    if Path(dm_alchemy.__file__).resolve() != root / "dm_alchemy" / "__init__.py":
        raise ValueError("A different dm_alchemy installation was imported")
