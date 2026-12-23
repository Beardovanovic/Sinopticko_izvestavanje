"""CI (CI1, v0.156.1): the tests run on exactly the package versions the zip ships.

    python tools/ci/check_lock.py [tools/portable/requirements-lock.txt]

Reads the lock file (name==version per package, with markers and --hash lines) and compares every entry whose
marker applies to this Python with the version installed here. Fails when one is missing or has another version
(for example when a test-only tool such as pytest pulled in a newer copy of a shipped package). Prints what it
checked. Uses only the standard library and `packaging` (which is in the lock)."""
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "tools" / "portable" / "requirements-lock.txt"
_ENTRY = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?\s*$")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def entries(path: Path) -> list[tuple[str, str, str | None]]:
    """(name, version, marker or None) of every package line of a pip/uv lock file."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _ENTRY.match(line)
        if m:
            out.append((norm(m.group(1)), m.group(2), (m.group(3) or "").strip() or None))
    return out


def applies(marker: str | None) -> bool:
    if not marker:
        return True
    from packaging.markers import Marker
    return Marker(marker).evaluate()


def main(argv: list[str]) -> int:
    lock = Path(argv[0]) if argv else LOCK
    want = [(n, v) for n, v, m in entries(lock) if applies(m)]
    if not want:
        print(f"::error::{lock}: nema nijednog paketa")
        return 1
    bad = []
    for name, version in want:
        try:
            got = metadata.version(name)
        except metadata.PackageNotFoundError:
            bad.append(f"{name}=={version}: nije instaliran")
            continue
        if got != version:
            bad.append(f"{name}=={version}: instaliran je {got}")
    for b in bad:
        print(f"::error::{b}")
    print(f"{len(want)} paketa iz {lock.name}: " + ("sve verzije su iste kao u zip-u" if not bad else
                                                    f"{len(bad)} se ne slaže"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
