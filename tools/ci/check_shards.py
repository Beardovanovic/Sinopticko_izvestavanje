"""CI (Windows, v0.120.2): proves that the parallel test parts (tools/ci/shard.py) ran every test exactly once.

    python tools/ci/check_shards.py COLLECTED.txt RESULT.xml [RESULT.xml ...]

COLLECTED.txt is the output of `pytest --collect-only -q` over the whole suite (one test id per line). Each
RESULT.xml is a junit xml of one part (the parallel run of its files, and the serial run). Fails when a
collected test is missing from the results, when a test ran twice, or when a result names a test that was not
collected. The 0 failed / 0 skipped check stays in tools/ci/check_results.py."""
import sys
import xml.etree.ElementTree as E
from collections import Counter


def from_id(test_id: str) -> str:
    """tests/test_a.py::TestB::test_c[x/y::z] -> tests.test_a.TestB::test_c[x/y::z] (junit classname::name)."""
    base, br, params = test_id.partition("[")
    parts = base.split("::")
    module = parts[0][:-3] if parts[0].endswith(".py") else parts[0]
    classname = ".".join([module.replace("/", ".").replace("\\", ".")] + parts[1:-1])
    return f"{classname}::{parts[-1]}{br}{params}"


def collected(path: str) -> list[str]:
    """Test ids are the first block of lines; the block ends at the first empty line (then come the count and
    any warnings summary, whose lines must not be read as tests)."""
    ids = []
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\r\n")
        if not line.strip():
            if ids:
                break
            continue
        if "::" in line and " " not in line.split("[")[0]:
            ids.append(from_id(line.strip()))
    return ids


def ran(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        for tc in E.parse(p).getroot().iter("testcase"):
            out.append(f"{tc.get('classname')}::{tc.get('name')}")
    return out


if __name__ == "__main__":
    want, got = collected(sys.argv[1]), ran(sys.argv[2:])
    count = Counter(got)
    missing = sorted(set(want) - set(got))
    extra = sorted(set(got) - set(want))
    twice = sorted(t for t, c in count.items() if c > 1)
    print(f"prikupljeno {len(want)} testova (jedinstvenih {len(set(want))}), u rezultatima {len(got)}"
          f" iz {len(sys.argv) - 2} xml fajlova")
    for label, items in (("nije pokrenut", missing), ("pokrenut vise puta", twice), ("nije prikupljen", extra)):
        for t in items[:30]:
            print(f"::error::{label}: {t}")
        if len(items) > 30:
            print(f"::error::... i jos {len(items) - 30} ({label})")
    ok = bool(want) and not missing and not twice and not extra and len(set(want)) == len(want)
    print("svaki test je pokrenut tacno jednom" if ok else "::error::delovi testova se ne slazu sa prikupljenim")
    sys.exit(0 if ok else 1)
