"""mmap.mmap over files the active filesystem holds."""

import errno
import io
import mmap
import os
import sys

import pytest

from monkeyfs import IsolatedFS, VirtualFS, patch, suspend

DATA = bytes(range(256)) * 300  # more than one page, and one lazy block


@pytest.fixture
def vfs(tmp_path):  # made first: pytest can't make it under patch()
    vfs = VirtualFS({})
    vfs.write("/x", DATA)
    vfs.write("/empty", b"")
    with patch(vfs):
        yield vfs


def _map(path="/x", length=0, mode="rb", **kwargs):
    kwargs.setdefault("access", mmap.ACCESS_READ)
    with open(path, mode) as f:
        return mmap.mmap(f.fileno(), length, **kwargs)


def test_a_mapping_outlives_the_file_object(vfs):
    with _map() as mapped:
        assert len(mapped) == mapped.size() == len(DATA)
        assert mapped[:] == DATA
        assert mapped.find(b"\xff\x00") == 255
        assert mapped.read(3) == DATA[:3]


def test_part_of_a_file(vfs):
    step = mmap.ALLOCATIONGRANULARITY
    with _map(length=10) as mapped:
        assert mapped[:] == DATA[:10]
        assert mapped.size() == len(DATA)
    with _map(offset=step) as mapped:
        assert mapped[:] == DATA[step:]


def test_a_large_file_is_read_in_pieces(vfs, monkeypatch):
    from monkeyfs.patching import mapping

    monkeypatch.setattr(mapping, "_CHUNK", 1000)
    with _map() as mapped:
        assert mapped[:] == DATA


@pytest.mark.parametrize(
    "path, length, options, error",
    [
        ("/empty", 0, {}, ValueError),
        ("/x", len(DATA) + 1, {}, ValueError),
        ("/x", -1, {}, OverflowError),
        ("/x", 0, {"offset": 1}, OSError),
        ("/x", 0, {"offset": 1 << 30}, ValueError),
        ("/x", 0, {"nonsense": 1}, TypeError),
    ],
)
def test_the_real_one_would_refuse_these_too(
    vfs, tmp_path, path, length, options, error
):
    with pytest.raises(error):
        _map(path, length, **options)
    with suspend():
        (tmp_path / "f").write_bytes(vfs.read(path))
        fd = os.open(tmp_path / "f", os.O_RDONLY)
    try:
        with pytest.raises(error):
            mmap.mmap(fd, length, access=mmap.ACCESS_READ, **options)
    finally:
        os.close(fd)


def test_a_read_only_mapping_stays_as_it_is(vfs):
    with _map() as mapped:
        for change in (
            lambda: mapped.__setitem__(0, 1),
            lambda: mapped.write(b"x"),
            lambda: mapped.write_byte(1),
            lambda: mapped.move(0, 1, 1),
            lambda: mapped.resize(1),
        ):
            with pytest.raises(TypeError):
                change()
        assert mapped[:] == DATA


@pytest.mark.skipif(sys.version_info < (3, 12), reason="needs PEP 688")
def test_a_view_of_a_read_only_mapping_is_read_only(vfs):
    mapped = _map()
    view = memoryview(mapped)
    assert view.readonly
    with pytest.raises(TypeError):
        view[0] = 1
    with pytest.raises(TypeError):
        io.BytesIO(b"abc").readinto(mapped)
    part = view[5:10]
    with pytest.raises(BufferError):
        mapped.close()  # as for a real one with a view of it
    part.release()
    view.release()
    mapped.close()


def test_a_private_mapping_changes_only_itself(vfs):
    with _map(access=mmap.ACCESS_COPY) as mapped:
        mapped[0:3] = b"abc"
        assert mapped[:4] == b"abc" + DATA[3:4]
        assert not memoryview(mapped).readonly
    assert vfs.read("/x") == DATA


def test_a_mapping_that_would_write_the_file_is_refused(vfs):
    with open("/x", "r+b") as f:
        for options in ({}, {"access": mmap.ACCESS_WRITE}):
            with pytest.raises(PermissionError) as caught:
                mmap.mmap(f.fileno(), 0, **options)
            assert caught.value.errno == errno.EACCES
    assert vfs.read("/x") == DATA


@pytest.mark.skipif(sys.platform == "win32", reason="no prot or flags")
def test_unix_spellings(vfs):
    with open("/x", "rb") as f:
        with mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ) as mapped:
            assert mapped[:] == DATA
        with mmap.mmap(f.fileno(), 0, mmap.MAP_PRIVATE) as mapped:
            mapped[0] = 9
        with mmap.mmap(f.fileno(), 0, mmap.MAP_SHARED, mmap.PROT_READ) as mapped:
            with pytest.raises(TypeError):
                mapped[0] = 9
        with pytest.raises(TypeError):
            mmap.mmap(f.fileno(), 0, mmap.MAP_SHARED, flags=mmap.MAP_SHARED)


def test_what_was_written_and_not_saved_is_seen(vfs):
    with open("/new", "w+b") as f:
        f.write(b"unsaved")
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            assert mapped[:] == b"unsaved"
    fd = os.open("/y", os.O_RDWR | os.O_CREAT)
    os.write(fd, b"raw")
    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as mapped:
        assert mapped[:] == b"raw"
    os.close(fd)


def test_a_file_open_only_to_write_is_not_mapped(vfs):
    with open("/x", "ab") as f:
        with pytest.raises(PermissionError):
            mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    fd = os.open("/x", os.O_WRONLY)
    with pytest.raises(PermissionError):
        mmap.mmap(fd, 0, access=mmap.ACCESS_READ)
    os.close(fd)


def test_real_files_and_anonymous_memory_are_untouched(tmp_path):
    (tmp_path / "x").write_bytes(DATA)
    with patch(IsolatedFS(str(tmp_path))):
        with open("/x", "r+b") as f, mmap.mmap(f.fileno(), 0) as mapped:
            mapped[0:3] = b"abc"
            mapped.flush()
    assert (tmp_path / "x").read_bytes() == b"abc" + DATA[3:]
    with mmap.mmap(-1, 10) as memory:
        memory.write(b"hi")
        assert memory[:2] == b"hi"
    with open(tmp_path / "x", "rb") as f:
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            assert mapped[:3] == b"abc"


def test_it_is_still_a_type(vfs):
    from monkeyfs.patching.mapping import _real

    class Mine(mmap.mmap):
        pass

    real = _real(-1, 5)
    with _map() as copy:
        assert isinstance(copy, mmap.mmap) and isinstance(copy, _real)
        assert isinstance(real, mmap.mmap)
        assert not isinstance(real, Mine) and not isinstance(copy, Mine)
        assert not isinstance(b"", mmap.mmap)
        assert issubclass(_real, mmap.mmap) and not issubclass(bytes, mmap.mmap)
    with open("/x", "rb") as f:
        with Mine(f.fileno(), 0, access=mmap.ACCESS_READ) as mine:
            assert isinstance(mine, Mine) and mine[:] == DATA
    with Mine(-1, 5) as mine:
        mine[0] = 1
        assert isinstance(mine, Mine) and mine.size
