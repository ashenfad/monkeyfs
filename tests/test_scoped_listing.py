"""Contract for the optional mapping hook used by subtree listings."""

import json

import pytest

from monkeyfs import VirtualFS, current_fs, patch


class Counted(dict):
    def __init__(self, data):
        super().__init__(data)
        self.scans = 0
        self.fetched = []
        self.selected = []
        self.queries = []

    def keys(self):
        self.scans += 1
        return super().keys()

    def get(self, key, default=None):
        self.fetched.append(key)
        return super().get(key, default)

    def get_many(self, *keys):
        self.fetched.extend(keys)
        return {k: self[k] for k in keys if k in self}


class Scoped(Counted):
    def keys_with_prefix(self, *prefixes):
        # Simulate a backend returning a lazy stream, recording its output.
        self.queries.append(prefixes)
        for key in self:
            if key.startswith(prefixes):
                self.selected.append(key)
                yield key


def fixture_data(n):
    data = {}
    fs = VirtualFS(data)
    fs.makedirs("/src/empty")
    fs.write_many({"/src/a.py": b"abc", "/src/implicit/z": b"x", "/src-old/a": b"no"})
    fs.write_many({f"/other/{i}": b"other" for i in range(n)})
    return data


@pytest.mark.parametrize("size", [0, 1000])
@pytest.mark.parametrize("mapping", [Scoped, Counted])
def test_one_subtree_then_wider(mapping, size):
    state = mapping(fixture_data(size))
    fs = VirtualFS(state)
    assert fs.list("/src") == ["a.py", "empty", "implicit"]
    assert state.scans == (0 if mapping is Scoped else 1)
    assert fs.metadata_key("/src/a.py") not in state.fetched
    assert fs.list("/src", recursive=True) == [
        "a.py",
        "empty",
        "implicit",
        "implicit/z",
    ]
    fs.chdir("/src")
    assert [(i.path, i.is_dir, i.size) for i in fs.list_detailed(".", True)] == [
        ("a.py", False, 3),
        ("empty", True, 0),
        ("implicit", True, 0),
        ("implicit/z", False, 1),
    ]
    assert fs.list("implicit") == ["z"]
    assert fs.list("empty") == []
    assert fs.glob("*.py") == ["a.py"]
    assert state.scans == (0 if mapping is Scoped else 6)
    for key in state.fetched + state.selected:
        if key == fs.METADATA_KEY:
            continue
        path = (
            fs.path_for_metadata_key(key)
            if fs.is_metadata_key(key)
            else fs._decode_path(key)
        )
        assert path == "src" or path.startswith("src/")
    assert "src-old/a" in fs.list("/", recursive=True)
    if size:
        assert len(fs.list("/other")) == size


@pytest.mark.parametrize("dirname", ["a", "ab", "abc", "abcd", "abcde", "🔥", "中文"])
def test_base32_boundaries(dirname):
    state = Scoped({})
    fs = VirtualFS(state)
    fs.makedirs(dirname)
    children = ["1", "a", "é", "λ", "火", "🐢"]
    fs.write_many({f"{dirname}/{name}": b"ok" for name in children})
    fs.write(f"{dirname}-old/z", b"elsewhere")
    state.scans = 0
    fresh = VirtualFS(state)
    assert fresh.list(dirname) == sorted(children)
    assert len(state.selected) == 2 * len(children)
    assert state.scans == 0


def test_legacy_and_unindexed_files():
    data = {}
    fs = VirtualFS(data)
    data[fs._encode_path("a/b")] = b"plain"
    data[fs.METADATA_KEY] = json.dumps(
        {
            "a/empty": dict(size=0, created_at="then", modified_at="then", is_dir=True),
            "other/empty": dict(
                size=0, created_at="then", modified_at="then", is_dir=True
            ),
        }
    ).encode()
    state = Scoped(data)
    fs = VirtualFS(state)
    assert [(f.name, f.size, f.is_dir) for f in fs.list_detailed("/a")] == [
        ("b", 5, False),
        ("empty", 0, True),
    ]
    assert fs.list("/a/empty") == []
    with pytest.raises(FileNotFoundError):
        fs.list("/missing")
    with pytest.raises(NotADirectoryError):
        fs.list("/a/b")
    assert state.scans == 0


def test_mutations_and_invalidation():
    state = Scoped(fixture_data(5))
    fs = VirtualFS(state)
    assert fs.list("/src/implicit") == ["z"]
    fs.rename("/src/a.py", "/other/new")
    fs.remove("/src/implicit/z")
    fs.write("/src/b", b"next")
    assert fs.list("/src") == ["b", "empty"]
    assert "new" in fs.list("/other")
    fs.rename("/src", "/moved")
    with pytest.raises(FileNotFoundError):
        fs.list("/src")
    assert fs.list("/moved") == ["b", "empty"]
    VirtualFS(state).remove("/moved/b")
    fs.invalidate()
    assert fs.list("/moved") == ["empty"]


def test_cold_checks_and_creates_use_only_the_requested_subtree():
    state = Scoped(fixture_data(1000))
    fs = VirtualFS(state)
    fs.chdir("/src")
    assert not fs.isdir("a.py")
    assert fs.isdir("empty")
    assert not state.queries
    assert not fs.exists("new")
    fs.write("new", b"a")
    fs.write_many({"another": b"b"})
    assert len(state.queries) == 3
    assert not state.scans and not state.selected
    assert fs.isdir("implicit")  # Earlier misses did not populate a partial cache.
    assert state.selected == [fs._encode_path("implicit/z")]
    assert not state.scans


@pytest.mark.parametrize("name", ["a", "ab", "abc", "abcd", "abcde", "🐢", "中文"])
def test_implicit_directory_requires_a_descendant_blob(name):
    state = Scoped({})
    fs = VirtualFS(state)
    parent = f"/src/{name}"
    blob = fs._encode_path(parent + "/火")
    state[blob + "!"] = b"malformed"
    state[fs.metadata_key(parent + "/火")] = b"row only"
    state[fs._encode_path(parent + "er/child")] = b"sibling"
    assert not fs.isdir(parent)
    assert state.selected == [blob + "!"]
    state[blob] = b"ok"
    with pytest.raises(IsADirectoryError):
        fs.write(parent, b"overwrite")
    assert fs.read(parent + "/火") == b"ok"
    del state[blob]
    fs.invalidate()
    fs.write(parent, b"ok")
    assert fs.read(parent) == b"ok"
    assert not state.scans


def test_lazy_implicit_check_stops_under_suspension():
    class Lazy(Scoped):
        def keys_with_prefix(self, *prefixes):
            assert current_fs.get() is None
            yield from super().keys_with_prefix(*prefixes)
            pytest.fail("consumed the rest of the iterator")

    state = Lazy(fixture_data(0))
    fs = VirtualFS(state)
    with patch(fs):
        assert fs.isdir("/src/implicit")
        assert current_fs.get() is fs
    assert not state.scans


@pytest.mark.parametrize("mapping", [Scoped, Counted])
def test_batch_shares_one_directory_scan_and_keeps_validation_atomic(mapping):
    state = mapping(fixture_data(0))
    fs = VirtualFS(state)
    with pytest.raises(IsADirectoryError):
        fs.write_many({"/new": b"x", "/src/implicit": b"no"})
    assert not fs.exists("/new")  # failed batch leaves a warm directory cache
    assert fs.isdir("/src/implicit")
    assert state.scans == 1 and not state.queries
    fs.invalidate()
    fs.write_many({f"/new/{i}": b"x" for i in range(100)})
    assert state.scans == 2 and not state.queries
    assert fs.isdir("/new")


def test_overwriting_siblings_shares_implicit_parent_discovery():
    data = {}
    files = {f"/implicit/{i}": b"x" for i in range(100)}
    VirtualFS(data).write_many(files)
    state = Scoped(data)
    VirtualFS(state).write_many(files)
    assert state.scans == 1 and not state.queries


def test_relative_legacy_row_still_allows_implicit_detection():
    state = Scoped({})
    fs = VirtualFS(state)
    state[fs.METADATA_KEY] = json.dumps(
        {"a": dict(size=1, created_at="then", modified_at="then", is_dir=False)}
    ).encode()
    state[fs._encode_path("/work/a")] = b"x"
    state[fs._encode_path("/a/b")] = b"y"
    assert fs.isdir("/a")
    fs.chdir("/work")
    assert not fs.isdir("a")
    assert state.scans == 1 and not state.queries
