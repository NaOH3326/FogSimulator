from __future__ import annotations

import io
import stat
import tarfile
import zipfile
from pathlib import Path

import pytest

from portal.validation import ValidationError
from portal.workspace import upload_workspace


def _zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            info.external_attr = (mode & 0xFFFF) << 16
            zf.writestr(info, data)
    return buf.getvalue()


def _tar_bytes(entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tf.addfile(info)
            elif kind == "sym":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o755 if data.startswith(b"#!") else 0o644
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_upload_single_file_and_full_overwrite(tmp_path):
    sdir = tmp_path / "session"
    sdir.mkdir()
    info = upload_workspace(sdir, b"int main(void){return 0;}\n", "main.c")
    assert info.files == 1 and info.kind == "file"
    assert (sdir / "workspace" / "main.c").read_text() == "int main(void){return 0;}\n"
    assert not list(sdir.glob(".workspace-*"))

    info2 = upload_workspace(sdir, b"print(1)\n", "app.py")
    assert info2.files == 1
    ws = sdir / "workspace"
    assert (ws / "app.py").is_file()
    assert not (ws / "main.c").exists()  # uploads replace, never merge

    # A path-looking multipart filename is reduced to its basename.
    upload_workspace(sdir, b"x", "../../evil.c")
    assert (ws / "evil.c").is_file()
    assert not (tmp_path / "evil.c").exists()


def test_upload_zip_and_tar_preserve_tree_and_modes(tmp_path):
    sdir = tmp_path / "session"
    sdir.mkdir()
    zdata = _zip_bytes([
        ("main.c", b"int main(void){return 0;}\n", stat.S_IFREG | 0o644),
        ("include/a.h", b"#define A 1\n", stat.S_IFREG | 0o644),
        ("build.sh", b"#!/bin/sh\necho hi\n", stat.S_IFREG | 0o755),
    ])
    info = upload_workspace(sdir, zdata, "code.zip")
    assert info.files == 3 and info.kind == "zip"
    ws = sdir / "workspace"
    assert (ws / "main.c").is_file()
    assert (ws / "include" / "a.h").read_text() == "#define A 1\n"
    assert (ws / "build.sh").stat().st_mode & 0o111

    tdata = _tar_bytes([
        ("proj", b"", "dir"),
        ("proj/app.py", b"print('ok')\n", "file"),
    ])
    # Replace the zip workspace with a tar archive.
    info2 = upload_workspace(sdir, tdata, "code.tar.gz")
    assert info2.files == 1 and info2.kind == "tar"
    assert (ws / "proj" / "app.py").is_file()
    assert not (ws / "main.c").exists()
    assert not list(sdir.glob(".workspace-*"))


@pytest.mark.parametrize("name", ["../evil.c", "/etc/evil", "a/../../evil", "a\\b.c"])
def test_upload_rejects_traversal_and_bad_paths(tmp_path, name):
    sdir = tmp_path / "session"
    sdir.mkdir()
    upload_workspace(sdir, b"old", "old.c")
    zdata = _zip_bytes([(name, b"bad", stat.S_IFREG | 0o644)])
    with pytest.raises(ValidationError):
        upload_workspace(sdir, zdata, "bad.zip")
    assert (sdir / "workspace" / "old.c").read_text() == "old"
    assert not (tmp_path / "evil.c").exists()


def test_upload_rejects_symlinks_and_special_entries(tmp_path):
    sdir = tmp_path / "session"
    sdir.mkdir()
    zdata = _zip_bytes([("link", b"/etc/passwd", stat.S_IFLNK | 0o777)])
    with pytest.raises(ValidationError):
        upload_workspace(sdir, zdata, "bad.zip")
    tdata = _tar_bytes([("link", b"", "sym")])
    with pytest.raises(ValidationError):
        upload_workspace(sdir, tdata, "bad.tar.gz")


def test_upload_rejects_invalid_archives_empty_and_duplicates(tmp_path):
    sdir = tmp_path / "session"
    sdir.mkdir()
    with pytest.raises(ValidationError):
        upload_workspace(sdir, b"not a zip", "bad.zip")
    with pytest.raises(ValidationError):
        upload_workspace(sdir, b"", "empty.tar")
    dup = _zip_bytes([
        ("a.c", b"1", stat.S_IFREG | 0o644),
        ("a.c", b"2", stat.S_IFREG | 0o644),
    ])
    with pytest.raises(ValidationError):
        upload_workspace(sdir, dup, "dup.zip")


def test_upload_size_and_file_count_limits(tmp_path, monkeypatch):
    sdir = tmp_path / "session"
    sdir.mkdir()
    monkeypatch.setenv("FOGSIM_MAX_UPLOAD_BYTES", "64")
    with pytest.raises(ValidationError):
        upload_workspace(sdir, b"x" * 65, "big.c")
    monkeypatch.setenv("FOGSIM_MAX_UPLOAD_BYTES", "10000")
    monkeypatch.setenv("FOGSIM_MAX_EXTRACTED_BYTES", "10")
    zdata = _zip_bytes([("a.c", b"0123456789x", stat.S_IFREG | 0o644)])
    with pytest.raises(ValidationError):
        upload_workspace(sdir, zdata, "big.zip")
    monkeypatch.setenv("FOGSIM_MAX_EXTRACTED_BYTES", "10000")
    monkeypatch.setenv("FOGSIM_MAX_WORKSPACE_FILES", "1")
    two = _zip_bytes([
        ("a.c", b"1", stat.S_IFREG | 0o644),
        ("b.c", b"2", stat.S_IFREG | 0o644),
    ])
    with pytest.raises(ValidationError):
        upload_workspace(sdir, two, "two.zip")
