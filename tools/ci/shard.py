"""CI (Windows, v0.120.2): splits the test files into N parts that run as parallel jobs, each on its own runner.

    python tools/ci/shard.py N K      prints the test files of part K (1..N), one per line

Split by file, never inside a file, and the same files always give the same parts: every tests/test_*.py goes
to exactly one part. Weight of a file = its number of test functions (a parametrized test counts once); files are
dealt heaviest first to the lightest part so far (ties: by name, then the lower part number).
tools/ci/check_shards.py then proves that the parts together ran every collected test exactly once."""
import re
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parents[2] / "tests"


def weight(path: Path) -> int:
    return max(1, len(re.findall(r"^\s*(?:async\s+)?def test_", path.read_text(encoding="utf-8"), re.M)))


def parts(n: int) -> list[list[str]]:
    files = sorted(TESTS.glob("test_*.py"), key=lambda p: (-weight(p), p.name))
    out: list[list[str]] = [[] for _ in range(n)]
    load = [0] * n
    for p in files:
        i = min(range(n), key=lambda k: (load[k], k))
        out[i].append(f"tests/{p.name}")
        load[i] += weight(p)
    return [sorted(x) for x in out]


if __name__ == "__main__":
    n, k = int(sys.argv[1]), int(sys.argv[2])
    if not 1 <= k <= n:
        sys.exit(f"deo {k} ne postoji (1..{n})")
    print("\n".join(parts(n)[k - 1]))
