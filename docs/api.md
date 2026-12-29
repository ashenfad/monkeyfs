# API Reference

- [Context managers](#context-managers) -- `patch`, `suspend`
- [Filesystem implementations](#filesystem-implementations) -- `VirtualFS`, `IsolatedFS`, `ReadOnlyFS`, `MountFS`
- [Protocol & types](#protocol--types) -- `FileSystem`, `check_filesystem`, `FileMetadata`, `FileInfo`
- [Low-level](#low-level) -- `current_fs`
- [Patched functions](#patched-functions)
- [Known limitations](#known-limitations)

## Context managers

### `patch(fs)`

Activate filesystem interception. All stdlib file operations within the block route through `fs`. Patches are applied lazily on first call and remain inert (falling through to originals) outside the context:

```python
from monkeyfs import VirtualFS, patch

vfs = VirtualFS({})
with patch(vfs):
    with open("file.txt", "w") as f:
        f.write("hello")
```

Uses `contextvars` so concurrent async tasks each get their own filesystem. Nests correctly -- inner `patch()` blocks override the outer one and restore on exit. The `shutil` and `tempfile` shims are process-global rather than per-context and are reference counted: they stay applied while any `patch()` context is live anywhere in the process, and are restored when the last one exits (see [Known limitations](#known-limitations)).

### `suspend()`

Temporarily bypass interception and access the real filesystem:

```python
from monkeyfs import VirtualFS, patch, suspend

vfs = VirtualFS({})
with patch(vfs):
    with suspend():
        import os
        print(os.getcwd())  # actual working directory, not "/"
```

Useful for privileged functions that need host filesystem access while patching is active.

## Filesystem implementations

### `VirtualFS(state)`

In-memory virtual filesystem. `state` is any `MutableMapping[str, bytes]` -- a plain `dict`, a database-backed mapping, etc.

A state may also offer `get_many(*keys)`, returning a mapping of the keys that exist to their values -- kvgit worktrees do. A scan that reads many keys (the metadata behind `list()`, `list_detailed()`, directory checks and the size limit) then asks for them in one call, which over a networked store is one round trip instead of one per file. A mapping without it is read key by key, as before.

A mapping can also implement `keys_with_prefix(*prefixes)` to scope subtree listings and implicit directory checks to the requested path. Plain mappings work unchanged. See [scoped listings](scoped-listings.md) for the mapping contract, fallback and benchmark.

```python
vfs = VirtualFS({})
vfs.write("file.txt", b"content")
vfs.read("file.txt")          # b"content"
vfs.exists("file.txt")        # True
vfs.list("/")                  # ["file.txt"]
```

**Working directory:** a `VirtualFS` keeps its working directory in memory, starting at `/`, so the state holds files and their metadata and nothing else. `VirtualFS(state, persist_cwd=True)` keeps it in the state instead, under `VirtualFS.CWD_KEY` (`"__vfs_cwd__"`), read on every use, so it is saved, versioned and shared wherever the state is. Without `persist_cwd`, a key the state already holds there is ignored. Up to 0.2.10 every `VirtualFS` kept it in the state.

**Directory model:** Directories can be created explicitly with `mkdir()` or implicitly -- any file path like `a/b/file.txt` makes `a/` and `a/b/` visible to `isdir()`, `list()`, and `exists()`. The direct `vfs.write()` method auto-creates parent directories for convenience; patched `open()` does not (raises `FileNotFoundError` on missing parents, matching POSIX). `rmdir()` follows POSIX semantics -- fails on non-empty directories regardless of how they were created.

**An implicit directory exists like any other.** `mkdir(path)` and `makedirs(path, exist_ok=False)` raise `FileExistsError(EEXIST)` for anything `isdir()` reports true for, whether it was created by `mkdir()` or is there only because a file path passes through it. The two are not distinguishable through this interface -- `isdir()`, `list()` and `exists()` all answer the same for both -- so a caller that asked to be told about a directory that is already there is told. `exist_ok=True`, the default on `makedirs()`, is silent either way.

**Metadata storage:** Each path's `FileMetadata` is one state key, beside the blob it describes. A file's bytes live under `__vfs_<encoded path>` and its metadata under `__vfs_meta_<encoded path>`, with the same encoding on both, so a row and its blob are siblings. Directories created with `mkdir()` get a row of their own (`is_dir=True`); implicit directories have none.

The rule a versioned backing store depends on: **a row is written whenever, and only when, its blob is written or its metadata changes.** Two writers touching different files touch disjoint keys, so blobs and rows both merge key by key with nothing to reconcile afterwards. Nothing else rewrites a row.

Ask the filesystem for the scheme rather than reproducing it:

```python
key = vfs.metadata_key("data.csv")        # "__vfs_meta_MRQXIYJ..."
VirtualFS.is_metadata_key(key)            # True — a row, not a file
VirtualFS.path_for_metadata_key(key)      # "data.csv"
VirtualFS.META_PREFIX                     # "__vfs_meta_"
```

`metadata_key()` resolves relative paths against the CWD, exactly as the blob key does. `is_metadata_key()` and `path_for_metadata_key()` are classmethods, so a consumer enumerating a store's keys can use them without an instance.

**Migration from the single table:** monkeyfs 0.1.9 and earlier kept every path's metadata in one JSON blob under `__vfs_metadata__` (still named as `VirtualFS.METADATA_KEY`, now deprecated). A state written by those versions reads exactly as before: the table is consulted for any path that has no row. It is drained write by write -- writing a path stores its row and drops its table entry, and the key is deleted once the last entry is gone. Nothing migrates on open, because a read must not write. `get_metadata_snapshot()` merges both sources, the row winning where a path has both.

**Glob:** `glob()` matches by path segment, with the semantics `pathlib` has on Python 3.13+ and so the answers `IsolatedFS` gives for the same tree: `*`, `?` and `[...]` within one segment, `**` for zero or more directories (a trailing `**` includes the directory itself), hidden names included, and directories returned as well as files. Only the pattern's fixed leading directory, everything before the first segment with a wildcard, is listed. An absolute pattern answers in absolute paths; a relative one searches from the working directory and answers relative to it, naming the working directory itself `.`. Up to 0.2.6 it ran `fnmatch` over each file's whole path, so `*` crossed `/` and no directory matched (#38).

**Buffering:** Files opened for writing buffer all content in memory and persist to the backing state on `close()`. `flush()` is a no-op -- there is no incremental persistence. This matches how most in-memory filesystems work but differs from real filesystems where `flush()` pushes data to the OS. For the fd emulation layer (`os.open`/`os.write`), the same applies: content is flushed to VFS on `os.close()`, and a virtual fd loads the whole file into its buffer when it is opened -- one buffer serves its reads, its writes and that flush, so a virtual fd is not ranged the way `open(path, "rb")` is.

**A binary read is lazy.** `open(path, "rb")` returns a `LazyBinaryFile`: a seekable, readable stream that fetches through `read(path, offset, size)` as the reader asks, rather than an `io.BytesIO` over the whole file. The length comes from `stat()`, so `seek(-65536, os.SEEK_END)` reads nothing; blocks are 64 KiB, at most four held at once, and the block at the end of the file is short. A read of at least one block's worth skips the cache and issues a single ranged read of exactly the range asked for, so a reader that wants a megabyte costs one backend call rather than sixteen. `fileno()` gives one of the patch layer's descriptors under `patch()`, and raises `io.UnsupportedOperation` outside it (see the limits below).

What this buys: pyarrow reading two parquet columns of twenty seeks to the footer and to two column chunks and touches 8% of the file, and `pd.read_parquet(path, columns=[...])` hands it a monkeyfs file object. On a backend that can range natively (an HTTP endpoint, a remote store), only those bytes move. On `VirtualFS` the blob still crosses from a `MutableMapping` whole, so the saving there is in what is held and copied, not in what is fetched.

Because nothing is snapshotted at open, a file rewritten underneath an open reader is seen half-and-half, the way it would be through a real file descriptor. Text reads (`"r"`) and every write, append and update mode still materialize: a write is whole-file by the protocol's own design, and a text read would have to stitch a multi-byte character back together across a block boundary for nothing.

**Backing state ownership:** VirtualFS caches parsed metadata in memory for performance. The backing `MutableMapping` should be treated as owned by the VFS instance -- external mutations to the state while the VFS is active may not be reflected.

### `IsolatedFS(root)`

Real filesystem restricted to a root directory. All paths are resolved within the root; attempts to escape via `..` or symlinks raise `PermissionError`.

```python
isolated = IsolatedFS(root="/tmp/sandbox")
with patch(isolated):
    open("/etc/passwd")  # PermissionError
```

**Every path it hands back is virtual**, with the root reported as `/`: `realpath()`, `readlink()` and `list_detailed()` all answer in the filesystem's own namespace and never in the host's, so the root's real location is not readable out of a listing and what comes back is a path this filesystem accepts back. `list_detailed("/src")` names `/src/lib/util.py` and `list_detailed("src")` names `src/lib/util.py` -- the directory as it was asked for, joined with the entry -- the same values `VirtualFS` gives for the same tree. Reach for the real location deliberately through `fs.root`.

### `ReadOnlyFS(fs)`

Wraps any filesystem and enforces read-only access with an allowlist: the operations named as read-only are forwarded, and everything else raises `PermissionError`.

```python
from monkeyfs import VirtualFS, ReadOnlyFS

vfs = VirtualFS({})
vfs.write("data.csv", b"a,b,c")

ro = ReadOnlyFS(vfs)
ro.read("data.csv")       # b"a,b,c"
ro.write("x.txt", b"hi")  # PermissionError: Read-only filesystem
```

**Allowed operations** (`monkeyfs.readonly.READ_METHODS`): `open` (read modes), `read`, `stat`, `exists`, `isfile`, `isdir`, `islink`, `lexists`, `list`, `list_detailed`, `glob`, `getsize`, `realpath`, `samefile`, `readlink`, `resolve_path`, `get_metadata_snapshot`, `invalidate`, `access`, `getcwd`, `chdir`, `metadata_key`, `is_metadata_key`, `path_for_metadata_key`.

**Refused operations** (`monkeyfs.readonly.WRITE_METHODS`): `open` (write/append/exclusive/update modes), `write`, `write_many`, `remove`, `remove_many`, `mkdir`, `makedirs`, `rename`, `rmdir`, `replace`, `symlink`, `link`, `chmod`, `chown`, `truncate`, `utime`, and `MountFS`'s `mount` / `unmount`.

**Both lists are the protocol's, not the wrapper's.** They are re-exports of `READ_METHODS` and `WRITE_METHODS` in `monkeyfs.base`, assembled from the sets in [the protocol section](#filesystem-protocol) -- the same sets `MountFS` derives its forwarding from and the drift test checks the patch layer against. A method classified once therefore reaches all three; the arrangement where each kept its own list is what let `utime` through a read-only wrapper.

**Everything else is refused too.** An attribute on neither list -- a method a backend added, a data attribute such as `IsolatedFS.root` -- raises `PermissionError` naming it and saying which set to add it to. This is what keeps a backend from widening the wrapper's guarantee: a denylist forwards any mutating method it does not name, so `IsolatedFS` gaining `utime()` silently made `os.utime()` writable through a read-only wrapper. The cost is the inverse failure -- a genuinely read-only method that nobody classified is refused -- which is the right direction for a wrapper whose entire purpose is a guarantee.

**`chdir()` is a read.** It moves the filesystem's own working directory and stores nothing, and it is a required protocol method, so refusing it would break `os.chdir()` under every read-only mount.

**`access()`:** Returns `False` for `os.W_OK`, delegates for `os.R_OK` and `os.F_OK`. Over a filesystem with no `access()`, those modes raise `NotImplementedError`. Every other optional method is forwarded by attribute lookup, so `ReadOnlyFS` has one exactly when the filesystem it wraps does: `getattr(ReadOnlyFS(fs), "islink", None)` is `None` for an `fs` without `islink`.

**Private and dunder attributes are never forwarded**, so `copy`, `pickle` and `inspect` get the `AttributeError` they probe for. The wrapped filesystem stays reachable as `ro._fs` for callers that deliberately want past the wrapper.

### `MountFS(base, mounts=None, *, state=None)`

Routes filesystem operations to different backing filesystems based on path prefix. `base` handles all paths not covered by a mount. `mounts` is a dict mapping absolute path prefixes to filesystems.

```python
from monkeyfs import VirtualFS, MountFS, ReadOnlyFS

base = VirtualFS({})
chapters = VirtualFS({})
chapters.write("summary.md", b"# Chapter 1")

fs = MountFS(base, {"/chapters": ReadOnlyFS(chapters)})
fs.read("/chapters/summary.md")    # b"# Chapter 1"
fs.write("/app.py", b"print(1)")   # goes to base
fs.write("/chapters/x.md", b"no")  # PermissionError (read-only mount)
```

**Dynamic mounts:** `fs.mount("/data", some_fs)` and `fs.unmount("/data")`.

**CWD:** MountFS maintains its own working directory (default `"/"`). Relative paths are resolved against it before routing, and the filesystem that owns a path is handed it absolute, so a backend's own working directory never changes what a path names.

**`state`** keeps that working directory in a mapping instead of in memory, under `MountFS.CWD_KEY`, and reads it on every use. The key is the one a `VirtualFS` made with `persist_cwd=True` keeps its own under (`"__vfs_cwd__"`), so a composition handed such a base's state shares one working directory with it, persisted wherever that state is, and a change to the mapping from outside moves it. The path stored is the composition's, so it may lie inside a mount, a directory the base itself does not have. `chdir()` writes it only after the directory checks out.

```python
state = {}
base = VirtualFS(state)
fs = MountFS(base, {"/chapters": ReadOnlyFS(chapters)}, state=state)
fs.chdir("/chapters")
state["__vfs_cwd__"]               # "/chapters"
```

**Directory listing:** `list()` at a directory containing mount points merges entries from the base filesystem with mount-point names. Recursive listing includes contents of mounted filesystems.

**Glob:** `glob()` searches every mount the pattern can reach, not only the ones whose prefix the pattern starts with. The pattern's leading segments have to match the mount's prefix, with `*`, `?` and `[...]` matching one segment and `**` matching any number, and the mount is handed the rest relative to its root. So `/workspace/**/test_*.py` searches a mount at `/workspace/docs` for `/**/test_*.py`, and `/workspace/*/test_*.py` hands it `/test_*.py`. A mount's root and the directories on the way to it match too, as `list()` shows them, so `/workspace/*` names `/workspace/docs`. Each filesystem matches its own content with its own `glob`. `IsolatedFS`, `VirtualFS` and a mount without `glob` all match by segment, so a composition of them answers in one dialect. A `**` that carries into a mount is handed over with its zero-length match as a pattern of its own too, so a mount whose own `glob` needs a directory for a `**` (one that runs `fnmatch` over whole paths) still answers for the files at its root. Results are absolute paths, for a relative pattern too.

**Mount-point existence:** Mount prefixes (and their implicit parents) report as existing directories via `isdir()`, `exists()`, and `stat()`.

**Cross-mount rename:** Files are copied then removed. Directory renames across mount boundaries raise `OSError(errno.EXDEV)`, matching POSIX cross-device semantics.

**Nested mounts:** Supported. A mount at `/a/b` takes priority over `/a` for paths under `/a/b/`.

**Optional methods are forwarded, not dropped.** `MountFS` implements every name in `monkeyfs.base.FORWARDED_METHODS`, routing each by prefix, so composing a filesystem does not narrow it. `resolve_path()` answers in the composed namespace; `readlink()` puts the mount prefix back on a target the backend reports as absolute, which is why a backend must answer in its own namespace and never in the host's; `get_metadata_snapshot()` merges each mount's paths under its prefix and leaves out paths a mount shadows, so every path it reports is one an operation would route to the filesystem that reported it; `invalidate()` reaches every backend that keeps caches and skips those that do not.

**A mount without an optional read still answers it.** A mount can be any backend, including one with only the required reads, and `os.walk`, a recursive `glob` and `Path.rglob` all reach `islink` through it. Where the owning filesystem lacks a read (or raises `NotImplementedError` from it), `MountFS` derives the answer from the required reads, and raises `NotImplementedError` where the answer can't be derived. The fallbacks assume that a backend with no `islink` has no links, which is the patch layer's assumption too:

| method | without it on the mount |
|---|---|
| `getsize` | `stat(path).size` |
| `islink` | `False` |
| `readlink` | `OSError(EINVAL)` on an existing path, `FileNotFoundError` on a missing one; `NotImplementedError` if the backend has `islink` and says the path is a link |
| `samefile` | `True` for the same normalized path, `False` for a missing one; for two different paths, `False`, or `NotImplementedError` if the backend has `islink` (a link and its target are different paths) |
| `access` | `exists(path)` for `F_OK` and `R_OK`; `NotImplementedError` for a mode with `W_OK` or `X_OK`, which the reads can't answer. `ReadOnlyFS` still answers `False` for `W_OK` itself. |
| `glob` | Matched against a recursive `list()` of the pattern's fixed leading directory (everything before the first segment with a wildcard), with `pathlib`'s semantics as `IsolatedFS` has them on Python 3.13+: `*`, `?` and `[...]` within a segment, `**` for zero or more directories, hidden names included, directories as well as files. |

## Protocol & types

### `FileSystem` (Protocol)

Structural typing -- any object with the right methods works, no inheritance required. The patching layer checks at call time and raises `NotImplementedError` for anything missing.

`monkeyfs.base` holds the whole surface as frozensets, and everything else is derived from them: `ReadOnlyFS`'s allowlist, what `MountFS` forwards, and the drift test in `tests/test_protocol.py`, which parses `monkeyfs/patching/` and fails if a shim reaches for a name the sets do not declare -- or if the sets declare a name no shim reaches. The tables below are those sets written out.

**Required methods** (`REQUIRED_READ_METHODS`, `REQUIRED_WRITE_METHODS`) -- called unconditionally, so a backend without one cannot be patched. `isinstance(fs, FileSystem)` checks exactly these:

```python
stat(path) -> FileMetadata
exists(path) -> bool
isfile(path) -> bool
isdir(path) -> bool
list(path=".") -> list[str]
remove(path) -> None
mkdir(path, parents=False, exist_ok=False) -> None
makedirs(path, exist_ok=True) -> None
rename(src, dst) -> None
getcwd() -> str
chdir(path) -> None
```

**Optional methods** (`OPTIONAL_READ_METHODS`, `OPTIONAL_WRITE_METHODS`) -- probed rather than called, so a backend without them still patches; `NotImplementedError` is raised if the corresponding stdlib function is called but the method is missing:

```python
rmdir(path) -> None             # os.rmdir
islink(path) -> bool            # os.path.islink, os.scandir, os.lstat
utime(path, times) -> None      # os.utime, Path.touch
samefile(p1, p2) -> bool        # os.path.samefile
realpath(path) -> str           # os.path.realpath
getsize(path) -> int            # os.path.getsize
replace(src, dst) -> None       # os.replace
access(path, mode) -> bool      # os.access
readlink(path) -> str           # os.readlink
symlink(src, dst) -> None       # os.symlink
link(src, dst) -> None          # os.link
chmod(path, mode) -> None       # os.chmod, os.lchmod
chown(path, uid, gid) -> None   # os.chown
truncate(path, length) -> None  # os.truncate
read(path, offset=0, size=-1) -> bytes  # os.open, os.read (fd emulation)
write(path, content, mode="w")  # os.close, flushing a virtual fd
resolve_path(path) -> str       # os.open (fd table path resolution)
open(path, mode="r", **kwargs)  # open(); synthesized when absent
```

**`read()` is ranged.** `offset` counts from the start of the file and a negative one raises `ValueError` rather than clamping; a negative `size` reads to the end; a read starting at or past the end returns `b""`, and one running past the end is truncated there. The defaults are byte-for-byte the whole-file read, so a caller that names neither argument is unaffected -- but a backend that does not *accept* both raises `TypeError` the first time a file object asks for a range.

**`open()` is optional, and probed rather than required.** It is the one optional method whose absence costs nothing: a backend without one still gets a working `open()`, because the patch layer synthesizes a file object over `read`, `write` and `stat` -- `LazyBinaryFile` for a binary read, a buffered `VirtualFile` for text and every write mode. A backend that *has* an `open()` is asked for it instead, by the patch layer and by both wrappers, because a filesystem over real files can hand back a real file descriptor and a synthesized object cannot: `IsolatedFS.open()` returns an `io.open` handle over the resolved host path, where `fileno()`, streaming writes and `mmap` work natively.

### `check_filesystem(fs)`

The conformance kit, shipped in the package and stdlib-only, so writing a backend needs this library and nothing else:

```python
from monkeyfs import check_filesystem

check_filesystem(MyFileSystem())   # an empty one; it writes and cleans up
```

It exercises the required methods, directories and the working directory, `stat`/`list`/`read` over a written file, that a path is a file or a directory and never both (`write()` over a directory raises `IsADirectoryError`, and below a file `NotADirectoryError`), every ranged-read case (including the ones a backend that accepts `offset` and `size` and then ignores them fails), `rename`/`remove`, `os.walk`, a recursive `glob`, `os.path.getsize` and `os.path.islink` under `patch()` with the backend mounted under a `MountFS` (as it is and wrapped in `ReadOnlyFS`), and `open()` -- the backend's own where it has one, the synthesized one under `patch()` where it does not. It raises `AssertionError` on the first violation, naming the method and what was expected of it. Takes a scratch path as an optional second argument (default `/monkeyfs_conformance`), which must not already exist.

**Direct-use methods** (`DIRECT_READ_METHODS`, `DIRECT_WRITE_METHODS`) -- no stdlib shim dispatches to these, but callers reach for them and both wrappers forward them:

```python
glob(pattern) -> list[str]
list_detailed(path=".", recursive=False) -> list[FileInfo]
lexists(path) -> bool                       # os.path.lexists routes to exists()
get_metadata_snapshot() -> dict[str, FileMetadata]
stat_many(paths) -> dict[str, FileMetadata]  # stored rows only
invalidate() -> None
read_many(paths) -> dict[str, bytes]      # files only; one get_many on VirtualFS
write_many(files) -> None
remove_many(paths) -> None
```

**Key-scheme methods** (`KEY_SCHEME_METHODS`) -- `metadata_key`, `is_metadata_key`, `path_for_metadata_key` describe one backend's storage layout. They read nothing, so `ReadOnlyFS` forwards them; they compose with nothing, so `MountFS` does not.

`utime()` keeps the `(path, times)` signature above even though `os.utime()` is reached almost entirely through `ns=` -- `shutil.copystat()`, and with it `copy2()` and `copytree()`, calls `os.utime(dst, ns=(atime_ns, mtime_ns))` and never passes `times`. The `ns` pair is converted to seconds at the patch boundary instead of being handed to the backend, so a backend written to the interface above needs no change. The conversion goes through a float, which resolves to roughly 240ns for a present-day timestamp; no in-tree backend stores finer than that in any case (`VirtualFS` keeps an ISO-8601 string, `IsolatedFS` forwards `times` to the host `os.utime()`).

### termish compatibility

`VirtualFS`, `IsolatedFS`, `ReadOnlyFS`, and `MountFS` all satisfy the [termish](https://github.com/ashenfad/termish) `FileSystem` protocol, which covers direct-use methods (`read`, `write`, `list_detailed`, `glob`, etc.) beyond the patching surface above. This means any can be passed directly to termish's terminal interpreter for shell command execution over the virtual filesystem.

The two protocols are the same sixteen methods with the same signatures, ranged `read` included, and the agreement runs both ways: a termish-shaped filesystem needs no `open()` to be patchable here, because monkeyfs synthesizes one over its `read`/`write`/`stat`. Neither library imports the other -- a shared package would cost both their zero-dependency line for twenty lines of protocol -- so the agreement is held by tests on both sides, of which `check_filesystem()` is this one's half.

### `FileMetadata`

Dataclass returned by `stat()`. Fields: `size`, `created_at`, `modified_at`, `is_dir`, `sha256`. Also exposes `os.stat_result`-compatible properties (`st_size`, `st_mode`, `st_mtime`, etc.).

`VirtualFS` records the lowercase SHA-256 hex digest of the complete file bytes on every write, including appends and batch writes. Directories, older files and backends without digests return `None`. Reading old rows leaves them untouched. Upgrade readers before writing new rows because older versions may ignore rows containing `sha256`.

`stat_many(paths)` returns stored rows under the original path spellings. It omits missing rows and implicit directories. It batches uncached rows via `get_many` when available and never fetches file contents or lists the tree. `MountFS` skips synthetic directories and backends without this method. A missing row alone cannot establish whether a file exists.

### `FileInfo`

Dataclass for UI display. Fields: `name`, `path`, `size`, `created_at`, `modified_at`, `is_dir`.

`path` is the queried directory joined with the entry's path relative to it, so `list_detailed("/src", recursive=True)` names `/src/lib/util.py` and `list_detailed("src", recursive=True)` names `src/lib/util.py`. `name` is the basename either way. Every backend answers the same, so a path out of a listing can be read, passed back in, or shown, whichever filesystem produced it.

### `LostWriteError`

An `OSError` raised to `sys.unraisablehook` when a buffered file that was never closed fails to save at garbage collection. `filename` is the file's path, `errno` is the failure's (`EIO` when it has none), and `__cause__` is the exception the save raised. See the known limitation below.

## Low-level

### `current_fs`

The `contextvars.ContextVar` holding the active filesystem (or `None`). This is what `patch()` sets and `suspend()` clears. Useful for inspecting the current state:

```python
from monkeyfs import current_fs

current_fs.get()  # None (no patching active)
```

## Patched functions

| Module | Functions |
|--------|-----------|
| `builtins` / `io` | `open` |
| `os` | `listdir`, `scandir`, `remove`, `unlink`, `mkdir`, `makedirs`, `rmdir`, `rename`, `replace`, `stat`, `lstat`, `getcwd`, `chdir`, `utime`, `getenv`, `access`, `readlink`, `symlink`, `link`, `chmod`, `lchmod`, `chflags`, `lchflags` (last three BSD/macOS), `chown`, `truncate`, `listxattr`, `getxattr`, `setxattr`, `removexattr` (Linux), `open`, `read`, `write`, `close`, `fstat`, `lseek` |
| `os.path` | `exists`, `isfile`, `isdir`, `islink`, `lexists`, `samefile`, `realpath`, `abspath`, `getsize`, `expanduser`, `expandvars` |
| `pathlib` | `Path.touch`; `_NormalAccessor` (3.10) -- every captured reference on it: `stat`, `lstat`, `scandir`, `open`, `unlink`, `rmdir`, `rename`, `mkdir`, `listdir`, `getcwd`, `chmod`, `replace`, `link`, `symlink`, `readlink`, `expanduser`, `realpath`; `Path._globber` (3.13+) |
| `glob` | `_StringGlobber` (3.13+) |
| `fcntl` | `fcntl`, `flock`, `lockf` (no-op under VFS; Posix only) |
| `shutil` | Optimization flags disabled while any `patch()` context is live, to force string-path code paths (reference counted across overlapping contexts) |
| `tempfile` | `tempdir` reset while any `patch()` context is live so temp paths resolve inside VFS (reference counted); `_TemporaryFileCloser` unlink re-bound for `delete=True` cleanup |

## Known limitations

- **`bytes` path results** -- `open()` and `os.open()` accept `bytes` and `os.PathLike` paths and normalize them with `os.fsdecode()` before routing to the filesystem. Operations that *return* paths (`os.listdir()`, `os.scandir()`, `os.readlink()`) return `str` regardless of the argument type, where the stdlib would return `bytes` for a `bytes` argument.
- **No host directory fds** -- Read-only opens on safe system paths pass through to the host, but `os.open()` on a *directory* raises `IsADirectoryError` while `patch()` is in effect. A directory fd's only real use is as a `dir_fd` (unsupported, below), and a real kernel handle to a host directory outlives the check that granted it. Use `os.listdir()` / `os.scandir()`, which are virtualized and keep the safe-path fallback. File reads are unaffected. The file descriptors those reads hand out are for reading: `os.fchmod()` and `os.fchown()` through one raise `OSError(EROFS)`. A real descriptor from a backend's own `open()` (`IsolatedFS`) answers to the filesystem it was opened through, so under `ReadOnlyFS` the same calls are refused as `os.chmod()` and `os.chown()` on the path are. A duplicate made with `os.dup()` or `os.dup2()` answers the same way. This holds for the Python-level calls only: a real descriptor is a kernel capability, and code that reaches a raw syscall with it -- `ctypes`, a C extension, a subprocess it is passed to -- is not governed by monkeyfs. Keeping such code away from those descriptors is the job of whatever runs it (sandtrap's policy, OS-level isolation).
- **`dir_fd` is unsupported** -- A `dir_fd` (or `src_dir_fd` / `dst_dir_fd`) names a host directory, so the operation would resolve against the real filesystem no matter what the active filesystem says. While `patch()` is in effect, passing one raises `OSError(errno.ENOTSUP)` rather than escaping the filesystem or silently retargeting the call. Outside `patch()`, `dir_fd` behaves normally. Code that probes `os.supports_dir_fd` and falls back to path-based resolution will work unchanged.
- **`shutil` / `tempfile` shims are process-global** -- The active filesystem is per-context, but the shims that keep `shutil` and `tempfile` on their string-path code paths are module attributes those modules read for themselves, so they cannot be scoped to a context. They are reference counted instead: applied while *any* `patch()` context is live and restored when the last one exits. So code running outside `patch()` -- another thread, or a `suspend()` block -- sees them too while some other context is patched, which makes `shutil.rmtree()` on a host path take the slower string-path route. And `tempfile.tempdir` is a single slot, so concurrent contexts share whichever value `tempfile.gettempdir()` resolved first; the path itself still routes through each context's own filesystem.
- **`os.scandir()` entries are snapshots** -- `os.scandir()` yields a stand-in for `os.DirEntry`, not the real thing. Like the real one it answers from values captured when the entry was produced and never re-consults the filesystem, so a tree that changes mid-iteration is described as it was. `is_dir()`, `is_file()` and `is_symlink()` are faithful, and `follow_symlinks=False` is honored: a symlink is not a directory or a file, which is what keeps `shutil.rmtree()` from recursing through a link. Three gaps remain: `is_junction()` is always `False` (a junction is a Windows NTFS construct, and no backend has one), `inode()` is always `0`, and `isinstance(entry, os.DirEntry)` is `False` -- `os.DirEntry` cannot be subclassed, so stdlib fast paths keyed on that check take their generic branch instead.
- **`lstat` results are synthesized** -- No backend exposes an `lstat()`, so `os.lstat()`, `os.stat(follow_symlinks=False)`, `Path.is_symlink()` and `DirEntry.stat(follow_symlinks=False)` build the answer for a symlink from the link and its target: the file type is `S_IFLNK` and `st_size` is the length of the target string, but the timestamps, uid and gid are the *target's*, since the link's own are unreachable. Permission bits are `0o777`, as on Linux. When the target cannot be read at all -- a link out of the sandbox, a backend with no `readlink()` -- these fall back to following the link, so confinement errors still surface. A backend that does not implement `islink()` reports no links at all, and every entry describes its target.
- **`os.chflags()` and `os.lchflags()` refuse** -- BSD file flags are not part of the `FileSystem` protocol, so while `patch()` is in effect both raise `OSError(errno.ENOTSUP)` rather than taking a virtual path to the host. `shutil.copystat()` -- and with it `copy2()` and `copytree()` -- tolerates exactly that errno and carries on. Both functions exist on BSD/macOS only.
- **`os.utime(follow_symlinks=False)` refuses on a symlink** -- The flag means "stamp the link, not its target", and no backend exposes an `lutime()`, so the link's own timestamps are unreachable. Following the link instead would write to the very file the flag exists to protect, so while `patch()` is in effect the call raises `OSError(errno.ENOTSUP)` -- the same answer, for the same reason, as `dir_fd`. The refusal is narrow: it fires only when the flag is `False` *and* the path is a symlink, so ordinary `os.utime()` calls are unaffected. `shutil` never reaches it, because the patched `os.utime` is deliberately left out of `os.supports_follow_symlinks` and `copystat()` substitutes a no-op for anything missing from that set.
- **`os.chmod(follow_symlinks=False)` and `os.lchmod()` refuse on a symlink** -- Both mean "the link's own mode, not its target's", and no backend exposes an `lchmod()`, so the link's permission bits are unreachable; following the link instead would rewrite the mode of the very file the flag exists to protect. While `patch()` is in effect the call raises `OSError(errno.ENOTSUP)`, the same answer `os.utime(follow_symlinks=False)` and `dir_fd` get. The refusal is narrow -- the path must actually be a link -- so `os.chmod()` and `os.lchmod()` on a plain file behave normally. `pathlib.Path.lchmod()` is defined as `chmod(mode, follow_symlinks=False)`, so it lands here too, on every platform. `shutil.copystat()` never trips it (the patched `os.chmod` is deliberately left out of `os.supports_follow_symlinks`), but `shutil.copymode(src, dst, follow_symlinks=False)` between two symlinks does: it calls `os.lchmod()` with no error handling at all in CPython 3.10-3.14, so the `ENOTSUP` surfaces to the caller rather than a mode change being silently dropped. On Linux, where `os.lchmod` does not exist, `copymode()` skips that branch entirely.
- **Extended attributes are absent, not forwarded** -- The xattr family is Linux-only, and no backend stores extended attributes. While `patch()` is in effect, `os.listxattr()` returns `[]` -- the file genuinely has none -- `os.getxattr()` raises `OSError(errno.ENODATA)`, and `os.setxattr()` / `os.removexattr()` raise `OSError(errno.ENOTSUP)` so a write fails loudly instead of being silently dropped. None of them looks at the host, so a virtual path never reaches a real file. `shutil.copystat()` (and `copy2()`, `copytree()`) and `pathlib.Path.copy()` tolerate exactly these errnos and carry on.
- **Delayed writes on VirtualFS.** If an unclosed buffered file reaches garbage collection after another write, removal or rename of its path on the same `VirtualFS`, the finalizer discards the stale buffer and emits a `ResourceWarning`. An explicit close still saves a dirty buffer. Call `invalidate()` after changing the backing store externally. It also retires pending implicit saves for all paths. Separate instances and arbitrary backends do not share this tracking.
- **A failed save at garbage collection is reported, not raised** -- A write-mode file monkeyfs buffers in memory (`VirtualFile`, which `VirtualFS` and every backend without its own `open()` hand out) that is never closed saves its content when it is finalized, as a real file does, and an exception there cannot reach the code that wrote it. Instead the finalizer raises `monkeyfs.LostWriteError`, an `OSError` whose `filename` is the file's path and whose `__cause__` is what the save raised, and Python hands it to `sys.unraisablehook` (by default a line on stderr). An embedder that wants such a loss to fail the work can install a hook that looks for this type. It is not reported while the interpreter shuts down, or when an explicit `close()` already raised the failure. A file from `os.fdopen()` over a virtual fd is finalized by the `io` module instead, which before Python 3.13 discards a failed close outside development mode.
- **A write-mode `os.open()` under `ReadOnlyFS` is refused at `os.close()`** -- The fd table buffers a virtual fd in memory and calls `fs.write()` only when the fd is closed or `os.fsync()`ed, so `os.open(path, os.O_WRONLY)` on an existing file succeeds and `os.write()` into it appears to, while the `PermissionError` arrives at `os.close()`. No content reaches the wrapped filesystem, but code that never closes the fd never sees the refusal. `builtins.open()` in a write mode, and `os.open()` with `O_CREAT` on a new path, are both refused at the call itself.
- **`os.path.realpath(strict=True)` checks the final path only** -- No backend resolves a path component by component; each answers with the canonical form of the whole string. While `patch()` is in effect, strict resolution is therefore an existence check on the result: the path resolves, and `FileNotFoundError(errno.ENOENT)` is raised if nothing is there -- which is also the answer for a path outside the filesystem, since nothing exists there from the caller's side. What the stdlib would additionally report is an error met partway along, such as a non-directory used as one or a symlink loop; no backend can produce either. Existence is decided by the patched `os.path.exists()`, so a safe system path readable through the host passthrough resolves strictly rather than being reported missing. `strict=os.path.ALLOW_MISSING` (3.13.4+) means "strict, except that a missing path is not an error" -- which is what the unchecked resolution already gives -- so it returns the resolved path. `pathlib.Path.resolve(strict=True)` routes here on every supported version.
- **A synthesized file object's file descriptor is the patch layer's, not the kernel's** -- Under `patch()`, `fileno()` on the file objects monkeyfs builds over a backend's `read`/`write` returns a descriptor from the same table `os.open()` uses. The patched `os.fsync()` and `os.fdatasync()` accept it and save the file's buffer through the backend's `write()` now, keeping the file open; the patched `os.fstat()`, `os.fchmod()` and `os.close()` accept it too, and `os.close()` only releases the number. That is what atomic savers need -- docx and pptx fsync a reopened temp file before replacing the destination. `mmap.mmap()` accepts it for a mapping that reads (`ACCESS_READ`, or no `PROT_WRITE`) or a private one (`ACCESS_COPY`), and fills it with a copy of the file as it is then, so the whole range is read into memory. A mapping that would write to the file raises `PermissionError`. pandas maps a CSV of a few megabytes this way. `os.read()`, `os.write()`, `os.lseek()` and `os.fdopen()` refuse it with `EBADF`, and so does anything else that hands it to the kernel, such as a C library. Those got `io.UnsupportedOperation` before, which is also an `OSError`, so callers that catch `OSError` and fall back still do. Pillow doesn't, so it alone still gets `io.UnsupportedOperation`, and writes the image through `write()`. The bytes live in a state mapping, not in a file the kernel knows about. Outside `patch()` none of those calls are patched, and `fileno()` raises `io.UnsupportedOperation`. A backend with real files behind it can do better and is asked to: `IsolatedFS.open()` returns a real `io.open` handle, where `fileno()`, streaming writes, files larger than memory and `mmap` all work.
- **C-level syscalls** -- Libraries that call the OS directly from C extensions (e.g. SQLite) bypass Python-level patches entirely. Only Python-level file operations are intercepted.
- **`fcntl` locking** -- `fcntl`, `flock`, and `lockf` are no-ops under VFS since virtual files have no real file descriptors. Code that depends on advisory locking semantics will not see contention.
