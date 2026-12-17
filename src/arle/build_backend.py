"""Zero-dependency PEP 517 build backend for ARLE.

The repository ships this small standard-library-only backend so that
`pip install -e .` works offline without downloading setuptools or another
build dependency.
"""
from __future__ import annotations

import base64
import hashlib
import io
import tarfile
import tomllib
import zipfile
from pathlib import Path

NAME = "arle"
VERSION = "0.1.0"
DIST_INFO = f"{NAME}-{VERSION}.dist-info"
WHEEL_NAME = f"{NAME}-{VERSION}-py3-none-any.whl"
SDIST_NAME = f"{NAME}-{VERSION}.tar.gz"
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _project_metadata() -> str:
    """Derive core metadata, including optional extras, from pyproject.toml."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    lines = [
        "Metadata-Version: 2.1",
        f"Name: {project['name']}",
        f"Version: {project['version']}",
        f"Summary: {project['description']}",
        f"Requires-Python: {project['requires-python']}",
    ]
    for requirement in project.get("dependencies", []):
        lines.append(f"Requires-Dist: {requirement}")
    for extra, requirements in project.get("optional-dependencies", {}).items():
        lines.append(f"Provides-Extra: {extra}")
        for requirement in requirements:
            lines.append(f'Requires-Dist: {requirement}; extra == "{extra}"')
    return "\n".join(lines) + "\n"


METADATA = _project_metadata()

WHEEL_METADATA = "\n".join([
    "Wheel-Version: 1.0",
    "Generator: arle-build-backend",
    "Root-Is-Purelib: true",
    "Tag: py3-none-any",
]) + "\n"

ENTRY_POINTS = "\n".join([
    "[console_scripts]",
    "arle = arle.cli:main",
]) + "\n"


def _dist_info_payloads() -> dict[str, bytes]:
    return {
        f"{DIST_INFO}/METADATA": METADATA.encode("utf-8"),
        f"{DIST_INFO}/WHEEL": WHEEL_METADATA.encode("utf-8"),
        f"{DIST_INFO}/entry_points.txt": ENTRY_POINTS.encode("utf-8"),
    }


def _record_line(path: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
    return f"{path},sha256={digest.decode('ascii')},{len(data)}"


def _write_wheel(wheel_directory: str, files: dict[str, bytes]) -> str:
    record_path = f"{DIST_INFO}/RECORD"
    lines = [_record_line(name, files[name]) for name in sorted(files)]
    lines.append(f"{record_path},,")
    payloads = dict(files)
    payloads[record_path] = ("\n".join(lines) + "\n").encode("utf-8")
    target = Path(wheel_directory) / WHEEL_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(payloads):
            archive.writestr(name, payloads[name])
    return WHEEL_NAME


def _package_files() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted((SRC / "arle").rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix in {".pyc", ".pyo"}:
            continue
        files[path.relative_to(SRC).as_posix()] = path.read_bytes()
    return files


def get_requires_for_build_wheel(config_settings=None) -> list[str]:
    return []


def get_requires_for_build_editable(config_settings=None) -> list[str]:
    return []


def get_requires_for_build_sdist(config_settings=None) -> list[str]:
    return []


def prepare_metadata_for_build_wheel(metadata_directory: str, config_settings=None) -> str:
    target = Path(metadata_directory) / DIST_INFO
    target.mkdir(parents=True, exist_ok=True)
    for name, data in _dist_info_payloads().items():
        (target / name.split("/", 1)[1]).write_bytes(data)
    return DIST_INFO


def prepare_metadata_for_build_editable(metadata_directory: str, config_settings=None) -> str:
    return prepare_metadata_for_build_wheel(metadata_directory, config_settings)


def build_wheel(wheel_directory: str, config_settings=None, metadata_directory=None) -> str:
    files = _package_files()
    files.update(_dist_info_payloads())
    return _write_wheel(wheel_directory, files)


def build_editable(wheel_directory: str, config_settings=None, metadata_directory=None) -> str:
    files = _dist_info_payloads()
    pth_name = f"__editable__.{NAME}-{VERSION}.pth"
    files[pth_name] = (str(SRC.resolve()) + "\n").encode("utf-8")
    return _write_wheel(wheel_directory, files)


def build_sdist(sdist_directory: str, config_settings=None) -> str:
    target = Path(sdist_directory) / SDIST_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    root = f"{NAME}-{VERSION}"
    with tarfile.open(target, "w:gz") as archive:
        def add_bytes(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))

        add_bytes(f"{root}/PKG-INFO", METADATA.encode("utf-8"))
        add_bytes(f"{root}/pyproject.toml", (ROOT / "pyproject.toml").read_bytes())
        for path in sorted((SRC / "arle").rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.suffix in {".pyc", ".pyo"}:
                continue
            add_bytes(f"{root}/src/{path.relative_to(SRC).as_posix()}", path.read_bytes())
    return SDIST_NAME
