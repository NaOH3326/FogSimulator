"""Session workspace upload: safe archive extraction and atomic replacement."""

from __future__ import annotations

import io
import os
import shutil
import stat
import tarfile
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

from .validation import ValidationError

DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_EXTRACTED_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_FILES = 2000
MAX_PATH_DEPTH = 32

ARCHIVE_SUFFIXES = (
    ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".tar", ".zip",
)

_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


@dataclass
class WorkspaceInfo:
    root: Path
    files: int
    bytes: int
    kind: str

    def to_dict(self) -> Dict[str, object]:
        return {"files": self.files, "bytes": self.bytes, "kind": self.kind}


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, "") or default)
    except Exception:
        return default
    return value if value > 0 else default


def max_upload_bytes() -> int:
    return _env_int("FOGSIM_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES)


def max_extracted_bytes() -> int:
    return _env_int("FOGSIM_MAX_EXTRACTED_BYTES", DEFAULT_MAX_EXTRACTED_BYTES)


def max_files() -> int:
    return _env_int("FOGSIM_MAX_WORKSPACE_FILES", DEFAULT_MAX_FILES)


def _lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _archive_kind(filename: str) -> Optional[str]:
    lower = filename.lower()
    if lower.endswith(".zip"):
        return "zip"
    for suffix in ARCHIVE_SUFFIXES:
        if lower.endswith(suffix):
            return "tar"
    return None


def _safe_relpath(name: str, max_depth: int = MAX_PATH_DEPTH) -> Optional[Path]:
    """Normalize an archive member path, rejecting traversal and absolutes."""
    if not isinstance(name, str) or "\x00" in name:
        raise ValidationError(["archive contains an invalid path"])
    if "\\" in name:
        raise ValidationError([f"archive path contains backslash: {name!r}"])
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        raise ValidationError([f"archive contains an absolute path: {name!r}"])
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValidationError([f"archive contains a traversal path: {name!r}"])
    if not parts:
        return None
    if len(parts) > max_depth:
        raise ValidationError([f"archive path is too deep: {name!r}"])
    return Path(*parts)


def _clean_mode(mode: Optional[int], is_dir: bool) -> int:
    if is_dir:
        return 0o755
    if mode is None:
        return 0o644
    mode = int(mode) & 0o777
    if mode == 0:
        mode = 0o644
    # Keep user read/write so the compiler and build tools can work on files.
    return (mode | 0o600) & 0o777


def _ensure_dir(root: Path, rel: Path) -> None:
    target = root / rel
    if target.exists() and not target.is_dir():
        raise ValidationError([f"archive path conflicts with a file: {rel.as_posix()}"])
    try:
        target.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        raise ValidationError([f"archive path conflicts with a file: {rel.as_posix()}"])
    os.chmod(target, 0o755)


def _prepare_file(root: Path, rel: Path) -> Path:
    parent = root / rel.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        raise ValidationError([f"archive path conflicts with a file: {rel.as_posix()}"])
    target = root / rel
    if target.exists() or target.is_symlink():
        raise ValidationError([f"archive contains duplicate path: {rel.as_posix()}"])
    return target


def _extract_zip(data: bytes, root: Path,
                 max_bytes: int, max_count: int) -> Tuple[int, int]:
    files = 0
    total = 0
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ValidationError([f"invalid zip archive: {exc}"])
    with zf:
        infos = zf.infolist()
        if len(infos) > max_count * 2 + 100:
            raise ValidationError(["archive contains too many entries"])
        for info in infos:
            if info.flag_bits & 0x1:
                raise ValidationError(["encrypted archives are not supported"])
            rel = _safe_relpath(info.filename)
            if rel is None:
                continue
            attr_mode = (info.external_attr >> 16) & 0xFFFF
            if attr_mode and stat.S_ISLNK(attr_mode):
                raise ValidationError([f"archive contains a symlink: {rel.as_posix()}"])
            fmt = stat.S_IFMT(attr_mode) if attr_mode else 0
            if attr_mode and fmt not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ValidationError([f"archive contains an unsupported entry: {rel.as_posix()}"])
            if info.is_dir() or fmt == stat.S_IFDIR:
                _ensure_dir(root, rel)
                continue
            if files >= max_count:
                raise ValidationError(["archive contains too many files"])
            if info.file_size < 0 or info.file_size > max_bytes - total:
                raise ValidationError(["archive expands beyond the size limit"])
            target = _prepare_file(root, rel)
            written = 0
            try:
                with zf.open(info, "r") as src, open(target, "xb") as dst:
                    while True:
                        chunk = src.read(64 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        total += len(chunk)
                        if written > info.file_size or total > max_bytes:
                            raise ValidationError(["archive expands beyond the size limit"])
                        dst.write(chunk)
            except ValidationError:
                try:
                    target.unlink()
                except OSError:
                    pass
                raise
            except (zipfile.BadZipFile, RuntimeError, OSError, EOFError) as exc:
                try:
                    target.unlink()
                except OSError:
                    pass
                raise ValidationError([f"failed to extract zip entry {rel.as_posix()}: {exc}"])
            os.chmod(target, _clean_mode(attr_mode, False))
            files += 1
    return files, total


def _extract_tar(data: bytes, root: Path,
                 max_bytes: int, max_count: int) -> Tuple[int, int]:
    files = 0
    total = 0
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except (tarfile.TarError, OSError, EOFError, ValueError) as exc:
        raise ValidationError([f"invalid tar archive: {exc}"])
    with tf:
        count = 0
        for member in tf:
            count += 1
            if count > max_count * 2 + 100:
                raise ValidationError(["archive contains too many entries"])
            rel = _safe_relpath(member.name)
            if rel is None:
                continue
            if member.issym() or member.islnk():
                raise ValidationError([f"archive contains a link: {rel.as_posix()}"])
            if not (member.isdir() or member.isreg()):
                raise ValidationError([f"archive contains an unsupported entry: {rel.as_posix()}"])
            if member.isdir():
                _ensure_dir(root, rel)
                continue
            if files >= max_count:
                raise ValidationError(["archive contains too many files"])
            if member.size < 0 or member.size > max_bytes - total:
                raise ValidationError(["archive expands beyond the size limit"])
            target = _prepare_file(root, rel)
            src = tf.extractfile(member)
            if src is None:
                raise ValidationError([f"cannot read archive entry: {rel.as_posix()}"])
            written = 0
            try:
                with src, open(target, "xb") as dst:
                    while True:
                        chunk = src.read(64 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        total += len(chunk)
                        if written > member.size or total > max_bytes:
                            raise ValidationError(["archive expands beyond the size limit"])
                        dst.write(chunk)
            except ValidationError:
                try:
                    target.unlink()
                except OSError:
                    pass
                raise
            except (tarfile.TarError, OSError, EOFError) as exc:
                try:
                    target.unlink()
                except OSError:
                    pass
                raise ValidationError([f"failed to extract tar entry {rel.as_posix()}: {exc}"])
            os.chmod(target, _clean_mode(member.mode, False))
            files += 1
    return files, total


def _extract_single(data: bytes, root: Path, filename: str) -> Tuple[int, int]:
    base = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not base or base in (".", "..") or "\x00" in base:
        raise ValidationError(["invalid upload filename"])
    target = root / base
    with open(target, "xb") as fh:
        fh.write(data)
    os.chmod(target, 0o644)
    return 1, len(data)


def extract_upload(data: bytes, filename: str, dest: Path) -> Tuple[int, int, str]:
    """Extract uploaded bytes into an empty directory; returns (files, bytes, kind)."""
    if not isinstance(data, (bytes, bytearray)):
        raise ValidationError(["upload body must be bytes"])
    data = bytes(data)
    if len(data) > max_upload_bytes():
        raise ValidationError([f"upload exceeds {max_upload_bytes()} byte limit"])
    if not isinstance(filename, str) or not filename.strip():
        raise ValidationError(["upload filename is required"])
    kind = _archive_kind(filename)
    max_bytes = max_extracted_bytes()
    max_count = max_files()
    if kind == "zip":
        files, total = _extract_zip(data, dest, max_bytes, max_count)
    elif kind == "tar":
        files, total = _extract_tar(data, dest, max_bytes, max_count)
    else:
        kind = "file"
        files, total = _extract_single(data, dest, filename)
    if files <= 0:
        raise ValidationError(["archive contains no files"])
    return files, total, kind


def upload_workspace(session_dir: Path, data: bytes, filename: str) -> WorkspaceInfo:
    """Safely extract an upload and atomically replace ``session_dir/workspace``."""
    session_dir = Path(session_dir)
    if not session_dir.is_dir():
        raise ValidationError(["session directory is missing"])
    lock = _lock_for(session_dir)
    with lock:
        tmp = Path(tempfile.mkdtemp(prefix=".workspace-new-", dir=str(session_dir)))
        backup: Optional[Path] = None
        workspace = session_dir / "workspace"
        try:
            files, total, kind = extract_upload(data, filename, tmp)
            if workspace.exists() or workspace.is_symlink():
                backup = Path(tempfile.mkdtemp(prefix=".workspace-old-", dir=str(session_dir)))
                backup.rmdir()
                os.replace(workspace, backup)
            try:
                os.replace(tmp, workspace)
            except Exception:
                if backup is not None and backup.exists() and not workspace.exists():
                    os.replace(backup, workspace)
                    backup = None
                raise
            if backup is not None:
                shutil.rmtree(backup, ignore_errors=True)
                backup = None
            return WorkspaceInfo(root=workspace, files=files, bytes=total, kind=kind)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
            if backup is not None and backup.exists():
                if not workspace.exists():
                    try:
                        os.replace(backup, workspace)
                    except OSError:
                        shutil.rmtree(backup, ignore_errors=True)
                else:
                    shutil.rmtree(backup, ignore_errors=True)

