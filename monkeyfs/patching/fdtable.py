"""Virtual file descriptor table for low-level fd emulation.

Maps fake fd integers (starting at 10,000) to in-memory BytesIO buffers
backed by VFS state. Enables os.open/os.read/os.write/os.close to work
under the virtual filesystem.
"""

from __future__ import annotations

import errno
import io
import os
import posixpath
import sys
import threading
import weakref
from dataclasses import dataclass
from typing import Any


def _absolute_path(fs: Any, path: str) -> str:
    """``path`` as an absolute path on ``fs``, resolved once.

    The fd keeps this path and passes it back to the filesystem on every
    later read, write and stat, so it must name the same file from any
    working directory. ``resolve_path`` may answer in a key form without
    the leading slash (``VirtualFS`` does); passed on as it is, the
    filesystem reads it as relative and resolves it a second time, so
    from ``/work`` a file opened as ``/work/x`` would land at
    ``/work/work/x``. A backend without ``resolve_path`` has ``getcwd``,
    which a relative path is joined onto.

    An answer that is already absolute is kept exactly as it is: the
    filesystem chose that spelling, and ``MountFS`` routes ``//data/x``
    to its base rather than to a mount at ``/data``, so collapsing the
    slashes would send the fd to a different backend than ``open()``.
    """
    resolve = getattr(fs, "resolve_path", None)
    if resolve is not None:
        resolved = resolve(path)
    elif path.startswith("/"):
        resolved = path
    else:
        resolved = posixpath.join(fs.getcwd(), path)
    return resolved if resolved.startswith("/") else "/" + resolved


@dataclass
class VirtualFD:
    """State for a single virtual file descriptor."""

    path: str
    fs: Any
    buffer: io.BytesIO
    flags: int
    mode: int
    writable: bool
    readable: bool
    closed: bool = False


@dataclass
class HandleFD:
    """The descriptor ``fileno()`` gives for a file object monkeyfs built.

    It names the object's file and holds the object weakly, so an
    unclosed file is still collected and its finalizer still saves it.
    ``os.fsync``, ``os.fdatasync``, ``os.fstat``, ``os.fchmod`` and
    ``os.close`` take it. ``os.read``, ``os.write``, ``os.lseek`` and
    ``os.fdopen`` don't, and get ``EBADF``: each would need a second
    cursor over the object's buffer. ``os.close`` releases the number
    and leaves the object open.
    """

    path: str
    fs: Any
    handle: weakref.ReferenceType[Any]


@dataclass
class RealFD:
    """What the patch layer knows about a real descriptor it handed out.

    A read of a safe system path passes through to the host, and a
    backend with real files (``IsolatedFS``) answers ``open()`` with a
    real file object, so a real kernel descriptor reaches the caller
    either way. A call that changes metadata through it -- ``os.fchmod``,
    ``os.fchown`` -- goes straight to the kernel, past whatever the
    filesystem would have said to the same change by path: ``ReadOnlyFS``
    refuses a chmod, and a safe path is there to be read. ``fs`` and
    ``path`` are where the patch layer sends those calls instead; ``fs``
    is None for a safe path, whose changes are refused. ``identity`` is
    the file's ``(st_dev, st_ino)``, since a descriptor number is reused
    once closed and the record must not govern the next file to get it.
    ``handle`` is the file object that owns the descriptor, held weakly:
    a file object closes its descriptor itself, not through ``os.close``,
    so the record lives as long as the object does and no longer -- the
    identity alone cannot tell a reopening of the same file.

    The change is made by path, so a file renamed after it was opened is
    changed under its old name -- whatever is there now. That is no more
    than ``os.chmod`` on the path would do, which the filesystem allows.
    """

    fs: Any
    path: str
    identity: tuple[int, int]
    handle: weakref.ReferenceType[Any] | None = None


class VirtualFDTable:
    """Thread-safe virtual file descriptor table.

    Allocates fake fd numbers starting from 10,000 to avoid collisions
    with real OS file descriptors.
    """

    _BASE_FD = 10_000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._table: dict[int, VirtualFD] = {}
        self._handles: dict[int, HandleFD] = {}
        self._real: dict[int, RealFD] = {}
        self._next_fd = self._BASE_FD

    def allocate(self, path: str, fs: Any, flags: int, file_mode: int) -> int:
        """Create a new virtual fd for the given path.

        Handles O_CREAT, O_EXCL, O_TRUNC, O_APPEND, O_RDONLY/O_WRONLY/O_RDWR.
        Returns the allocated fd number.
        """
        access = flags & 0o3  # O_RDONLY=0, O_WRONLY=1, O_RDWR=2
        readable = access in (os.O_RDONLY, os.O_RDWR)
        writable = access in (os.O_WRONLY, os.O_RDWR)

        resolved = _absolute_path(fs, path)

        file_exists = fs.exists(resolved)

        # O_CREAT | O_EXCL: fail if file exists
        if (flags & os.O_CREAT) and (flags & os.O_EXCL):
            if file_exists:
                raise FileExistsError(errno.EEXIST, "File exists", path)

        # Non-O_CREAT open on nonexistent file
        if not (flags & os.O_CREAT) and not file_exists:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)

        # A directory opened to write is EISDIR at open(2), not a failure
        # deferred to the flush at close().
        creates = flags & (os.O_CREAT | os.O_TRUNC)
        if (writable or creates) and file_exists and fs.isdir(resolved):
            raise IsADirectoryError(errno.EISDIR, "Is a directory", path)

        # Load existing content into buffer
        buf = io.BytesIO()
        if file_exists and not (flags & os.O_TRUNC):
            try:
                content = fs.read(resolved)
                buf.write(content)
                if not (flags & os.O_APPEND):
                    buf.seek(0)
                # O_APPEND: position stays at end
            except FileNotFoundError:
                pass

        # O_CREAT on new file: register it in VFS
        if (flags & os.O_CREAT) and not file_exists:
            parent = os.path.dirname(resolved)
            if parent and parent != "/" and hasattr(fs, "makedirs"):
                fs.makedirs(parent, exist_ok=True)
            from .core import _in_vfs_operation

            token = _in_vfs_operation.set(True)
            try:
                fs.write(resolved, b"")
            finally:
                _in_vfs_operation.reset(token)

        with self._lock:
            fd = self._next_fd
            self._next_fd += 1
            self._table[fd] = VirtualFD(
                path=resolved,
                fs=fs,
                buffer=buf,
                flags=flags,
                mode=file_mode,
                writable=writable,
                readable=readable,
            )

        return fd

    def allocate_handle(self, handle: Any, fs: Any, path: str) -> int:
        """Allocate the descriptor a file object's ``fileno()`` returns."""
        entry = HandleFD(_absolute_path(fs, path), fs, weakref.ref(handle))
        with self._lock:
            fd = self._next_fd
            self._next_fd += 1
            self._handles[fd] = entry
        return fd

    def get(self, fd: int) -> VirtualFD | None:
        """Look up a virtual fd. Returns None if not in the table."""
        return self._table.get(fd)

    def get_handle(self, fd: int) -> HandleFD | None:
        """Look up a file object's descriptor. Returns None if not one."""
        return self._handles.get(fd)

    def entry(self, fd: int) -> VirtualFD | HandleFD | None:
        """Either kind of descriptor, for the calls that need only its path."""
        return self._table.get(fd) or self._handles.get(fd)

    def is_virtual(self, fd: int) -> bool:
        """Check if fd is in the virtual table."""
        return fd in self._table or fd in self._handles

    def release_handle(self, fd: int) -> None:
        """Drop a file object's descriptor; a no-op if it is already gone."""
        with self._lock:
            self._handles.pop(fd, None)

    def record_real(self, fd: int, fs: Any, path: str, handle: Any = None) -> None:
        """Note a real descriptor handed out for ``path`` on ``fs`` (None
        for a safe system path), owned by ``handle`` if a file object."""
        from .core import _originals

        st = _originals["os_fstat"](fd)
        ref = weakref.ref(handle) if handle is not None else None
        with self._lock:
            self._real[fd] = RealFD(fs, path, (st.st_dev, st.st_ino), ref)

    def real(self, fd: int) -> RealFD | None:
        """The record for a real descriptor, if it still names its file.

        A record is dropped once its file object is gone or closed, or
        its descriptor is closed or now names another file: the number
        has been reused for something the patch layer did not hand out.
        """
        from .core import _originals

        entry = self._real.get(fd)
        if entry is None:
            return None
        if entry.handle is not None and not _owns(entry.handle(), fd):
            self._drop_real(fd, entry)
            return None
        try:
            st = _originals["os_fstat"](fd)
        except OSError:
            st = None
        if st is None or (st.st_dev, st.st_ino) != entry.identity:
            self._drop_real(fd, entry)
            return None
        return entry

    def adopt_real(self, fd: int, handle: Any) -> None:
        """Give a recorded raw descriptor the file object now wrapping it
        (``os.fdopen``), which closes it from here on."""
        with self._lock:
            entry = self._real.get(fd)
            if entry is not None and entry.handle is None:
                entry.handle = weakref.ref(handle)

    def copy_real(self, fd: int, new_fd: int) -> None:
        """Carry a descriptor's record to its duplicate (``os.dup``,
        ``os.dup2``), or clear a stale one at the duplicate's number."""
        if new_fd == fd:
            return
        entry = self.real(fd)
        with self._lock:
            if entry is None:
                self._real.pop(new_fd, None)
            else:
                self._real[new_fd] = RealFD(entry.fs, entry.path, entry.identity)

    def _drop_real(self, fd: int, entry: RealFD) -> None:
        with self._lock:
            if self._real.get(fd) is entry:
                del self._real[fd]

    def forget_real(self, fd: int) -> None:
        """Drop the record for a real descriptor being closed."""
        with self._lock:
            self._real.pop(fd, None)

    def sync(self, fd: int) -> None:
        """Persist what a descriptor has written, keeping it open.

        A descriptor from ``os.open`` writes its buffer to the filesystem,
        as ``close`` would. One from ``fileno()`` flushes its file object
        and has it save its buffer. A read-only descriptor has nothing to
        save.
        """
        vfd = self._table.get(fd)
        if vfd is not None:
            if vfd.writable and not vfd.closed:
                _write_back(vfd)
            return
        entry = self._handles.get(fd)
        handle = entry.handle() if entry is not None else None
        if handle is None:
            raise OSError(errno.EBADF, "Bad file descriptor")
        handle.flush()
        sync = getattr(handle, "_sync", None)
        if sync is not None:
            sync()

    def close(self, fd: int) -> None:
        """Close and deallocate a virtual fd.

        Flushes content to VFS if the fd was writable.
        """
        with self._lock:
            vfd = self._table.pop(fd, None)
            handle = self._handles.pop(fd, None)

        if handle is not None:
            return

        if vfd is None:
            raise OSError(errno.EBADF, "Bad file descriptor")

        if vfd.closed:
            return

        vfd.closed = True

        if vfd.writable:
            _write_back(vfd)


def _owns(handle: Any, fd: int) -> bool:
    """Whether a live, open file object still holds descriptor ``fd``."""
    if handle is None or getattr(handle, "closed", False):
        return False
    try:
        return handle.fileno() == fd
    except (OSError, ValueError):
        return False


def _write_back(vfd: VirtualFD) -> None:
    """Write a descriptor's buffer to its file."""
    from .core import _in_vfs_operation

    token = _in_vfs_operation.set(True)
    try:
        vfd.fs.write(vfd.path, vfd.buffer.getvalue())
    finally:
        _in_vfs_operation.reset(token)


def _refuse_native_caller() -> None:
    """Raise ``io.UnsupportedOperation`` when Pillow asks for a descriptor.

    Pillow hands ``fileno()`` to its C encoders, which write to the kernel's
    descriptor of that number and fail with ``EBADF``. For a file that has
    no descriptor it goes through ``write()`` instead, so it is told what
    is true for its purpose. Other callers want the number for the patched
    ``os`` calls, and nothing in the call says which kind is asking.
    """
    frame = sys._getframe(1)
    while frame is not None:
        name = frame.f_globals.get("__name__") or ""
        # tempfile's wrappers pass the call on from a function of their own
        package = name.partition(".")[0]
        if package not in ("monkeyfs", "tempfile"):
            if package == "PIL":
                raise io.UnsupportedOperation("fileno")
            return
        frame = frame.f_back


class VirtualFDRawIO(io.RawIOBase):
    """RawIOBase backed by a virtual fd's buffer.

    Used by _wrap_virtual_fd to produce buffered/text file objects
    that Python's io layer can work with (BufferedWriter, TextIOWrapper, etc.).
    """

    def __init__(self, fd: int, table: VirtualFDTable) -> None:
        self._fd = fd
        self._table = table
        vfd = table.get(fd)
        if vfd is None:
            raise OSError(errno.EBADF, "Bad file descriptor")
        self._vfd = vfd
        self.name = vfd.path

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[override]
        data = self._vfd.buffer.read(len(b))
        n = len(data)
        b[:n] = data
        return n

    def write(self, b: bytes | bytearray | memoryview) -> int:  # type: ignore[override]
        return self._vfd.buffer.write(bytes(b))

    def readable(self) -> bool:
        return self._vfd.readable

    def writable(self) -> bool:
        return self._vfd.writable

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._vfd.buffer.seek(offset, whence)

    def tell(self) -> int:
        return self._vfd.buffer.tell()

    def fileno(self) -> int:
        _refuse_native_caller()
        return self._fd

    def close(self) -> None:
        if not self.closed:
            super().close()
            if self._table.is_virtual(self._fd):
                self._table.close(self._fd)


def _wrap_virtual_fd(fd: int, mode: str, table: VirtualFDTable, **kwargs: Any) -> Any:
    """Wrap a virtual fd in a buffered/text file object matching the mode."""
    raw = VirtualFDRawIO(fd, table)

    if "b" in mode:
        if "+" in mode:
            return io.BufferedRandom(raw)
        elif "r" in mode:
            return io.BufferedReader(raw)
        else:
            return io.BufferedWriter(raw)
    else:
        # Text mode — wrap in appropriate buffered layer + TextIOWrapper
        encoding = kwargs.get("encoding") or "utf-8"
        errors = kwargs.get("errors")
        newline = kwargs.get("newline")
        if "+" in mode:
            buffered: io.BufferedIOBase = io.BufferedRandom(raw)
        elif "w" in mode or "a" in mode or "x" in mode:
            buffered = io.BufferedWriter(raw)
        else:
            buffered = io.BufferedReader(raw)
        return io.TextIOWrapper(
            buffered, encoding=encoding, errors=errors, newline=newline
        )


# Module-level singleton
_fd_table = VirtualFDTable()
