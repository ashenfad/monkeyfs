"""Measure VirtualFS overwrite cost. Run from a checkout with

    PYTHONPATH=. python tests/bench_write_throughput.py

For a baseline, set PYTHONPATH to a checkout of the previous release.
A dict stores references, so these figures isolate filesystem CPU cost.
They do not predict disk or remote store throughput.
"""

from statistics import median
from time import perf_counter

from monkeyfs import VirtualFS


def measure(size: int, batch: bool) -> None:
    fs = VirtualFS({})
    count = min(128, (32 << 20) // size)
    # Alternate two sets of preallocated buffers. Exclude data generation
    # and directory creation from both the single and batched timings.
    sets = [
        {str(i): bytes([(i + offset) % 256]) * size for i in range(count)}
        for offset in (0, 128)
    ]
    fs.write_many(sets[0])

    def trial(rounds: int) -> float:
        start = perf_counter()
        for _ in range(rounds):
            for files in sets:
                if batch:
                    fs.write_many(files)
                else:
                    for path, content in files.items():
                        fs.write(path, content)
        return perf_counter() - start

    rounds = 1
    while trial(rounds) < 0.05:
        rounds *= 2
    elapsed = median(trial(rounds) for _ in range(7))
    rate = 2 * rounds * count / elapsed
    method = "write_many" if batch else "write"
    print(
        f"{method:10} {size // 1024:6} {count:6} {rate:10.0f} "
        f"{rate * size / (1 << 20):11.1f} {1e6 / rate:10.2f}"
    )


if __name__ == "__main__":
    print("method        KiB  files    files/s       MiB/s    us/file")
    for size in (1024, 64 << 10, 1 << 20, 16 << 20):
        for batch in (False, True):
            measure(size, batch)
