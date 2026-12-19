"""Stored file digests and metadata-only batch lookups."""

import json
from hashlib import sha256

import pytest

from monkeyfs import MountFS, ReadOnlyFS, VirtualFS


def test_digest_tracks_complete_file_across_mutations():
    state = {}
    fs = VirtualFS(state)

    def check(path, content):
        meta = VirtualFS(state).stat(path)
        assert meta.size == len(content)
        assert meta.sha256 == sha256(content).hexdigest()

    fs.write("a", b"one")
    check("a", b"one")
    fs.write("a", b"two")
    check("a", b"two")
    fs.write("a", b"!", mode="a")
    check("a", b"two!")
    fs.truncate("a", 2)
    check("a", b"tw")
    fs.write_many({"a": b"\x00\xff", "empty": b""})
    check("empty", b"")
    check("a", b"\x00\xff")
    fs.makedirs("dir")
    fs.link("a", "dir/b")
    fs.utime("dir/b", (1, 2))
    fs.rename("dir", "new")
    check("new/b", b"\x00\xff")
    fs.replace("new/b", "empty")
    check("empty", b"\x00\xff")
    fs.remove("empty")
    assert VirtualFS(state).stat_many(["empty", "new/b"]) == {}


def test_only_requested_rows_are_batched_once():
    class RowsOnly(dict):
        def keys(self):
            pytest.fail("scanned state")

        def __getitem__(self, key):
            pytest.fail(f"read {key}")

        def get(self, key, default=None):
            assert key in (VirtualFS.CWD_KEY, VirtualFS.METADATA_KEY)
            return super().get(key, default)

        def get_many(self, *keys):
            calls.append(keys)
            return {k: dict.__getitem__(self, k) for k in keys if k in self}

    calls = []
    state = {}
    writer = VirtualFS(state, persist_cwd=True)
    writer.write("d/a", b"a")
    writer.write("unrelated", b"x")
    writer.chdir("/d")
    reader = VirtualFS(RowsOnly(state), persist_cwd=True)
    assert reader.stat_many([]) == {}
    result = reader.stat_many(iter(["a", "a", "/d/a", "missing", "/d"]))
    assert set(result) == {"a", "/d/a", "/d"}
    assert result["a"] == result["/d/a"] == writer.stat("a")
    assert result["/d"].is_dir and result["/d"].sha256 is None
    assert len(calls) == 1
    assert sorted(calls[0]) == sorted(
        writer.metadata_key(p) for p in ("a", "missing", "/d")
    )


@pytest.mark.parametrize("table", [False, True])
def test_legacy_metadata_is_upgraded_only_on_write(table):
    state = {}
    fs = VirtualFS(state)
    fs.write("old", b"original")
    key = fs.metadata_key("old")
    row = json.loads(state.pop(key))
    del row["sha256"]
    if table:
        state[fs.METADATA_KEY] = json.dumps({"old": row})
    else:
        state[key] = json.dumps(row)
    before = state.copy()
    fs = VirtualFS(state)
    assert fs.stat_many(["old"])["old"].sha256 is None
    assert fs.read("old") == b"original"
    assert state == before
    fs.link("old", "copy")
    assert fs.stat("copy").sha256 == sha256(b"original").hexdigest()
    fs.write("old", b"new")
    assert VirtualFS(state).stat("old").sha256 == sha256(b"new").hexdigest()


def test_stat_many_respects_mounts_and_read_only():
    base = VirtualFS({})
    base.write("a", b"base")
    base.write("mnt/b", b"hidden")
    overlay = VirtualFS({})
    overlay.write("b", b"mounted")
    fs = ReadOnlyFS(MountFS(base, {"/mnt": ReadOnlyFS(overlay)}))
    assert fs.stat_many(["a", "/mnt", "/mnt/b", "missing"]) == {
        "a": base.stat("a"),
        "/mnt/b": overlay.stat("b"),
    }
