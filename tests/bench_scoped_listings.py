"""A cross-project prototype check. Run from an environment with both branches."""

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
    """Time only the listing on a fresh worktree and Repo, reusing the backend."""
    tree = Repo(db, key_index=True).worktree("main", create=True)
    fs = VirtualFS(tree)
    fs.makedirs("/src")
    fs.makedirs("/other")
    fs.write("/src/a.py", b"pass")
    fs.write_many({f"/other/{i}.py": b"pass" for i in range(n)})
    tree.commit()
    clock = perf_counter_ns

    def listing(indexed, detailed=False):
        reader = VirtualFS(Repo(db, key_index=indexed).worktree("main"))
        start = clock()
        rows = (reader.list_detailed if detailed else reader.list)(
            "/src", recursive=True
        )
        ms = (clock() - start) / 1e6
        assert [r.name for r in rows] == ["a.py"] if detailed else rows == ["a.py"]
        return ms

    def report(label, values):
        return [n, label, len(values), round(median(values), 3)]

    scans, builds, indexed, details = [], [], [], []
    for _ in range(samples):
        tree.repo.clear_key_index()
        scans.append(listing(False))
        builds.append(listing(True))
        indexed.append(listing(True))
        details.append(listing(True, detailed=True))
    yield report("filtered walk", scans)
    yield report("build + list", builds)
    yield report("indexed list", indexed)
    yield report("indexed details", details)

    for label in ("overwrite", "add", "remove"):
        commits, first = [], []
        for i in range(samples):
            if label == "remove":
                fs.remove(f"/other/new{i}")
            else:
                name = "/src/a.py" if label == "overwrite" else f"/other/new{i}"
                fs.write(name, str(i).encode())
            start = clock()
            tree.commit()
            commits.append((clock() - start) / 1e6)
            first.append(listing(True))
        yield report(label + " commit", commits)
        yield report(label + " next list", first)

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
    out.writerow(["unrelated_files", "operation", "samples", "median_ms"])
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
