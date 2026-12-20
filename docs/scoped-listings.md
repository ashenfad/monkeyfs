# Scoped directory listings

`VirtualFS.list()` and `list_detailed()` can ask the backing mapping for
just the keys under a directory. Callers use the same filesystem API.

## Mapping contract

An optional `keys_with_prefix(*prefixes)` method returns an iterable of
all visible storage keys starting with any supplied prefix. The result
includes pending writes and excludes deletions. It may be lazy and in
any order. For example, a mapping with a sorted key set can seek to the
start of each range and iterate until the prefix changes.

The prefixes are storage keys for file blobs and metadata rows. They
encode the canonical directory path including its trailing slash, so
listing `/src` excludes `/src-old`. A Base32 digit may include bits from
both the directory and the child name. MonkeyFS sends every possible
completion of that digit in a single call.

Mappings without the method, including plain dictionaries, enumerate
keys once per subtree listing. Both paths filter before fetching metadata.
A blob supplies its file name. Rows without blobs may represent empty
directories. Detailed listings also fetch metadata for the files they
return, in a batch when the mapping supports `get_many`.

A scoped result never populates the global directory or metadata cache.
Root listings still enumerate the whole mapping, and a nonrecursive
listing can visit the entire selected subtree. When present, the legacy
single metadata table is read as a whole. A wrapper must forward the
optional method to benefit from it.

## Measuring a kvgit worktree

With kvgit installed, run from this checkout.

```sh
PYTHONPATH=. python tests/bench_scoped_listings.py --disk --sizes 100 1000 10000 --samples 5
```

Omit `--disk` to use memory. The benchmark creates temporary stores with
one file under `/src` and varies the number of unrelated files in `/other`.
The CSV reports whether the installed worktree exposes the prefix hook.
Run it with each kvgit version to compare the fallback with native ranges.

The first listing uses a fresh repository and worktree. Later listings
reuse that worktree. The edit cases use a separate warm worktree and
time only the listing immediately after each commit. The script also
checks pending writes, a pinned snapshot and a merge. With native kvgit
ranges the first listing still builds the worktree's in-memory key set.
No persistent index or configuration is required.
