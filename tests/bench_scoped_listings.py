"""Compare first and repeated subtree listings with the installed kvgit.

Run from the MonkeyFS checkout with PYTHONPATH=. and kvgit installed.
See docs/scoped-listings.md for the workloads and optional prefix hook.
"""

import argparse
import csv
import sys
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from kvgit import Repo
from kvgit.kv.disk import Disk
from kvgit.kv.memory import Memory

from monkeyfs import VirtualFS


def measure(db, n, samples):
    """Time only listings. Reuse the backend across fresh readers."""
    tree = Repo(db).worktree("main", create=True)
    fs = VirtualFS(tree)
    fs.makedirs("/src")
    fs.makedirs("/other")
    fs.write("/src/a.py", b"pass")
    fs.write_many({f"/other/{i}.py": b"pass" for i in range(n)})
    tree.commit()
    hook = callable(getattr(tree, "keys_with_prefix", None))

    def listing(reader, detailed=False):
        op = reader.list_detailed if detailed else reader.list
        start = perf_counter_ns()
        rows = op("/src", recursive=True)
        ms = (perf_counter_ns() - start) / 1e6
        assert ([row.name for row in rows] if detailed else rows) == ["a.py"]
        return ms

    def report(label, values):
        return [n, hook, label, len(values), round(median(values), 4)]

    first, repeat, details = [], [], []
    for _ in range(samples):
        reader = VirtualFS(Repo(db).worktree("main"))
        first.append(listing(reader))
        repeat.append(listing(reader))
        details.append(listing(reader, detailed=True))
    yield report("first list", first)
    yield report("repeat list", repeat)
    yield report("repeat detailed", details)

    listing(fs)
    for label in ("overwrite", "add", "remove"):
        times = []
        for i in range(samples):
            if label == "remove":
                fs.remove(f"/other/new{i}")
            else:
                name = "/src/a.py" if label == "overwrite" else f"/other/new{i}"
                fs.write(name, str(i).encode())
            tree.commit()
            times.append(listing(fs))
        yield report("list after " + label, times)

    # Check a pinned snapshot, uncommitted updates, and a merge.
    snapshot = tree.repo.snapshot(commit=tree.head)
    tree.repo.branches.create("feature", at=tree.head)
    other = tree.repo.worktree("feature")
    VirtualFS(other).write("/src/child", b"a")
    assert VirtualFS(other).list("/src") == ["a.py", "child"]
    assert VirtualFS(snapshot).list("/src") == ["a.py"]
    other.commit()
    fs.write("/src/parent", b"b")
    tree.commit()
    tree.merge(commit=other.head)
    fs.invalidate()
    assert fs.list("/src") == ["a.py", "child", "parent"]
    assert VirtualFS(snapshot).list("/src") == ["a.py"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 10000])
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--disk", action="store_true")
    args = parser.parse_args()
    out = csv.writer(sys.stdout)
    out.writerow(
        ["unrelated_files", "prefix_hook", "operation", "samples", "median_ms"]
    )
    for size in args.sizes:
        with TemporaryDirectory() as root:
            db = Disk(root) if args.disk else Memory()
            try:
                out.writerows(measure(db, size, args.samples))
            finally:
                if isinstance(db, Disk):
                    db.close()


if __name__ == "__main__":
    main()
