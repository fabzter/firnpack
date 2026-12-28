"""Keep repositories produced by published 1.0.x releases readable.

The fixture is a set of synthetic, two-commit repositories created by the
named installed releases, not by the engine under test.  It is unpacked into
pytest's temporary directory before any command touches it.
"""

import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from real_world_support import tree_files

ENGINE = Path(__file__).resolve().parents[1] / "firnpack.py"
FIXTURES = Path(__file__).with_name("upgrade-fixtures.json")


def _unpack_release(version, root):
    payload = json.loads(FIXTURES.read_text(encoding="utf-8"))
    assert payload["format"] == 1
    assert set(payload["releases"]) == {"1.0.0", "1.0.1", "1.0.2"}
    fixture = payload["releases"][version]
    archive = base64.b64decode(fixture["archive_base64"], validate=True)
    assert hashlib.sha256(archive).hexdigest() == fixture["archive_sha256"]
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        names = source.namelist()
        ordinary = {
            ".firn/config",
            ".firn/glacier.db",
            ".gitignore",
            "story.txt",
            "data.bin",
        }
        layers = {
            name
            for name in names
            if re.fullmatch(r"\.firn/layers/[0-9a-f]{40}\.firn", name)
        }
        assert len(layers) == 2 and len(names) == 7 and set(names) == ordinary | layers
        for name in names:
            destination = root.joinpath(*name.split("/"))
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read(name))


def _run(root, *args):
    result = subprocess.run(
        [sys.executable, str(ENGINE), *map(str, args), "--json"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, (
        args,
        result.returncode,
        result.stdout,
        result.stderr,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("version", ["1.0.0", "1.0.1", "1.0.2"])
def test_published_release_repository_remains_readable_and_writable(version, tmp_path):
    """Reject a current engine that loses old history, bytes, or write access."""
    root = tmp_path / "project"
    _unpack_release(version, root)

    verified = _run(root, "verify")
    assert verified["status"] == "ok" and verified["layers"] == 2
    commits = _run(root, "history")["commits"]
    assert [row["message"] for row in commits] == [
        "historical second",
        "historical first",
    ]
    assert commits[0]["parent"] == commits[1]["id"]
    assert commits[1]["parent"] is None

    first = tmp_path / "first"
    _run(root, "export", commits[1]["id"], "--to", first)
    assert tree_files(first) == {".gitignore": b"~$*\n", "story.txt": b"old release\n"}

    second = tmp_path / "second"
    _run(root, "export", commits[0]["id"], "--to", second)
    expected = {
        ".gitignore": b"~$*\n",
        "story.txt": b"old release\nsecond revision\n",
        "data.bin": b"\x00\x01\x02\xff",
    }
    assert tree_files(second) == expected

    (root / "new.txt").write_bytes(b"current release\n")
    assert _run(root, "commit", "-m", "current third")["status"] == "packed"
    verified = _run(root, "verify")
    assert verified["status"] == "ok" and verified["layers"] == 3
    after = _run(root, "history")["commits"]
    assert [row["message"] for row in after] == [
        "current third",
        "historical second",
        "historical first",
    ]
    assert after[0]["parent"] == commits[0]["id"]
    assert [row["id"] for row in after[1:]] == [row["id"] for row in commits]
    current = tmp_path / "current"
    _run(root, "export", "main", "--to", current)
    assert tree_files(current) == {**expected, "new.txt": b"current release\n"}
