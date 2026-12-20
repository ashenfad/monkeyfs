# Scoped listing prototype

Try both Python branches in a fresh environment with Git, uv, Python 3.13
and Rust available. The package versions are unchanged.

```sh
git clone --branch prototype/ordered-key-index --single-branch https://github.com/ashenfad/kvgit.git
git clone --branch prototype/scoped-listings --single-branch https://github.com/ashenfad/monkeyfs.git
uv venv --python 3.13
uv pip install ./kvgit ./monkeyfs pytest nontainer==0.33.0
.venv/bin/python -m pytest -q kvgit/python/tests/test_prefix.py monkeyfs/tests/test_scoped_listing.py
.venv/bin/python monkeyfs/tests/bench_scoped_listings.py --disk --sizes 100 1000 10000 --samples 5
```

Omit `--disk` to use memory. The benchmark creates temporary stores,
lists one file under an explicit directory and varies the number of files
elsewhere. It times each listing on a fresh Repo and worktree sharing
the underlying backend. The filtered walk uses this branch with the persistent
index off. The build includes its first walk. The indexed read reuses pages.
Commit timings exclude staging. The first listing after a commit includes
any index maintenance. Fork, merge and pinned snapshot assertions run too.

For a live nontainer worktree, enable indexing on its repo before opening
the session. Use a test store. The first scoped read can write cache records.

```python
from nontainer import Store

with Store(memory=True) as store:
    store.repo.key_index = True
    with store.open("parent") as ws:
        ws.files.write("src/a.py", b"pass")
        assert ws.files.fs.list("src", recursive=True) == ["a.py"]
        with ws.fork("child") as child:
            child.files.write("src/b.py", b"pass")
            assert child.files.fs.list("src") == ["a.py", "b.py"]
            assert ws.files.fs.list("src") == ["a.py"]
    store.repo.clear_key_index()
```

## Mapping contract

`keys_with_prefix(*prefixes)` returns an iterable of all currently visible
storage keys starting with any supplied prefix. Include pending writes and
exclude deletions. The hook must return complete results. The return order
does not matter. It receives encoded keys in both blob and metadata
namespaces. Base32 can combine directory and child bits in its last digit,
so MonkeyFS sends all completions of that digit together.

Plain mappings still enumerate keys once for a scoped listing. Both paths
filter before fetching metadata. A file blob supplies its name. Detailed
listings additionally batch file metadata. A scoped result never becomes
a global directory or metadata cache. The legacy single metadata table
still has to be read as a whole when present.

The scope is `list` and `list_detailed`. Nonrecursive listings can still
visit the entire selected subtree. Root listings, implicit-directory probes
outside listing, and wrappers that hide the hook can still scan globally.
For example, nontainer's frozen overlay does not forward the hook.
See [kvgit's index notes](https://github.com/ashenfad/kvgit/blob/prototype/ordered-key-index/docs/ordered-index.md)
for costs, compatibility and manual eviction. The prototype retains old
key names until explicitly cleared, even after GC.
