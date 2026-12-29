# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.5] - 2026-12-29

### Fixed
- **`mmap.mmap` reads a file of the active filesystem.** `fileno()` on a file object monkeyfs built gives a number the kernel doesn't know, so mapping one failed with `EBADF`. Since 3.1 pandas maps any CSV of a few megabytes, and `pd.read_csv` failed on it. A mapping for reading, or a private one, now gets a copy of the file. One that would write to the file raises `PermissionError`.

## [0.4.4] - 2026-12-29

### Security
- **`tarfile`, `bz2` and `tokenize` open files through the active filesystem.** Each keeps the `open()` it saw when it was imported, so one imported before the first `patch()` went on opening the host's files: `tarfile.open(path, "w")` overwrote one, `bz2.open(path)` read one, and neither saw the filesystem's own files. `backports.tarfile` had the same fault and is covered. `gzip`, `lzma` and `zipfile` were not affected.

## [0.4.3] - 2026-12-28

### Fixed
- **The patched `open()` takes the builtin's arguments, by position or by keyword.** `open(path, mode="w")` raised `TypeError: got multiple values for argument 'mode'` on every filesystem, and `open(file=path)` was refused. `encoding`, `errors`, `newline` and `buffering` given by position were dropped, so on `IsolatedFS` `Path.write_text(text, encoding="latin-1")` wrote UTF-8.
- **Pillow saves to a synthesized file again.** Since `fileno()` began to return a descriptor under `patch()`, Pillow's C encoders wrote to that number, and saving a GIF, JPEG, BMP, TIFF, PPM, TGA or PDF failed with `EBADF`. Pillow now gets `io.UnsupportedOperation` and writes through the file object. Other callers still get the descriptor.

## [0.4.2] - 2026-12-20

### Changed
- `VirtualFS.isdir()`, missing-path checks and single-file creates use the optional `keys_with_prefix` hook for implicit directories. Multi-file writes still share directory discovery (#71).

## [0.4.1] - 2026-12-20

### Changed
- `VirtualFS.list()` and `list_detailed()` use an optional `keys_with_prefix` mapping method for subtree listings. Other mappings scan keys once and filter before fetching metadata (#69).

## [0.4.0] - 2026-12-19

### Added
- `VirtualFS` stores a SHA-256 digest of the file bytes on write. `stat_many(paths)` reads selected metadata rows without fetching file contents (#68).

### Storage compatibility
- Upgrade all readers before writing the new format. Older readers may ignore rows containing `sha256`. Existing files remain readable with `sha256=None` until rewritten.

## [0.3.3] - 2026-12-19

### Changed
- `VirtualFS.isdir` and `exists` look up known files and explicit directories without scanning the backing store. On mappings with `get_many`, `write_many` batches metadata reads for the target paths and their ancestors (#65).

## [0.3.2] - 2026-12-18

### Changed
- Overwriting or appending to an existing file with `VirtualFS.write` no longer makes the next directory lookup scan every file in the backing store (#63).

## [0.3.1] - 2026-12-12

### Fixed
- An unclosed file on `VirtualFS` can no longer overwrite a later edit or recreate a deleted file when garbage collection finally runs.

## [0.3.0] - 2026-12-05

### Changed
- **Breaking: a `VirtualFS` keeps its working directory in memory** (ashenfad/nontainer#381). It starts at `/`, and `chdir()` writes nothing to the state, so the state holds files and metadata only. `VirtualFS(state, persist_cwd=True)` keeps it in the state under `CWD_KEY`, as every `VirtualFS` did before.

## [0.2.10] - 2026-11-05

### Added
- **`MountFS(base, mounts, state=...)` keeps its working directory in a mapping** (ashenfad/nontainer#310). It is stored under `MountFS.CWD_KEY`, which is `VirtualFS`'s own key, and read on every use. Give the composition its base `VirtualFS`'s state and the two share one working directory, which persists wherever that state does, a versioned store's commits included. The stored path is the composition's own, so it can lie inside a mount. Without `state`, the working directory stays in memory, as before.

### Fixed
- **`MountFS` hands the base filesystem absolute paths** (ashenfad/nontainer#310). It handed it the path with the leading slash stripped, which a `VirtualFS` resolves against its own working directory. A base whose working directory was anywhere but `/` therefore read and wrote the wrong paths: from `/app`, `fs.read("/readme.txt")` looked for `/app/readme.txt`, and `fs.chdir("/app")` failed. A user of `MountFS` had to keep the base at `/`, so a composition over a persisted `VirtualFS` could never persist its working directory.

## [0.2.9] - 2026-10-27

### Added
- **`os.fsync`, `os.fdatasync` and `os.fchmod` work on virtual descriptors** (ashenfad/nontainer#292, #53). A sync saves the descriptor's writes through the backend's `write()` and keeps it open; they reached the OS before and failed with `EBADF`.
- **`fileno()` on monkeyfs's own file objects gives a descriptor under `patch()`** (#53). It works with the calls above, plus `os.fstat` and `os.close`; anything that hands it to the kernel (`mmap`, a C library) gets `EBADF` where it got `io.UnsupportedOperation`. Outside `patch()` it still raises `io.UnsupportedOperation`.

### Fixed
- **`os.fchmod` and `os.fchown` through a real descriptor answer to the filesystem** (#54). A read of a safe system path, and a backend's real file objects (`IsolatedFS`), hand out kernel descriptors, and these calls through one changed the host file directly: a site-packages file's mode under any `patch()`, or a file under `ReadOnlyFS(IsolatedFS(...))`. A safe-path descriptor now refuses them with `EROFS`, and a backend's goes through its filesystem's `chmod`/`chown`. A duplicate from `os.dup`/`os.dup2` answers the same way. Raw syscalls on the descriptor (ctypes, C extensions) are not covered.
- **`VirtualFS.link` answers like link(2)** (ashenfad/nontainer#292, #53). An existing destination is `FileExistsError` rather than overwritten, and the new name keeps the source's times.
- **`os.open` names the right file from a working directory other than `/`** (ashenfad/nontainer#292, #52). The fd table kept `VirtualFS`'s slashless key form of the path and resolved it against the working directory again, so from `/work` a file created as `/work/x` landed at `/work/work/x`, an existing one was not found, and `tempfile` found no usable temporary directory.

## [0.2.8] - 2026-10-16

### Fixed
- **`VirtualFS` reaches its backing state with interception suspended** (#47). A state that does its own file I/O, such as a disk store keeping large values in files, was routed into the `VirtualFS` under `patch()`, so those values read as missing.
- **A file closed by garbage collection reports a save that fails** (ashenfad/sandtrap#73). `VirtualFile`'s finalizer discarded the failure; it now raises the new `LostWriteError` (an `OSError` naming the file, chained to the cause) to `sys.unraisablehook`, except during interpreter shutdown.

## [0.2.7] - 2026-10-13

### Fixed
- **A mount with only the required reads survives `os.walk`, `glob` and `os.path.getsize`** (#33). `MountFS` defines every optional read and passed each one to the filesystem that owns the path, whether or not that filesystem had it. A mounted backend with just `exists`, `isdir`, `isfile`, `list`, `read` and `stat`, bare or wrapped in `ReadOnlyFS`, therefore failed with `AttributeError` as soon as stdlib code reached one: `os.walk`, `glob.glob(..., recursive=True)`, `Path.rglob` and `os.path.islink` all ask `islink`, and `os.path.getsize` asks `getsize`. The protocol promises that a missing optional method raises `NotImplementedError` only for the call that needs it. Behind a `MountFS` it now does, and where the answer follows from the required reads, `MountFS` gives that answer instead: `getsize` is `stat().size`, `islink` is `False`, `readlink` raises `OSError(EINVAL)` (`FileNotFoundError` on a missing path), `samefile` compares normalized paths, `access` answers `F_OK` and `R_OK` with `exists()`, and `glob` matches the pattern against a recursive `list()` of its fixed leading directory, with the `pathlib` semantics `IsolatedFS` has on Python 3.13+ (`*` within a segment, `**` across directories, hidden names included). That last one is what nontainer's `ws-pytest` hit, looking for test files under an object mount. The link fallbacks assume a backend with no `islink` has no links, as the patch layer already does; on a backend that has `islink`, `samefile` on two different paths and `readlink` on a link raise `NotImplementedError` instead. `access` with `W_OK` or `X_OK` raises it too, since the reads can't say whether a path is writable or executable. A backend method that raises `NotImplementedError` gets the same fallback as a missing one.
- **`VirtualFS` refuses to make a path a file and a directory at once** (#34). `write`, `write_many` and `rename` onto a directory succeeded, so the path became a file while still listing its children: `isfile` and `isdir` both said yes, and `list(recursive=True)` named `x` and `x/f` under the file `x`. nontainer's ws-git checkout hit it going back from a commit where `x/` held an empty directory to one where `x` is a file. A real filesystem refuses both directions, and `IsolatedFS` does, because the OS does. `VirtualFS` now gives the same answers:
  - `write`, `write_many` and `open()` in a `w`, `a` or `r+` mode (directly or under `patch()`, through `open()`, `Path.write_text` or `os.open`) onto a directory raise `IsADirectoryError`. Exclusive creation (`x`) over one is still `FileExistsError`.
  - A path below a file raises `NotADirectoryError` (ENOTDIR): `write`, `write_many`, `open()`, `mkdir` and `makedirs`. `write_many` took one before; `write` and `makedirs` raised `FileExistsError`, and `mkdir` and `open()` `FileNotFoundError`. `makedirs` and `mkdir` onto the file itself are still `FileExistsError`. **A caller catching `FileExistsError` from `makedirs` for a file further up the path** now gets `NotADirectoryError`, as it does from `os.makedirs`.
  - `write_many` checks every path before it writes any, including a batch that writes `x` and `x/f` together, so a refused batch writes nothing.
  - `rename` follows rename(2), as `os.rename` does on `IsolatedFS`: a file onto a directory is `IsADirectoryError`, a directory onto a file `NotADirectoryError`, a directory onto a non-empty directory `OSError(ENOTEMPTY)`, and a directory into itself `OSError(EINVAL)`. A directory onto an empty directory replaces it. The answers don't depend on the platform: a file onto the directory holding it is `IsADirectoryError`, as rename(2) names it and macOS answers, where Linux's `os.rename` raises `ENOTEMPTY`. Renaming a file onto itself used to delete it, as it wrote the file and then removed the source; it now changes nothing. A missing parent of the destination is still created, where `os.rename` raises `FileNotFoundError`.

  The synthesized `open()` every backend without one gets refuses the same way, as does `MountFS` for a directory it shows on the way to a mount, which the filesystem owning the path may not hold: a write there used to land in the base as a file. `IsolatedFS.write` just below a file raised `FileExistsError` from creating the parent, and now raises `NotADirectoryError`, as it already did deeper down.
- **`MountFS.glob` searches every mount a pattern reaches** (#36). It searched a mount only when the pattern started with the mount's prefix, so `/workspace/**/test_*.py` with a mount at `/workspace/docs` returned the base's matches and nothing from the mount, while `os.walk`, `list(recursive=True)` and termish's `find` all descend into it. nontainer's `ws-pytest` and `ws-vitest` find test files that way, so a bare `ws-pytest` from the workspace root missed every test inside a mount. A mount is now searched when the pattern's leading segments match its prefix, with `*`, `?` and `[...]` matching one segment and `**` any number, as pathlib (and so `IsolatedFS`, and #33's fallback) matches them. The mount is handed the rest of the pattern relative to its root: `/workspace/*/test_*.py` gives a mount at `/workspace/docs` the pattern `/test_*.py`. A `**` that crosses the prefix carries into the mount as `**`, and its zero-length match is handed over as well, so a mount whose own `glob` needs a directory for a `**` still answers for files at its root. A mount's root and the directories on the way to one now match a pattern like `/workspace/*`, as `list()` shows them. A matching pattern with no wildcard, such as `/workspace/docs` itself, names the mount's root, where it used to give `/workspace/docs/` or nothing. Results a deeper mount shadows are left out. Each filesystem still matches its own content with its own `glob`; with #38, `VirtualFS` matches by segment too.
- **`ReadOnlyFS.access()` raises `NotImplementedError` over a filesystem with no `access()`.** It raised `AttributeError`. `W_OK` is still refused without asking the wrapped filesystem, so a read-only mount answers `False` for it either way.
- **`IsolatedFS.glob` finds matches for a relative pattern from any working directory** (#39). It searched from the working directory stripped of its leading slash, which path validation then joined onto the working directory again: from `/workspace` it searched `/workspace/workspace`, so `glob("*.py")` and `glob("**/*.py")` returned nothing. From `/` the two agreed. This is the double resolution #30 fixed in `VirtualFS`'s `rmdir`, `mkdir` and `makedirs`; no other `IsolatedFS` method has it. `MountFS` wasn't affected, since it hands each backend an absolute pattern. Results are relative to the working directory as it was named, also when it goes through a symlink, and where `**` matches the working directory itself, it names it `.`, as it already did from `/`.
- **`os.stat` works under `patch()` over a filesystem whose metadata has only the protocol's four fields** (#40). The patch layer built an `os.stat_result` from `st_mode`, `st_mtime` and the other `st_*` attributes of whatever `stat()` returned. monkeyfs's `FileMetadata` has them, but the protocol asks only for `size`, `created_at`, `modified_at` and `is_dir`, and termish's `FileMetadata` has just those. So over a termish filesystem, `os.stat`, `os.lstat`, `Path.stat`, `os.path.getmtime` and `os.scandir` entries raised `AttributeError`, as did `os.walk` and `glob` on top of them, and so did `check_filesystem()`'s walk under a `MountFS` (nontainer's `test_monkeyfs_conformance_kit[termish.MemoryFS]`). An `st_*` field the metadata has is still used as it is; one it lacks is derived the way `FileMetadata` derives it: `st_mode` is `S_IFDIR | 0o755` or `S_IFREG | 0o644`, `st_size` the size, `st_mtime` and `st_atime` parsed from `modified_at` and `st_ctime` from `created_at` (`0.0` for a timestamp that doesn't parse), so the two kinds of metadata give the same result. Without `islink()`, `os.walk` and a recursive `glob.glob` over such a filesystem still raise `NotImplementedError` from `os.path.islink`, as before, unless it is mounted under a `MountFS`, which answers `False` for it.
- **`IsolatedFS.glob` stays inside the root** (#45). It passed the pattern to `pathlib`, which follows `..` and symlinks wherever they lead, and returned every match. So `glob("/../*")` and `glob("../*")` listed the root's parent on the host, more `..` went further up, and a symlink in the root that points outside it was searched: `glob("/link/*")`, and `glob("/*/*")` without naming the link. Through `MountFS`, a link in a mounted host directory leaked the same way. Only names leaked; reading the paths was already refused. The segments that lead to a directory to search are now walked by `IsolatedFS` itself, keeping only directories that resolve inside the root, and `pathlib` matches what is left of the pattern from those directories, so the matching and the forms of the results are unchanged. A `..` above the root matches nothing, as `list("/..")` and every other method refuse it. That holds even when a later segment leads back into the root (`/../<root>/*`), since such a match spells out the root's location on the host. A link out of the root is still matched by name, as `list()` names it, and is never searched, as `list()` won't list it. Each result is returned once; `**/*/**` used to repeat some. Three other methods had the same problem. `list_detailed` and `get_metadata_snapshot` reported the size, times and `is_dir` of a link's target outside the root. They now leave out every entry that `stat()` refuses or can't answer, as `os.scandir` does under `patch()`. That includes dangling links and link loops, which made both raise. `readlink` returned an absolute target that climbs out of the root (`<root>/../x`) as `/../x`; it now refuses one, as it already refused a relative target that escapes. `lexists("/..")` was `True`, checking the root's parent, and is now `False`, and `lexists("/")` is now `True`.

### Changed
- **`VirtualFS.glob` matches by path segment, as `IsolatedFS` and `MountFS` do** (#38). It ran `fnmatch` over each file's whole path, so `*` crossed `/`, a `**` segment needed at least one directory, and only files were returned. The same tree gave different answers depending on which backend held it, and a `MountFS` over a `VirtualFS` base, which is how nontainer composes a workspace, mixed the two dialects in one answer. It now has the semantics `pathlib` has on Python 3.13+: `*`, `?` and `[...]` match within one segment, `**` matches zero or more directories (a trailing `**` includes the directory itself), hidden names match, and directories are returned as well as files. Only the pattern's fixed leading directory is listed, rather than every path being tested. A relative pattern still answers relative to the working directory, and names the working directory itself `.`. **A caller relying on `*` crossing `/`** now needs a `**` segment: `/src/*.py` no longer matches `/src/pkg/mod.py`, and `/*` names `/src` rather than every file in the tree. `VirtualFS.glob` and `MountFS`'s fallback for a mount without `glob` share one matcher. `MountFS` still hands a mount the zero-length match of a `**` that carries into it as a pattern of its own: no backend in monkeyfs needs it any more, but it still names the mount's root for a trailing `**`, and a backend whose `glob` runs `fnmatch` over whole paths still needs it.

### Added
- **`check_filesystem()` requires a path to be a file or a directory, never both.** `write()` over a directory must raise `IsADirectoryError`, a `write()` below a file must raise `NotADirectoryError`, and either refusal must leave the tree as it was. This is a new requirement of the kit, so **a backend that passed before can fail now**: one that takes either write, or refuses it with another exception (an `OSError` built with `errno.EISDIR` is an `IsADirectoryError`, so that passes).
- **`check_filesystem()` mounts the backend under a `MountFS` and walks it.** As it is and wrapped in `ReadOnlyFS`, under `patch()`: `os.walk` and a recursive `glob` must reach a nested file, `os.path.getsize` must agree with the file's length and `os.path.islink` must be `False`.

## [0.2.6] - 2026-10-12

### Fixed
- **A file can be created in a directory `MountFS` shows on the way to a mount** (ashenfad/nontainer#236). With only `/workspace/docs` mounted, `isdir("/workspace")` and `exists("/workspace")` say yes, because the composition shows every directory leading to a mount prefix. But a create there was handed to the base, which might not hold the directory. So `open("/workspace/a.txt", "w")` raised `FileNotFoundError`, and `access("/workspace", os.W_OK)` said no, which made a caller that checks before writing (sandtrap's process sandbox) refuse the write outright. Creating a file, directory or link in such a directory now makes the directory first in the filesystem that owns its path, whether that's the base or an outer mount. This covers `open` in a `w`, `a` or `x` mode, `write`, `write_many`, `mkdir`, and the destination of `rename`, `replace`, `symlink` and `link`. `access` on such a directory answers for the nearest real directory above it, which is where the create would land. A missing directory that leads to no mount stays missing, and a create in it fails as before. A read-only base still refuses the create. If the create fails, the directories made for it are removed again, so a failed call leaves the filesystem underneath unchanged (on a versioned base, it stages nothing).

## [0.2.5] - 2026-10-03

### Fixed
- **`rmdir`, `mkdir` and `makedirs` work from any working directory** (#30). Each resolved its path and then handed the result, the key form with no leading slash, to checks that resolved it again, now relative to the working directory. From `/` the two agreed; from anywhere else they named a different path. With the working directory at `/workspace`, as it is in every nontainer session:
  - `rmdir` refused an empty directory that exists ("No such directory"), so `rm -r` deleted a directory's files and left the directory behind.
  - `mkdir` on an existing path succeeded silently. On a file, it wrote a directory row over the file's metadata, so the path read as both a file and a directory and listed as a directory.
  - `makedirs(..., exist_ok=False)` missed an existing directory.

  The checks now take the absolute path, and `rmdir`'s errors name it.

## [0.2.4] - 2026-09-28

### Added
- **`read_many(paths)` reads several whole files in one call.** `VirtualFS` gathers them with a single `get_many` on a state that offers one (a kvgit worktree does), so a caller reading a whole tree -- a sync that tars a workspace, say -- pays one round trip to a networked store instead of one per file. It returns path (as given) to bytes for the paths that are files and leaves the rest out, rather than raising on the first missing one. `IsolatedFS` reads file by file, `MountFS` hands each filesystem its share in one call (reading file by file from a mounted backend that has no `read_many`), and `ReadOnlyFS` forwards it: it is a `DIRECT_READ_METHODS` entry.

## [0.2.3] - 2026-09-27

### Changed
- **The metadata scan reads every row in one call when the state can batch.** Building the full metadata set -- what `list()`, `list_detailed()`, `isdir()`/`exists()` on a directory, `write()`'s parent check and the size limit all rely on -- read each `__vfs_meta_` row with its own `get`, so a workspace of 5,000 files cost 5,000 reads every time the set was rebuilt, which is after every `invalidate()`. Over a networked store each of those is a round trip. A state that offers `get_many(*keys)` -- a mapping of the keys that exist to their values, as kvgit worktrees provide -- now answers the scan in one call. A plain `MutableMapping` is read key by key exactly as before, and what the scan returns is unchanged either way.

## [0.2.2] - 2026-09-20

### Fixed
- **A recursive `list_detailed()` put the entry's relative path in `FileInfo.name`.** `VirtualFS` and `MountFS` built each `FileInfo` from the names `list(recursive=True)` returns, which are paths relative to the queried directory, so a nested entry came back as `name="sub/two.txt"` where the field is documented as the basename and `IsolatedFS` already answered `"two.txt"`. A consumer keying on `name` -- a listing that prints it, a filter that joins it onto the directory -- got a different answer from the same tree depending on which backend held it. `name` is now the last path component at every depth on every backend, `path` is unchanged, and the conformance kit checks the relationship between the two for every entry of a recursive listing. **A caller that joined `name` onto the queried directory to rebuild the entry's path** was relying on the bug and now gets the wrong path for nested entries; `FileInfo.path` already holds that value.

## [0.2.1] - 2026-09-20

### Fixed
- **`VirtualFS.makedirs(path, exist_ok=False)` returned silently on a directory that was already there.** The check looked only for a *file* at the path, so the one call whose entire purpose is to be told "that already exists" was the one call that never said it: `makedirs("/d", exist_ok=False)` on an existing `/d` succeeded, and so did `mkdir("/d", parents=True, exist_ok=False)`, which routes through it. `os.makedirs()` raises there, `IsolatedFS` raises there because it delegates to `os.makedirs()`, and now `VirtualFS` raises there too -- `FileExistsError` with `errno.EEXIST`, which is also what the `os.makedirs()` shim raises inside a `patch()` context, since `exist_ok` defaults to False on the stdlib signature. **A caller relying on the silent return now gets `FileExistsError`**, exactly as it would from `os.makedirs()`; pass `exist_ok=True` (the default on the backend protocol's own signature) to keep the old behaviour. An *implicit* directory -- one that is there only because a file path passes through it -- counts as existing, because nothing in this interface distinguishes it from an explicit one: `isdir()`, `exists()` and `list()` all answer the same for both, so the honest answer to "is it already there" is yes.
- **`IsolatedFS.list_detailed()` named every entry relative to the sandbox root.** `FileInfo.path` came back as `probe/sub/one.txt` where `VirtualFS` gave `/probe/sub/one.txt` for the same tree and the same query, so a path out of a listing was not a path the filesystem answered to: a consumer that fed it back to `read()` got a path resolved against the CWD instead of the one it had just been shown, and a UI displaying a listing of `/` showed no leading slash on one backend and a leading slash on the other. The path is now the queried directory joined with the entry's path relative to it -- the convention `FileInfo.path` carries in termish's protocol, and what `VirtualFS` and `MountFS` already did -- so `list_detailed("/probe")` answers in absolute virtual paths, `list_detailed("sub")` answers relative to the same place the caller named, and neither ever carries the host location of the root. `list()` is unchanged: it already returned names, or paths relative to the queried directory, identically on all three backends.

### Added
- **`check_filesystem()` checks `exist_ok` and the listing namespace.** It passed both of the backends above while they were wrong, which is the kit's failure rather than theirs. It now requires that `makedirs(path, exist_ok=False)`, `mkdir(path)` and `mkdir(path, parents=True, exist_ok=False)` each raise `FileExistsError` on a directory that already exists, that the `exist_ok=True` spellings stay silent, and that `FileInfo.path` is the queried directory joined with the entry for an absolute query and for a relative one. Backends with no `list_detailed()` skip the listing check, which is optional in the protocol.

## [0.2.0] - 2026-09-20

### Changed
- **`read()` takes a byte range, and a binary `open()` is lazy over it.** The backend protocol's read is now `read(path, offset=0, size=-1)`, and `open(path, "rb")` returns a seekable stream over it with a 64 KiB block cache instead of an `io.BytesIO` over the whole file. The case that made it worth doing: `pd.read_parquet(path, columns=[...])` opens a local path with Python's `open()` and hands pyarrow the file object, and pyarrow then reads the footer and the two column chunks it needs -- 2 of 20 columns is 8% of the file, in three reads and nine seeks. Every one of those bytes was already being fetched, because `VirtualFS.open("rb")` materialized the file before pyarrow issued its first seek; the whole-file `BytesIO` was the only thing discarding a ranged access pattern that was already there. The semantics are one contract: `offset` counts from the start and a negative one raises `ValueError` rather than clamping, a negative `size` reads to the end, a read at or past the end returns `b""`, and a read running past the end is truncated there. `VirtualFS` slices the blob, `IsolatedFS` seeks the host file, `MountFS` forwards both arguments, and the length for `seek(0, 2)` comes from `stat()` so the file is never read to learn how long it is. Text reads and every write, append and update mode still materialize -- a write is whole-file by the protocol's own design, and a text read would have to stitch a multi-byte character back together across a block boundary for nothing. The fd emulation layer (`os.open`/`os.read`) still loads a whole file into its buffer; one buffer serves its reads, its writes and the flush at `os.close()`, so making it ranged is a change to its write path rather than a narrowing of its read.
- **`open()` is no longer required of a backend.** It moves to the optional set and is probed, which takes it out of the `FileSystem` protocol body, so `isinstance(fs, FileSystem)` no longer asks for it. It is the one optional method whose absence costs nothing: a backend that answers the bytes-level protocol gets a working `builtins.open()` in every mode, because the patch layer synthesizes a file object over its `read`, `write` and `stat` -- and that makes every termish-shaped filesystem a Python `open()` for free. A backend that offers its own is preferred to the synthesized one, by the patch layer and by both wrappers: `IsolatedFS` keeps returning a real `io.open` handle over the resolved host path, where `fileno()`, streaming writes, files larger than memory and `mmap` work natively, and routing that through a buffer would narrow the one backend that has real files. `readlink` was already optional and stays so. `VirtualFS.open()` and `VirtualFile` are now built on the same synthesizer rather than keeping a second copy of the mode rules.
- **The README states the one promise the protocol rests on.** monkeyfs's backend protocol and termish's `FileSystem` protocol are the same sixteen methods with the same signatures, ranged `read` included; `open()` is what monkeyfs provides over a backend, and a backend with a better one may offer it. Neither library imports the other, because a shared package would cost both their zero-dependency line for twenty lines of protocol, so the agreement is a convention enforced by tests in both.

### Added
- **`monkeyfs.check_filesystem(fs)`, a conformance kit.** Takes an empty backend, exercises the required methods, directories, the working directory, `stat`/`list`/`read` over a written file, `rename`/`remove` and `open()`, and raises `AssertionError` naming the method and what was expected of it. It ships in the package and imports nothing but the stdlib, so writing a backend needs this library and nothing else. The ranged read is the part worth having: a backend that accepts `offset` and `size` and quietly ignores them answers every old caller correctly while discarding the whole point, so the kit reads the middle of a file, the end of it, past the end of it and a zero-length range, and refuses a backend that clamps a negative offset. Where a backend has no `open()`, the kit checks the synthesized one under `patch()` instead, because that is the `open()` its users will get.

### Migration
- **Backends must accept `offset` and `size`.** A backend whose `read()` still takes `(self, path)` raises `TypeError` the first time a file object asks it for a range -- which is any binary `open()`, not only an explicit ranged call. Accepting the arguments and ignoring them is worse: every read answers correctly and nothing is lazy, which is what `check_filesystem()` exists to catch. Implementing `open()` is now optional, and so is `readlink()`. A protocol change of this size is a 0.2.0-class change for anything pinning `monkeyfs>=0.1.x,<0.2.0`.

## [0.1.11] - 2026-09-16

### Fixed
- **A recursive `MountFS` listing walks into every nested mount.** `list(recursive=True)` injected only the mount points that were direct children of the listed path, and asked each of those mounts to list itself, so a mount nested inside another mount (`/workspace/data` holding `/workspace/data/out`) never appeared below the point that contained it, and from the root a mount two levels down contributed nothing at all. The listing now walks every mount point under the path, adds the implicit parents that lead to it, and drops any entry a deeper mount shadows, so what it names is what a read at that path serves. Flat listings are unchanged.

## [0.1.10] - 2026-09-08

### Changed
- **`VirtualFS` metadata is one row per path instead of one table.** Every file's `FileMetadata` now lives under `__vfs_meta_<encoded path>`, beside its blob at `__vfs_<encoded path>` and under the same encoding; directories created with `mkdir()` get a row of their own. The single `__vfs_metadata__` table was rewritten on every write, which made it the one key every writer contends on: under kvgit, any two branches that each wrote *any* file conflicted on it at merge time, defeating the key-level three-way merge both libraries were built for, and each write reserialized the whole table and put a fresh blob in the commit. The consumer-facing rule is that **a row is written whenever, and only when, its blob is written or its metadata changes** -- nothing else rewrites one -- so blobs and rows merge key by key with nothing to reconcile after the fact. Writes are O(1) again. The scheme is exposed as `VirtualFS.META_PREFIX` plus `metadata_key(path)`, `is_metadata_key(key)` and `path_for_metadata_key(key)`, so a store above can enumerate rows without reproducing the encoding; `_is_vfs_key()` now means "holds file content", excluding rows, the CWD slot and the legacy table, so scans that list files skip all three in one place.
- **`MountFS` and `ReadOnlyFS` derive their surface from the protocol.** `monkeyfs.base` now holds the required, optional, direct-use and key-scheme method sets as frozensets; `ReadOnlyFS.READ_METHODS` / `WRITE_METHODS` are re-exports of the classification there rather than a second list, and `MountFS` implements everything in `FORWARDED_METHODS`. A new drift test parses `monkeyfs/patching/` and fails if a shim reaches for a name the protocol does not declare, or if the protocol declares one no shim reaches -- which is how `lexists` was found to be direct-use (`os.path.lexists()` routes through the `exists` shim) rather than dispatched.

### Deprecated
- **`VirtualFS.METADATA_KEY`.** The name still resolves to `"__vfs_metadata__"` and the key is still read, so a consumer's transition code can name it, but nothing writes the table except to drain it.

### Fixed
- **`MountFS` dropped five optional methods off a composed filesystem.** `get_metadata_snapshot()`, `invalidate()`, `resolve_path()`, `readlink()` and `utime()` had no implementation, so any filesystem gained those operations only until something was mounted on it -- and `hasattr()` probes, which is how the fd table finds `resolve_path`, silently took the fallback path. All five are routed now: `resolve_path()` answers in the composed namespace, `readlink()` puts the mount prefix back on an absolute target, `get_metadata_snapshot()` merges each mount's paths under its prefix, and `invalidate()` reaches every backend that keeps caches while skipping those (such as `IsolatedFS`) that keep none.

- **`IsolatedFS.readlink()` returned a host path.** `symlink()` stores the host path the kernel needs, but `readlink()` handed that same path back, making it the one path-returning method on the filesystem that was not virtual. Inside a `patch()` context `os.readlink()` therefore returned the sandbox's real location -- leaking the root every other method hides -- and `MountFS`, which prefixes an absolute target with the mount point, turned `/tmp/root/target.txt` into `/mnt/tmp/root/target.txt` where `/mnt/target.txt` was the answer. An absolute target inside the root is now reported relative to it, which is the form `symlink()` accepts back; a relative target names the same file in either namespace and is unchanged; a target outside the root still raises `PermissionError`. Nothing on disk changes, so a link recreated through the patch layer (`shutil.copytree(symlinks=True)`) still points where it did. **Breaking for direct callers** that expected a host path out of `IsolatedFS.readlink()` -- reach for the real location through `fs.root` instead.
- **`MountFS.get_metadata_snapshot()` reported paths nothing could reach.** It seeded the result with every base entry before laying the mounts over it, so a base path a mount covers survived: with base metadata for `data/ghost.txt` and a mount at `/data` holding no such file, the snapshot listed `data/ghost.txt` while `exists()`, `stat()` and `list()` all routed to the mount and answered that nothing was there. A consumer diffing snapshots to find changed files read it as a live file, and a mount nested in another had the same hole. Each source's paths are now kept only where the longest-prefix routing rule sends that path back to it, so a mount shadows the base beneath it and a deeper mount shadows the one it sits in.

### Migration
- **A state written by 0.1.9 and earlier reads exactly as before.** The `__vfs_metadata__` table is consulted for any path that has no row, so `stat()`, `list_detailed()`, quota accounting and `get_metadata_snapshot()` answer unchanged from an unmigrated state. It is drained write by write: writing a path stores its row -- `created_at` carried over -- and removes its table entry, and the key is deleted once the last entry is gone. Nothing migrates on open, because a read must not write, so an old state that is only read is never rewritten. Where a path has both a row and a table entry, the row wins. Consumers that read the table directly can drop that code once their states have drained; enumerate rows with `is_metadata_key()` / `path_for_metadata_key()` instead of the prefix, since a row key starts with `PREFIX` too.

## [0.1.9] - 2026-09-07

### Security
- **`Path.replace()`, `Path.symlink_to()`, `Path.hardlink_to()` / `Path.link_to()` and `Path.readlink()` escaped to the host on Python 3.10.** Each of `pathlib._NormalAccessor`'s attributes is a reference to an `os` function captured when pathlib was imported, so patching the module later does not reach it, and `install()` rebound only eleven of them. Inside a `patch()` context `Path("l").symlink_to("t")` created a real symlink in the host CWD and `Path("l").readlink()` read it back, while `replace()` and the hard-link methods renamed and linked host files. All four are rebound now, closing the note left open in 0.1.7. `Path.expanduser()` was escaping through the same class and is rebound too: it returned the real home directory while `os.path.expanduser("~")` returned the virtual root, leaking the host path. The accessor's `realpath` is rebound for consistency rather than as a fix -- the captured original is pure Python over `os.getcwd()` and `os.lstat()`, both patched, so it already composed the right answer. 3.11 removed the accessor and calls `os` directly, so no other version was affected.

### Changed
- **The README states the threat model up front.** monkeyfs is a cooperative routing layer, not a security boundary: only Python-level file operations are intercepted, `ctypes` / `subprocess` / `socket` / `mmap` / `sqlite3` and any C extension reach the host directly, and `suspend()` is an importable escape hatch. The new section sits ahead of the `PermissionError -- outside root` examples, which read as a confinement guarantee on their own; confining untrusted code belongs to whatever controls its import surface (sandtrap, in this stack) or to an OS-level boundary.

### Fixed
- **The `os.path.realpath()` shim ignored `strict=`.** Every backend resolves a path lexically and answers for a name it does not hold, and the shim returned that answer whatever `strict` said -- so inside a patched block `Path("missing").resolve(strict=True)` and `os.path.realpath("missing", strict=True)` returned `/missing` instead of raising, and a caller using strictness as an existence check got a path back for a file that was not there. The shim now raises `FileNotFoundError(ENOENT)` when `strict` is set and the resolved path does not exist, including for a path outside the filesystem, where nothing exists from the caller's side either. Existence is asked through the `os.path.exists()` shim rather than of the backend directly, so a safe system path readable through the read-only host passthrough still resolves strictly. `os.path.ALLOW_MISSING` (3.13.4+, and backported) is truthy but means "strict except for a missing final component", which is what the lexical answer already is, so it is named explicitly rather than tested for truth. Outside `patch()` the shim still forwards only what the caller passed. Python 3.10 alone had honored `strict` before this, by accident: `pathlib`'s accessor held a captured `os.path.realpath`, whose pure-Python component walk went through the patched `os.lstat` and raised. Rebinding that accessor (above) removed the accident, so the shim had to acquire the behaviour for every version.

## [0.1.8] - 2026-09-04

### Fixed
- **Updating a file through an absolute path split its metadata row.** `_update_file_metadata()` normalized the path only when creating, so a create-then-update through the same absolute path left a stale `workspace/x` row beside `/workspace/x`: `stat()` reported the stale size and consumers saw two rows for one file (shell `>` vs `>>` looked like different paths for this reason -- the shell passes the same path both times). The table is now keyed resolved-against-CWD everywhere: the writer resolves unconditionally, and `stat()`, `utime()`, `remove()`, `remove_many()` and both quota checks resolve too, matching the blob keys and the directory rows (which `mkdir` already wrote resolved). Rows written before this resolve on read -- canonical key first, legacy raw key as fallback -- so old state keeps working and converges on next write rather than orphaning.

## [0.1.7] - 2026-08-31

### Security
- **Unpatched `os` functions carried virtual paths to the real filesystem.** `os.chflags()`, `os.lchmod()`, `os.lchflags()` and the four extended-attribute functions were never patched, so with a filesystem active they operated on the host: `os.lchmod("/etc/passwd", 0o600)` inside `patch()` changed a real file's mode, silently. All are shimmed now. The BSD-only ones could never have been caught -- CI ran ubuntu only, where they do not exist -- so macOS jobs were added first, to verify the fix where the functions are real.
- **`Path.chmod()` escaped to the host on Python 3.10.** `pathlib._NormalAccessor.chmod` is a reference to `os.chmod` captured at import, and `install()` re-bound ten of that class's attributes but never `chmod`. 3.11 removed the accessor and is unaffected. **Still open:** `replace`, `link`, `symlink` and `readlink` are captured in the same accessor and remain unpatched.
- **`ReadOnlyFS` forwarded every mutating method it did not name.** It enforced read-only with a denylist over a `__getattr__` passthrough, so anything absent from that list went straight to the wrapped filesystem: `os.utime()`, `Path.touch()` and `shutil.copystat()` rewrote timestamps through a read-only wrapper, and `MountFS.mount()` / `unmount()` re-pointed a read-only mount. `IsolatedFS` gaining a `utime()` widened the hole without the wrapper changing at all. `ReadOnlyFS` now enumerates its read-only surface and refuses everything else. **Breaking:** an attribute on neither list is refused with `PermissionError` even if it only reads -- the error names it and says which set to add it to -- and non-callable attributes such as `IsolatedFS.root` are no longer forwarded; reach the wrapped filesystem through `._fs` instead.
- **Overlapping `patch()` contexts un-patched each other.** The `shutil` and `tempfile` compatibility shims are process-global but were saved and restored per-context, so one context exiting re-enabled `shutil`'s fd-based code paths -- which bypass the active filesystem -- underneath another still running. They are reference counted now, and stay applied while any context is live, including for code outside `patch()`.

### Changed
- **`follow_symlinks=False` on a symlink now raises `ENOTSUP`** for `os.chmod()` and `os.utime()`, rather than silently modifying the link's target. No backend can set a link's own mode or times, so both available behaviours were wrong; this follows the reasoning `_reject_dir_fd()` already applies. The refusal is narrow -- the flag must be `False` *and* the path a symlink. Not BSD-only: `Path.lchmod()` routes through `os.chmod` on every platform.
- **`shutil.copy(src, dst, follow_symlinks=False)` between two symlinks now raises on macOS.** `shutil.copymode()` calls `os.lchmod()` with no exception handling in any supported version, so the refusal above surfaces. The alternative was reporting success for a permission change nothing performed.
- **BSD flags and extended attributes are refused rather than passed through.** `os.chflags()`, `os.lchflags()`, `os.setxattr()` and `os.removexattr()` raise `ENOTSUP`; `os.listxattr()` returns `[]` and `os.getxattr()` raises `ENODATA` -- the answers a filesystem holding none would give. Every errno is one `shutil.copystat()` tolerates on 3.10 through 3.14.
- **`os.scandir()` entries and `os.lstat()` report symlinks as symlinks.** `MockDirEntry.is_symlink()` was hardcoded `False`, `is_dir()`/`is_file()`/`stat()` accepted `follow_symlinks=` and ignored it, and `os.lstat()` delegated to `os.stat()`. Link status now comes from the backend's optional `islink()`, captured when the entry is produced; `os.lstat()` on a link synthesizes `S_IFLNK` and the target string's length. Backends without `islink()` report no links and behave exactly as before.
- **CI runs on macOS as well as ubuntu, and stopped running every matrix twice.** ubuntu keeps 3.10-3.14; macOS runs 3.10 and 3.14, the two ends of the version-conditional patching in `install()`. `fail-fast` is off and pushes to any branch are tested. The concurrency group previously resolved to `Tests-refs/heads/foo` on a push and `Tests-foo` on the pull_request run for the same commit, so nothing cancelled and fourteen jobs ran per push; it now normalizes on the bare branch name and includes the head repository, so forks cannot cancel each other. Windows remains untested and unclaimed.

### Fixed
- **`shutil.rmtree()` deleted through symlinks**, destroying directories outside the tree it was given: `rmtree("/tree")` on a tree containing `tree/inward -> sibling` removed `sibling` and everything in it. Two independent causes, each sufficient on its own -- entries not reporting link status, and `IsolatedFS.remove()` resolving the final component, so unlinking a link deleted its target instead.
- **`shutil.rmtree()` raised `AttributeError` on any tree containing a subdirectory**, removing nothing. `MockDirEntry` had no `is_junction()`, which CPython 3.12+ calls for every entry it has decided is a directory -- and which `patch()` steers callers onto by forcing the string-path implementation. It answers `False`: junctions are a Windows construct with no equivalent in the protocol. That crash had been masking the symlink deletion above.
- **`copy2()` and `copytree()` stamped every destination with the current time.** `shutil.copystat()` passes `ns=` and never `times=`, and the shim forwarded only `times`. `ns` is now converted at the patch boundary rather than added to the optional-method contract, costing sub-microsecond fidelity no backend could hold. Honoring it was necessary but not sufficient: an `os.stat_result` built from a bare 10-tuple answers `None` for `st_atime_ns`/`st_mtime_ns`/`st_ctime_ns`, so the source timestamp was `None` -- the shim supplies all three now. The existing `copy2()`/`copytree()` tests passed for the whole life of the bug because none asserted a timestamp.
- **`copy2()`, `copytree()` and `Path.touch()` raised `NotImplementedError` against an `IsolatedFS`**, the one optional method it never implemented.
- **Unpatched shims invented arguments the caller omitted.** `_vfs_chmod` and the four xattr shims declared `follow_symlinks: bool = True` and forwarded it unconditionally, so outside `patch()` a bare call was not identical to the function it replaced. All six now share one `_UNSET` sentinel and forward only what was passed. No behaviour change on any supported platform -- these defaults are `True` on POSIX -- so this is the inert-when-unpatched invariant being made to hold, not a bug being fixed.

## [0.1.6] - 2026-08-04

### Fixed
- **`VirtualFS.open()` update modes**: `r+` and `rb+` now support reading and persist in-place writes instead of silently discarding them.
- **Safe system path boundaries**: Read-only host passthrough now requires an actual path relationship, so a trusted path such as `/usr/local` no longer also trusts prefix-sharing siblings such as `/usr/local-private`.
- **`bytes` and `os.PathLike` paths no longer bypass interception**: `open()` and `os.open()` matched only `str` and `pathlib.Path`, so any other path type the stdlib accepts skipped the filesystem entirely and reached the host -- `open(b"/etc/passwd").read()` was a plain read bypass, and a bytes write landed on the real filesystem. Paths are now normalized with `os.fsdecode()` before routing, so `bytes` and non-`Path` `os.PathLike` arguments resolve against the active filesystem like any other path. Non-path arguments (file descriptors) still fall through unchanged.
- **Safe-path passthrough no longer hands out host directory fds**: Read-only opens on safe system paths return a real host fd, which for a directory is a durable capability that outlives the safe-path check that granted it -- and was the only way to obtain the fd that made the `dir_fd` escape below reachable. `os.open()` on a directory now raises `IsADirectoryError` while a filesystem is active. File reads through the safe-path fallback are unchanged, as are `os.listdir()` and `os.scandir()`.
- **`dir_fd` no longer escapes the filesystem boundary**: `os.rmdir()` and `os.open()` honored a `dir_fd`, resolving against the host filesystem and bypassing the active filesystem entirely -- including `os.open`'s safe-path and write filters, since its `dir_fd` branch ran ahead of both. A real directory fd is obtainable from inside a patched context via the read-only safe-system-path passthrough, so this chained into arbitrary host reads and writes. Every other patched operation silently dropped `dir_fd`, retargeting the call at a different directory than the caller named. Both behaviors are now replaced by `OSError(errno.ENOTSUP)` for `dir_fd`, `src_dir_fd`, and `dst_dir_fd` across all patched operations while a filesystem is active; outside `patch()`, `dir_fd` is unaffected.
- **Patched `os.mkdir` no longer forwards `mode`**: The `FileSystem` protocol declares `mkdir(path, parents, exist_ok)`, but the patch layer passed an undeclared `mode=` kwarg, so any backend implementing the interface as documented raised `TypeError` on `os.mkdir()` / `Path.mkdir()`. `mode` is now dropped at the patch boundary, matching what `os.makedirs` already did. `VirtualFS.mkdir()` drops its unused `mode` parameter; `IsolatedFS.mkdir()` keeps it for direct calls, but directories created through patched `os.mkdir` now get default permissions instead of the caller's requested mode.

## [0.1.5] - 2026-07-06

### Added
- **`VirtualFS.invalidate()`**: Public API to drop the lazy dir/metadata/size caches after the backing state mutates externally (e.g. a versioned store rolled back underneath a live instance). Replaces reaching into private attributes.

### Fixed
- **Unclosed `VirtualFile` data loss**: `VirtualFile` gains `__del__` — buffered content now persists at garbage collection with a `ResourceWarning`, matching real file semantics. Previously `open(p, 'w').write(x)` without `close()` silently lost the write.

## [0.1.4] - 2026-03-12

### Fixed
- **`list_detailed` path consistency**: `FileInfo.path` now preserves the caller's queried prefix across all implementations — `list_detailed("src/")` returns `path="src/lib/util.py"`, `list_detailed("/")` returns `path="/src/lib/util.py"`, and `list_detailed(".")` returns `path="src/lib/util.py"`. Previously MountFS stripped the queried prefix and VirtualFS stripped the leading slash for root queries.

## [0.1.3] - 2026-03-08

### Changed
- **Pyodide compatibility**: Minor adjustments for pyodide compat (os.link)

## [0.1.2] - 2026-03-03

### Added
- **ReadOnlyFS**: Wrapper that blocks all write operations with `PermissionError`. Read operations delegate transparently to the wrapped filesystem.
- **MountFS**: Routes filesystem operations to different backing filesystems by path prefix. Supports dynamic mount/unmount, own CWD, list merging at mount boundaries, cross-mount rename, nested mounts, and glob across mounts.

## [0.1.1] - 2026-02-28

### Fixed
- **VFS metadata serialization**: Switched from pickle to JSON
- **stat() on files without metadata**: Returns synthetic metadata instead of KeyError
- **stat() synthetic size**: Use actual file size instead of 0 for files without metadata entries
- **utime**: Updates VFS metadata instead of silently no-oping
- **readlink**: Validates relative symlink targets stay within sandbox root
- **mkdir mode**: Passes mode argument through to IsolatedFS
- **realpath escape fallback**: Return normalized absolute path instead of "/" when path escapes sandbox

### Changed
- **Metadata caching**: Parsed metadata cached in memory to avoid repeated JSON deserialization
- **remove_many**: Batched metadata update instead of one per file
- **connect_fs removed**: Deferred filesystem config moved to agex where it belongs
- **Backing state ownership**: Documented that VFS backing state should be treated as owned by the instance
