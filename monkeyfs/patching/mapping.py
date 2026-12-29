"""``mmap.mmap`` for the descriptors monkeyfs hands out.

``fileno()`` on a file object monkeyfs built, and the patched ``os.open()``,
return a number from the patch layer's own table. ``mmap.mmap`` gives its
descriptor to the kernel, which refuses that number with ``EBADF``, so a
library that maps a file it opened with ``open()`` failed on a file that was
there. pandas does that for any CSV of a few megabytes.

A mapping for reading, or a private one (``ACCESS_COPY``), gets a copy of the
file in anonymous memory. One that would write to the file is refused, since
nothing would carry the changes back. Every other descriptor goes to the real
``mmap.mmap``.
"""

from __future__ import annotations

import errno
import mmap as _module
import sys
from typing import Any

from .core import _in_vfs_operation
from .fdtable import _fd_table

_real = _module.mmap

#: How much of a file is fetched at a time.
_CHUNK = 8 << 20

_PARAMETERS = (
    ("tagname", "access", "offset")
    if sys.platform == "win32"
    else ("flags", "prot", "access", "offset")
)


class _Meta(type):
    """``isinstance(x, mmap.mmap)`` is still true of a real mapping: one of a
    real file, or one made before the patch."""

    def __instancecheck__(cls, obj: Any) -> bool:
        return isinstance(obj, _real if cls is mmap else ()) or (
            type.__instancecheck__(cls, obj)
        )

    def __subclasscheck__(cls, sub: type) -> bool:
        return (cls is mmap and issubclass(sub, _real)) or (
            type.__subclasscheck__(cls, sub)
        )


class mmap(_real, metaclass=_Meta):
    __doc__ = _real.__doc__

    _readonly = False
    _file_size: int | None = None

    def __new__(cls, fileno: int, length: int, *args: Any, **kwargs: Any) -> Any:
        if not (isinstance(fileno, int) and _fd_table.is_virtual(fileno)):
            # a plain call makes a plain mapping
            kind = _real if cls is mmap else cls
            return _real.__new__(kind, fileno, length, *args, **kwargs)

        options = dict(zip(_PARAMETERS, args))
        if len(args) > len(_PARAMETERS) or options.keys() & kwargs.keys():
            raise TypeError("mmap() got too many arguments")
        # trackfd is about keeping a descriptor there is none of
        if unknown := kwargs.keys() - {*_PARAMETERS, "trackfd"}:
            raise TypeError(f"mmap() got an unexpected argument {min(unknown)!r}")
        options.update(kwargs)
        offset = options.get("offset", 0)
        readonly = _wants_only_to_read(options)

        content, size = _source(fileno)
        if size == 0:
            raise ValueError("cannot mmap an empty file")
        if length < 0:
            raise OverflowError("memory mapped length must be positive")
        if offset < 0:
            raise OverflowError("memory mapped offset must be positive")
        if offset % _module.ALLOCATIONGRANULARITY:
            raise OSError(errno.EINVAL, "Invalid argument")
        if offset >= size:
            raise ValueError("mmap offset is greater than file size")
        length = length or size - offset
        if offset + length > size:
            raise ValueError("mmap length is greater than file size")

        self = _real.__new__(cls, -1, length, access=_module.ACCESS_COPY)
        at = 0
        while at < length:
            chunk = content(offset + at, min(_CHUNK, length - at))
            if not chunk:
                break  # the file is shorter than stat() said
            _real.__setitem__(self, slice(at, at + len(chunk)), chunk)
            at += len(chunk)
        self._readonly = readonly
        self._file_size = size
        return self

    def size(self) -> int:
        """The size of the file, which may be larger than the mapping."""
        return super().size() if self._file_size is None else self._file_size

    def _check_writable(self) -> None:
        if self._readonly:
            raise TypeError("mmap can't modify a readonly memory map.")

    def __setitem__(self, index: Any, value: Any) -> None:
        self._check_writable()
        super().__setitem__(index, value)

    def write(self, data: Any) -> int:
        self._check_writable()
        return super().write(data)

    def write_byte(self, byte: int) -> None:
        self._check_writable()
        super().write_byte(byte)

    def move(self, dest: int, src: int, count: int) -> None:
        self._check_writable()
        super().move(dest, src, count)

    if sys.version_info >= (3, 12):
        # before 3.12 a class can't answer for its buffer, so a view of a
        # read-only mapping is writable there. It is still a private copy.
        def __buffer__(self, flags: int) -> memoryview:
            view = super().__buffer__(flags)
            return view.toreadonly() if self._readonly else view


mmap.__module__ = _real.__module__


def _wants_only_to_read(options: dict[str, Any]) -> bool:
    """Whether a mapping is read-only (or else private); one that would write
    to the file is refused."""
    access = options.get("access", _module.ACCESS_DEFAULT)
    if access == _module.ACCESS_READ:
        return True
    if access == _module.ACCESS_COPY:
        return False
    if access == _module.ACCESS_DEFAULT and sys.platform != "win32":
        prot = options.get("prot", _module.PROT_READ | _module.PROT_WRITE)
        if not prot & _module.PROT_WRITE:
            return True
        if options.get("flags", _module.MAP_SHARED) & _module.MAP_PRIVATE:
            return False
    raise PermissionError(
        errno.EACCES,
        "a writable memory map is not available: the file has no disk file "
        "behind it to map. Map it with ACCESS_READ, or write to the file",
    )


def _source(fd: int) -> tuple[Any, int]:
    """How to read a range of a descriptor's file, and its size. What was
    written through the descriptor and not yet saved is part of it."""
    entry: Any = _fd_table.entry(fd)
    buffered = None
    if hasattr(entry, "buffer"):  # from os.open()
        if not entry.readable:
            raise PermissionError(errno.EACCES, "Permission denied")
        buffered = entry.buffer.getvalue()
    else:  # from a file object's fileno()
        handle = entry.handle()
        if hasattr(handle, "_content"):
            if "r" not in handle._mode and "+" not in handle._mode:
                raise PermissionError(errno.EACCES, "Permission denied")
            buffered = handle._content()
    if buffered is not None:
        view = memoryview(buffered)
        return lambda at, count: view[at : at + count], len(buffered)

    def ranged(at: int, count: int) -> bytes:
        token = _in_vfs_operation.set(True)
        try:
            return entry.fs.read(entry.path, at, count)
        finally:
            _in_vfs_operation.reset(token)

    token = _in_vfs_operation.set(True)
    try:
        return ranged, entry.fs.stat(entry.path).size
    finally:
        _in_vfs_operation.reset(token)
