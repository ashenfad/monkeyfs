"""Tests for low-level fd emulation (os.open, os.read, os.write, etc.)."""

import datetime
import errno
import gc
import io
import os
import sys
import tempfile
import threading

import pytest

from monkeyfs import MountFS, VirtualFS, patch


class TestRawFDOperations:
    def test_os_open_creates_file(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"hello")
            os.close(fd)
        assert vfs.read("/test.txt") == b"hello"

    def test_os_open_excl_raises_on_existing(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"exists")
        with patch(vfs):
            with pytest.raises(FileExistsError):
                os.open("/test.txt", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)

    def test_os_open_without_creat_raises_on_missing(self):
        vfs = VirtualFS({})
        with patch(vfs):
            with pytest.raises(FileNotFoundError):
                os.open("/nonexistent.txt", os.O_RDONLY)

    def test_os_read_write_roundtrip(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"data")
            os.lseek(fd, 0, os.SEEK_SET)
            assert os.read(fd, 100) == b"data"
            os.close(fd)

    def test_os_read_existing_file(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"existing content")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDONLY)
            data = os.read(fd, 100)
            assert data == b"existing content"
            os.close(fd)

    def test_os_open_trunc(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"old content")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_TRUNC, 0o600)
            os.write(fd, b"new")
            os.close(fd)
        assert vfs.read("/test.txt") == b"new"

    def test_os_open_append(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"start")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_WRONLY | os.O_APPEND)
            os.write(fd, b"end")
            os.close(fd)
        assert vfs.read("/test.txt") == b"startend"

    def test_os_lseek(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"abcdef")
            os.lseek(fd, 2, os.SEEK_SET)
            assert os.read(fd, 3) == b"cde"
            os.close(fd)

    def test_os_fstat(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"12345")
            st = os.fstat(fd)
            assert st.st_size == 5
            os.close(fd)

    def test_os_close_flushes_to_vfs(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"flushed")
            os.close(fd)
        assert vfs.read("/test.txt") == b"flushed"

    def test_os_close_rdonly_does_not_overwrite(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"original")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDONLY)
            os.read(fd, 100)
            os.close(fd)
        assert vfs.read("/test.txt") == b"original"

    def test_creates_parent_dirs(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/a/b/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"deep")
            os.close(fd)
        assert vfs.read("/a/b/test.txt") == b"deep"

    def test_write_then_unlink(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"temp")
            os.close(fd)
            os.unlink("/test.txt")
        assert not vfs.exists("/test.txt")


class TestFdopen:
    def test_fdopen_binary_write(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(b"via fdopen")
        assert vfs.read("/test.txt") == b"via fdopen"

    def test_fdopen_text_write(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("text via fdopen")
        assert vfs.read("/test.txt") == b"text via fdopen"

    def test_fdopen_binary_read(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"read me")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDONLY)
            with os.fdopen(fd, "rb") as f:
                assert f.read() == b"read me"

    def test_fdopen_text_read(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"read text")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDONLY)
            with os.fdopen(fd, "r") as f:
                assert f.read() == "read text"


class TestTempfileIntegration:
    def test_mkstemp(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd, path = tempfile.mkstemp()
            os.write(fd, b"temp data")
            os.close(fd)
            # Verify file exists in VFS
            normalized = path.lstrip("/")
            assert vfs.exists(path) or vfs.exists(normalized)

    def test_mkstemp_write_read_cycle(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd, path = tempfile.mkstemp()
            os.write(fd, b"cycle test")
            os.close(fd)
            # Read it back through VFS
            normalized = path.lstrip("/")
            content = vfs.read(path) if vfs.exists(path) else vfs.read(normalized)
            assert content == b"cycle test"

    def test_mkstemp_unlink(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd, path = tempfile.mkstemp()
            os.write(fd, b"delete me")
            os.close(fd)
            os.unlink(path)
            normalized = path.lstrip("/")
            assert not vfs.exists(path) and not vfs.exists(normalized)

    def test_named_temporary_file(self):
        vfs = VirtualFS({})
        with patch(vfs):
            with tempfile.NamedTemporaryFile(mode="w+b", delete=False) as f:
                f.write(b"ntf data")
                name = f.name
            normalized = name.lstrip("/")
            assert vfs.exists(name) or vfs.exists(normalized)

    def test_mkstemp_with_dir(self):
        vfs = VirtualFS({})
        vfs.makedirs("/mytemp")
        with patch(vfs):
            fd, path = tempfile.mkstemp(dir="/mytemp")
            os.write(fd, b"custom dir")
            os.close(fd)
            assert path.startswith("/mytemp")


class TestEdgeCases:
    def test_read_empty_returns_empty_bytes(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/empty.txt", os.O_RDWR | os.O_CREAT, 0o600)
            assert os.read(fd, 100) == b""
            os.close(fd)

    def test_write_to_rdonly_fd_raises(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"data")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDONLY)
            with pytest.raises(OSError):
                os.write(fd, b"nope")
            os.close(fd)

    def test_read_from_wronly_fd_raises(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"data")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_WRONLY)
            with pytest.raises(OSError):
                os.read(fd, 100)
            os.close(fd)

    def test_multiple_fds_open_simultaneously(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd1 = os.open("/a.txt", os.O_RDWR | os.O_CREAT, 0o600)
            fd2 = os.open("/b.txt", os.O_RDWR | os.O_CREAT, 0o600)
            fd3 = os.open("/c.txt", os.O_RDWR | os.O_CREAT, 0o600)
            assert fd1 != fd2 != fd3
            os.write(fd1, b"aaa")
            os.write(fd2, b"bbb")
            os.write(fd3, b"ccc")
            os.close(fd1)
            os.close(fd2)
            os.close(fd3)
        assert vfs.read("/a.txt") == b"aaa"
        assert vfs.read("/b.txt") == b"bbb"
        assert vfs.read("/c.txt") == b"ccc"

    def test_reopen_after_close(self):
        """Write, close, then reopen and read back."""
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"persisted")
            os.close(fd)
            # Reopen and read
            fd2 = os.open("/test.txt", os.O_RDONLY)
            assert os.read(fd2, 100) == b"persisted"
            os.close(fd2)

    def test_double_close_raises(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.close(fd)
            with pytest.raises(OSError):
                os.close(fd)

    def test_fstat_reflects_buffer_not_persisted(self):
        """fstat size should reflect current buffer, not last-persisted size."""
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"short")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR)
            # Buffer has "short" (5 bytes), write more without closing
            os.lseek(fd, 0, os.SEEK_END)
            os.write(fd, b" and longer")
            st = os.fstat(fd)
            assert st.st_size == len(b"short and longer")
            os.close(fd)

    def test_lseek_seek_end(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"abcdef")
            pos = os.lseek(fd, -2, os.SEEK_END)
            assert pos == 4
            assert os.read(fd, 10) == b"ef"
            os.close(fd)

    def test_lseek_seek_cur(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR | os.O_CREAT, 0o600)
            os.write(fd, b"abcdef")
            os.lseek(fd, 0, os.SEEK_SET)
            os.read(fd, 2)  # position at 2
            pos = os.lseek(fd, 1, os.SEEK_CUR)
            assert pos == 3
            assert os.read(fd, 1) == b"d"
            os.close(fd)


class TestFdopenModes:
    def test_fdopen_read_write_binary(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"original")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR)
            with os.fdopen(fd, "r+b") as f:
                assert f.read() == b"original"
                f.seek(0)
                f.write(b"replaced")
        assert vfs.read("/test.txt") == b"replaced"

    def test_fdopen_read_write_text(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"original")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_RDWR)
            with os.fdopen(fd, "r+") as f:
                assert f.read() == "original"
                f.seek(0)
                f.write("replaced")
        assert vfs.read("/test.txt") == b"replaced"

    def test_fdopen_append_binary(self):
        vfs = VirtualFS({})
        vfs.write("/test.txt", b"start")
        with patch(vfs):
            fd = os.open("/test.txt", os.O_WRONLY | os.O_APPEND)
            with os.fdopen(fd, "ab") as f:
                f.write(b"_end")
        assert vfs.read("/test.txt") == b"start_end"


class TestTempfileExtended:
    def test_named_temporary_file_content_roundtrip(self):
        """NamedTemporaryFile write then read back via VFS."""
        vfs = VirtualFS({})
        with patch(vfs):
            with tempfile.NamedTemporaryFile(mode="w+b", delete=False) as f:
                f.write(b"roundtrip data")
                name = f.name
            content = vfs.read(name)
            assert content == b"roundtrip data"

    @pytest.mark.skipif(
        sys.version_info < (3, 12),
        reason="_TemporaryFileCloser.cleanup with cached unlink added in 3.12",
    )
    def test_named_temporary_file_delete_true(self):
        """NamedTemporaryFile(delete=True) cleans up on close."""
        vfs = VirtualFS({})
        with patch(vfs):
            with tempfile.NamedTemporaryFile(mode="w+b", delete=True) as f:
                f.write(b"auto delete")
                name = f.name
            # After exiting context, file should be deleted
            assert not vfs.exists(name)

    def test_mkdtemp(self):
        vfs = VirtualFS({})
        with patch(vfs):
            dirpath = tempfile.mkdtemp()
            assert vfs.isdir(dirpath)

    def test_mkdtemp_with_prefix(self):
        vfs = VirtualFS({})
        with patch(vfs):
            dirpath = tempfile.mkdtemp(prefix="myprefix_")
            assert "myprefix_" in os.path.basename(dirpath)
            assert vfs.isdir(dirpath)

    def test_temporary_directory(self):
        vfs = VirtualFS({})
        with patch(vfs):
            with tempfile.TemporaryDirectory() as tmpdir:
                assert vfs.isdir(tmpdir)
                # Create a file inside
                fd = os.open(
                    os.path.join(tmpdir, "inner.txt"),
                    os.O_RDWR | os.O_CREAT,
                    0o600,
                )
                os.write(fd, b"inside tmpdir")
                os.close(fd)
            # After exiting, directory should be cleaned up
            assert not vfs.exists(tmpdir)

    def test_spooled_temporary_file(self):
        vfs = VirtualFS({})
        with patch(vfs):
            with tempfile.SpooledTemporaryFile(max_size=1024, mode="w+b") as f:
                f.write(b"spooled data")
                f.seek(0)
                assert f.read() == b"spooled data"

    def test_mkstemp_suffix_and_prefix(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd, path = tempfile.mkstemp(suffix=".log", prefix="app_")
            basename = os.path.basename(path)
            assert basename.startswith("app_")
            assert basename.endswith(".log")
            os.write(fd, b"log entry")
            os.close(fd)

    def test_mkstemp_multiple_files(self):
        """Multiple mkstemp calls produce unique paths and fds."""
        vfs = VirtualFS({})
        with patch(vfs):
            results = []
            for i in range(5):
                fd, path = tempfile.mkstemp()
                os.write(fd, f"file {i}".encode())
                os.close(fd)
                results.append(path)
            # All paths should be unique
            assert len(set(results)) == 5


class TestThreadSafety:
    def test_concurrent_fd_allocation(self):
        """Multiple threads allocating fds simultaneously."""
        vfs = VirtualFS({})
        fds = []
        errors = []

        def worker(idx):
            try:
                with patch(vfs):
                    fd = os.open(f"/t{idx}.txt", os.O_RDWR | os.O_CREAT, 0o600)
                    os.write(fd, f"thread {idx}".encode())
                    os.close(fd)
                    fds.append(fd)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, f"Errors in threads: {errors}"
        assert len(set(fds)) == 10  # All fds unique
        for i in range(10):
            assert vfs.read(f"/t{i}.txt") == f"thread {i}".encode()


class TestWorkingDirectory:
    """An fd names the file it was opened on from any working directory."""

    @pytest.fixture
    def vfs(self):
        vfs = VirtualFS({})
        vfs.makedirs("/work")
        vfs.chdir("/work")
        return vfs

    def test_create_absolute(self, vfs):
        with patch(vfs):
            fd = os.open("/work/x", os.O_WRONLY | os.O_CREAT, 0o600)
            os.write(fd, b"data")
            os.close(fd)
            assert os.path.exists("/work/x")
        assert vfs.read("/work/x") == b"data"
        assert not vfs.exists("/work/work/x")

    def test_create_relative(self, vfs):
        with patch(vfs):
            fd = os.open("sub/x", os.O_WRONLY | os.O_CREAT, 0o600)
            os.write(fd, b"data")
            os.close(fd)
        assert vfs.read("/work/sub/x") == b"data"
        assert not vfs.exists("/work/work/sub/x")

    def test_open_existing(self, vfs):
        vfs.write("/work/x", b"before")
        with patch(vfs):
            fd = os.open("/work/x", os.O_RDONLY)
            assert os.read(fd, 100) == b"before"
            os.close(fd)

    def test_append_existing(self, vfs):
        vfs.write("/work/x", b"before")
        with patch(vfs):
            fd = os.open("/work/x", os.O_WRONLY | os.O_APPEND)
            os.write(fd, b"+after")
            os.close(fd)
        assert vfs.read("/work/x") == b"before+after"

    def test_excl_refuses_existing(self, vfs):
        vfs.write("/work/x", b"before")
        with patch(vfs):
            with pytest.raises(FileExistsError):
                os.open("/work/x", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)

    def test_fstat_sees_the_file(self, vfs):
        vfs.write("/work/x", b"before")
        modified = vfs.stat("/work/x").modified_at
        with patch(vfs):
            fd = os.open("/work/x", os.O_RDONLY)
            st = os.fstat(fd)
            os.close(fd)
        assert st.st_size == 6
        assert st.st_mtime == pytest.approx(
            datetime.datetime.fromisoformat(modified).timestamp()
        )

    def test_gettempdir_finds_the_working_directory(self, vfs, monkeypatch):
        # tempfile probes each candidate by creating a file with os.open and
        # unlinking it by name; a probe that lands elsewhere rejects them all.
        monkeypatch.setenv("TMPDIR", "/work")
        monkeypatch.setattr(tempfile, "tempdir", None)
        with patch(vfs):
            assert tempfile.gettempdir() == "/work"
            fd, path = tempfile.mkstemp()
            os.write(fd, b"temp")
            os.close(fd)
            assert os.path.exists(path)
        assert vfs.read(path) == b"temp"

    def test_backend_without_resolve_path(self, vfs):
        class NoResolve:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                if name == "resolve_path":
                    raise AttributeError(name)
                return getattr(self._inner, name)

        with patch(NoResolve(vfs)):
            fd = os.open("x", os.O_WRONLY | os.O_CREAT, 0o600)
            os.write(fd, b"data")
            os.close(fd)
        assert vfs.read("/work/x") == b"data"

    def test_keeps_the_resolvers_absolute_spelling(self):
        # MountFS routes //data/x to its base, not the mount at /data; the fd
        # must reach the same backend open() does.
        base = VirtualFS({})
        base.makedirs("/data")
        base.write("/data/x", b"base")
        mounted = VirtualFS({})
        mounted.write("/x", b"mount")
        fs = MountFS(base, {"/data": mounted})
        with patch(fs):
            with open("//data/x", "rb") as f:
                expected = f.read()
            fd = os.open("//data/x", os.O_RDONLY)
            assert os.read(fd, 100) == expected
            os.close(fd)


class TestSync:
    """os.fsync / os.fdatasync save a virtual descriptor's writes now."""

    @pytest.mark.parametrize(
        "name",
        [
            "fsync",
            pytest.param(
                "fdatasync",
                marks=pytest.mark.skipif(
                    not hasattr(os, "fdatasync"), reason="no os.fdatasync"
                ),
            ),
        ],
    )
    def test_os_open_fd_is_saved_before_close(self, name):
        vfs = VirtualFS({})
        with patch(vfs):
            # Looked up inside patch(): the first patch() installs the shims.
            sync = getattr(os, name)
            fd = os.open("/x", os.O_WRONLY | os.O_CREAT, 0o600)
            os.write(fd, b"saved")
            sync(fd)
            assert vfs.read("/x") == b"saved"
            os.write(fd, b"+more")
            os.close(fd)
        assert vfs.read("/x") == b"saved+more"

    def test_fdopen_flush_then_fsync(self):
        # openpyxl's path save: mkstemp, fdopen, write, flush, fsync.
        vfs = VirtualFS({})
        with patch(vfs):
            fd, path = tempfile.mkstemp(dir="/")
            with os.fdopen(fd, "wb") as f:
                f.write(b"archive")
                f.flush()
                os.fsync(f.fileno())
                assert vfs.read(path) == b"archive"

    def test_read_only_fd_has_nothing_to_save(self):
        vfs = VirtualFS({})
        vfs.write("/x", b"data")
        with patch(vfs):
            fd = os.open("/x", os.O_RDONLY)
            os.fsync(fd)
            os.close(fd)
        assert vfs.read("/x") == b"data"

    def test_accepts_an_object_with_fileno(self):
        vfs = VirtualFS({})
        with patch(vfs):
            fd = os.open("/x", os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(b"data")
                f.flush()
                os.fsync(f)
                assert vfs.read("/x") == b"data"

    def test_real_fd_reaches_the_os(self, tmp_path):
        host = tmp_path / "real.bin"
        real = os.open(host, os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            with patch(VirtualFS({})):
                os.fsync(real)
                with pytest.raises(OSError) as excinfo:
                    os.fsync(999_999)
                assert excinfo.value.errno == errno.EBADF
        finally:
            os.close(real)

    @pytest.mark.skipif(not hasattr(os, "fchmod"), reason="no os.fchmod")
    def test_fchmod_is_chmod_on_the_file(self, tmp_path):
        # docx's save fchmods its temp descriptor to the destination's mode.
        from monkeyfs import IsolatedFS

        fs = IsolatedFS(str(tmp_path))
        with patch(fs):
            fd = os.open("/x", os.O_WRONLY | os.O_CREAT, 0o600)
            os.fchmod(fd, 0o640)
            os.close(fd)
        assert (tmp_path / "x").stat().st_mode & 0o777 == 0o640


class TestFileno:
    """fileno() on monkeyfs's own file objects, under patch()."""

    def test_write_handle_fsync_saves_and_stays_open(self):
        vfs = VirtualFS({})
        with patch(vfs):
            f = open("/x", "wb")
            f.write(b"first")
            os.fsync(f.fileno())
            assert vfs.read("/x") == b"first"
            f.write(b"+second")
            f.close()
        assert vfs.read("/x") == b"first+second"

    def test_text_handle(self):
        vfs = VirtualFS({})
        with patch(vfs):
            with open("/x.txt", "w") as f:
                f.write("héllo")
                os.fsync(f.fileno())
                assert vfs.read("/x.txt") == "héllo".encode()

    def test_read_handle_fsync(self):
        # docx and pptx: `with open(temp, "rb") as s: os.fsync(s.fileno())`.
        vfs = VirtualFS({})
        vfs.write("/x", b"data")
        with patch(vfs):
            with open("/x", "rb") as f:
                os.fsync(f.fileno())
                assert f.read() == b"data"

    def test_fstat_reports_the_size_to_be_saved(self):
        vfs = VirtualFS({})
        vfs.write("/r", b"12345")
        with patch(vfs):
            with open("/w", "wb") as f:
                f.write(b"abc")
                assert os.fstat(f.fileno()).st_size == 3
            with open("/r", "rb") as f:
                assert os.fstat(f.fileno()).st_size == 5

    def test_same_number_until_close_releases_it(self):
        vfs = VirtualFS({})
        with patch(vfs):
            f = open("/x", "wb")
            fd = f.fileno()
            assert f.fileno() == fd
            f.close()
            with pytest.raises(OSError) as excinfo:
                os.fsync(fd)
            assert excinfo.value.errno == errno.EBADF

    def test_os_close_releases_the_number_and_not_the_file(self):
        vfs = VirtualFS({})
        with patch(vfs):
            with open("/x", "wb") as f:
                fd = f.fileno()
                os.close(fd)
                f.write(b"still open")
                assert f.fileno() != fd
        assert vfs.read("/x") == b"still open"

    def test_raw_io_on_the_number_is_refused(self):
        vfs = VirtualFS({})
        vfs.write("/x", b"data")
        with patch(vfs):
            with open("/x", "rb") as f:
                fd = f.fileno()
                for call in (
                    lambda: os.read(fd, 1),
                    lambda: os.write(fd, b"x"),
                    lambda: os.lseek(fd, 0, os.SEEK_SET),
                ):
                    with pytest.raises(OSError) as excinfo:
                        call()
                    assert excinfo.value.errno == errno.EBADF

    def test_unsupported_outside_patch(self):
        vfs = VirtualFS({})
        vfs.write("/x", b"data")
        with vfs.open("/x", "rb") as f:
            with pytest.raises(io.UnsupportedOperation):
                f.fileno()
        with vfs.open("/y", "wb") as f:
            with pytest.raises(io.UnsupportedOperation):
                f.fileno()

    @pytest.mark.skipif(not hasattr(os, "fchmod"), reason="no os.fchmod")
    def test_fchmod_goes_through_the_wrapper_open_went_through(self):
        # ReadOnlyFS.open() hands back an object built on the filesystem it
        # wraps; the descriptor must still answer to the wrapper.
        from monkeyfs import ReadOnlyFS

        chmods = []

        class Backend(VirtualFS):
            def chmod(self, path, mode):
                chmods.append(path)

        inner = Backend({})
        inner.write("/x", b"data")
        for fs in (
            ReadOnlyFS(inner),
            MountFS(VirtualFS({}), {"/ro": ReadOnlyFS(inner)}),
        ):
            path = "/x" if isinstance(fs, ReadOnlyFS) else "/ro/x"
            with patch(fs):
                with open(path, "rb") as f:
                    with pytest.raises(PermissionError):
                        os.fchmod(f.fileno(), 0o777)
                    assert os.fstat(f.fileno()).st_size == 4
        assert chmods == []

    def test_fstat_names_the_file_in_the_mount_namespace(self):
        mounted = VirtualFS({})
        mounted.write("/x", b"mounted")
        base = VirtualFS({})
        base.write("/x", b"base")
        with patch(MountFS(base, {"/m": mounted})):
            with open("/m/x", "rb") as f:
                assert os.fstat(f.fileno()).st_size == len(b"mounted")

    def test_no_descriptor_for_an_object_opened_around_the_patch_layer(self):
        vfs = VirtualFS({})
        vfs.write("/x", b"data")
        with patch(vfs):
            with vfs.open("/x", "rb") as f:
                with pytest.raises(io.UnsupportedOperation):
                    f.fileno()

    def test_an_unclosed_handle_is_still_collected(self):
        vfs = VirtualFS({})
        with patch(vfs):
            f = open("/x", "wb")
            f.write(b"data")
            fd = f.fileno()
            with pytest.warns(ResourceWarning):
                del f
                gc.collect()
            assert vfs.read("/x") == b"data"
            with pytest.raises(OSError) as excinfo:
                os.fsync(fd)
            assert excinfo.value.errno == errno.EBADF


class TestAtomicSave:
    """The temp-file-and-replace saves of docx, pptx and openpyxl."""

    @pytest.fixture
    def vfs(self):
        vfs = VirtualFS({})
        vfs.makedirs("/work")
        vfs.chdir("/work")
        return vfs

    def test_mkstemp_fsync_replace(self, vfs):
        vfs.write("/work/doc.bin", b"old")
        with patch(vfs):
            fd, temp = tempfile.mkstemp(dir="/work", suffix=".partial")
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o644)
            os.close(fd)
            with open(temp, "wb") as f:
                f.write(b"new")
            with open(temp, "rb") as staged:
                os.fsync(staged.fileno())
            os.replace(temp, "doc.bin")
            assert not os.path.exists(temp)
        assert vfs.read("/work/doc.bin") == b"new"

    def test_link_into_a_new_destination(self, vfs):
        with patch(vfs):
            fd, temp = tempfile.mkstemp(dir="/work")
            with os.fdopen(fd, "wb") as f:
                f.write(b"book")
                f.flush()
                os.fsync(f.fileno())
            before = os.stat(temp)
            os.link(temp, "/work/book.bin")
            os.unlink(temp)
            after = os.stat("/work/book.bin")
        assert (after.st_size, after.st_mtime_ns) == (
            before.st_size,
            before.st_mtime_ns,
        )
        assert vfs.read("/work/book.bin") == b"book"

    def test_link_refuses_an_occupied_destination(self, vfs):
        vfs.write("/work/book.bin", b"someone else's")
        with patch(vfs):
            fd, temp = tempfile.mkstemp(dir="/work")
            os.close(fd)
            with pytest.raises(FileExistsError):
                os.link(temp, "/work/book.bin")
        assert vfs.read("/work/book.bin") == b"someone else's"


@pytest.mark.skipif(not hasattr(os, "fchmod"), reason="no os.fchmod")
class TestRealDescriptors:
    """Metadata changes through a real fd the patch layer handed out answer
    to the filesystem it was opened through, not straight to the kernel."""

    @pytest.fixture
    def safe_file(self, tmp_path, monkeypatch):
        from monkeyfs.patching import core

        safe = tmp_path / "site"
        safe.mkdir()
        target = safe / "mod.py"
        target.write_text("x = 1\n")
        target.chmod(0o644)
        monkeypatch.setattr(core, "_SAFE_SYSTEM_PATHS", [str(safe.resolve())])
        return target

    @staticmethod
    def _mode(path):
        return os.stat(path).st_mode & 0o777

    def test_safe_path_from_open_is_refused(self, safe_file):
        with patch(VirtualFS({})):
            with open(safe_file, "rb") as f:
                with pytest.raises(OSError) as excinfo:
                    os.fchmod(f.fileno(), 0o666)
                assert excinfo.value.errno == errno.EROFS
        assert self._mode(safe_file) == 0o644

    def test_safe_path_from_os_open_is_refused(self, safe_file):
        with patch(VirtualFS({})):
            fd = os.open(safe_file, os.O_RDONLY)
            try:
                with pytest.raises(OSError) as excinfo:
                    os.fchmod(fd, 0o666)
                assert excinfo.value.errno == errno.EROFS
                if hasattr(os, "fchown"):
                    with pytest.raises(OSError) as excinfo:
                        os.fchown(fd, -1, -1)
                    assert excinfo.value.errno == errno.EROFS
            finally:
                os.close(fd)
        assert self._mode(safe_file) == 0o644

    def test_read_only_wrapper_over_real_files_is_refused(self, tmp_path):
        from monkeyfs import IsolatedFS, ReadOnlyFS

        (tmp_path / "x").write_text("data")
        (tmp_path / "x").chmod(0o644)
        for fs, path in (
            (ReadOnlyFS(IsolatedFS(str(tmp_path))), "/x"),
            (
                MountFS(VirtualFS({}), {"/ro": ReadOnlyFS(IsolatedFS(str(tmp_path)))}),
                "/ro/x",
            ),
        ):
            with patch(fs):
                with open(path, "rb") as f:
                    with pytest.raises(PermissionError):
                        os.fchmod(f.fileno(), 0o666)
        assert self._mode(tmp_path / "x") == 0o644

    def test_writable_real_files_still_change(self, tmp_path):
        from monkeyfs import IsolatedFS

        (tmp_path / "x").write_text("data")
        (tmp_path / "x").chmod(0o644)
        with patch(IsolatedFS(str(tmp_path))):
            with open("/x", "rb") as f:
                os.fchmod(f.fileno(), 0o600)
        assert self._mode(tmp_path / "x") == 0o600

    def test_a_duplicate_answers_like_the_original(self, safe_file, tmp_path):
        from monkeyfs import IsolatedFS, ReadOnlyFS

        (tmp_path / "x").write_text("data")
        (tmp_path / "x").chmod(0o644)
        with patch(ReadOnlyFS(IsolatedFS(str(tmp_path)))):
            with open("/x", "rb") as f:
                dup = os.dup(f.fileno())
                try:
                    with pytest.raises(PermissionError):
                        os.fchmod(dup, 0o666)
                finally:
                    os.close(dup)
        spare = os.open(tmp_path / "x", os.O_RDONLY)
        try:
            with patch(VirtualFS({})):
                with open(safe_file, "rb") as f:
                    os.dup2(f.fileno(), spare)
                    with pytest.raises(OSError) as excinfo:
                        os.fchmod(spare, 0o666)
                    assert excinfo.value.errno == errno.EROFS
        finally:
            os.close(spare)
        assert self._mode(tmp_path / "x") == 0o644
        assert self._mode(safe_file) == 0o644

    def test_dup2_over_a_recorded_number_clears_it(self, safe_file, tmp_path):
        host = tmp_path / "host"
        host.write_text("z")
        host.chmod(0o644)
        unmanaged = os.open(host, os.O_RDONLY)
        try:
            with patch(VirtualFS({})):
                fd = os.open(safe_file, os.O_RDONLY)
                os.dup2(unmanaged, fd)
                os.fchmod(fd, 0o600)
                os.close(fd)
        finally:
            os.close(unmanaged)
        assert self._mode(host) == 0o600

    @pytest.mark.parametrize("how", ["open", "fdopen"])
    def test_a_closed_file_objects_record_goes_with_it(self, safe_file, how):
        # A file object closes its descriptor itself, not through os.close.
        # Host code reopening the same file -- the same inode, often the same
        # number -- must not inherit the refusal.
        with patch(VirtualFS({})):
            if how == "open":
                f = open(safe_file, "rb")
            else:
                f = os.fdopen(os.open(safe_file, os.O_RDONLY), "rb")
            fd = f.fileno()
            f.close()
        reopened = os.open(safe_file, os.O_RDONLY)
        try:
            if reopened != fd:
                pytest.skip("the OS did not reuse the descriptor number")
            with patch(VirtualFS({})):
                os.fchmod(reopened, 0o600)
        finally:
            os.close(reopened)
        assert self._mode(safe_file) == 0o600

    def test_a_reused_number_is_not_governed(self, safe_file, tmp_path):
        # The next file to get a recorded number must not inherit the refusal.
        other = tmp_path / "other"
        other.write_text("y")
        other.chmod(0o644)
        with patch(VirtualFS({})):
            f = open(safe_file, "rb")
            fd = f.fileno()
            f.close()
        reused = os.open(other, os.O_RDONLY)
        try:
            if reused != fd:
                pytest.skip("the OS did not reuse the descriptor number")
            with patch(VirtualFS({})):
                os.fchmod(reused, 0o600)
        finally:
            os.close(reused)
        assert self._mode(other) == 0o600

    def test_outside_patch_the_os_answers(self, safe_file):
        with patch(VirtualFS({})):
            f = open(safe_file, "rb")
        try:
            os.fchmod(f.fileno(), 0o600)
        finally:
            f.close()
        assert self._mode(safe_file) == 0o600

    def test_a_descriptor_from_before_patch_is_untouched(self, tmp_path):
        host = tmp_path / "host"
        host.write_text("z")
        host.chmod(0o644)
        fd = os.open(host, os.O_RDONLY)
        try:
            with patch(VirtualFS({})):
                os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        assert self._mode(host) == 0o600


class TestPillow:
    """Pillow's C encoders write to the kernel's descriptor, so it must not
    be given one of ours."""

    @pytest.fixture
    def image(self):
        return pytest.importorskip("PIL.Image").new("RGB", (40, 30), "red")

    @pytest.mark.parametrize("ext", ["gif", "jpg", "bmp", "tiff", "ppm", "tga", "png"])
    def test_save_and_load(self, image, ext):
        from PIL import Image

        vfs = VirtualFS({})
        with patch(vfs):
            image.save(f"/a.{ext}")
            with open(f"/b.{ext}", "wb") as f:
                image.save(f, format=Image.registered_extensions()[f".{ext}"])
            with Image.open(f"/a.{ext}") as loaded:
                loaded.load()
                assert loaded.size == (40, 30)
        assert vfs.read(f"/a.{ext}") == vfs.read(f"/b.{ext}") != b""

    def test_pdf(self, image):
        vfs = VirtualFS({})
        with patch(vfs):
            image.save("/a.pdf")
        assert vfs.read("/a.pdf").startswith(b"%PDF")

    def test_compressed_tiff(self, image):
        from PIL import Image, features

        if not features.check("libtiff"):
            pytest.skip("Pillow was built without libtiff")
        with patch(VirtualFS({})):
            image.save("/a.tiff", compression="tiff_lzw")
            with Image.open("/a.tiff") as loaded:
                assert loaded.convert("RGB").getpixel((5, 5)) == (255, 0, 0)

    def test_a_temporary_file(self, image):
        with patch(VirtualFS({})):
            with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
                image.save(f, "JPEG")
                f.seek(0)
                assert f.read(2) == b"\xff\xd8"

    def test_others_still_get_the_descriptor(self, image):
        vfs = VirtualFS({})
        with patch(vfs):
            with open("/a.gif", "wb") as f:
                image.save(f, "GIF")
                os.fsync(f.fileno())
                assert vfs.read("/a.gif").startswith(b"GIF8")
