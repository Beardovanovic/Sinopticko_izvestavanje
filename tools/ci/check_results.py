"""CI: judges a test run by its junit xml files, not by pytest's exit code.

On Linux the process sometimes crashes at exit after passing (Qt shutdown); on Windows a PowerShell step
does not stop on a native command's exit code. Each argument is FILE:MIN, MIN being the fewest tests that
file must hold (so a run that collected nothing, or a missing file, also fails). Every file must have
0 failed, 0 errors and 0 skipped. Exit code 0 only when all files pass."""
import sys
import xml.etree.ElementTree as E


def check(path: str, least: int) -> bool:
    try:
        s = E.parse(path).getroot()
    except (OSError, E.ParseError) as e:
        print(f"::error::{path}: nema ispravnog xml-a ({e})")
        return False
    s = s if s.tag == "testsuite" else s[0]
    n, f, err, sk = (int(s.get(k, 0)) for k in ("tests", "failures", "errors", "skipped"))
    print(f"{path}: {n} testova, {f} palo, {err} gresaka, {sk} preskoceno")
    ok = True
    if f or err:
        print(f"::error::{path}: {f} palih testova i {err} gresaka"); ok = False
    if sk:
        print(f"::error::{path}: {sk} testova je preskoceno"); ok = False
    if n < least:
        print(f"::error::{path}: samo {n} testova (ocekivano bar {least})"); ok = False
    return ok


if __name__ == "__main__":
    results = [check(a.rsplit(":", 1)[0], int(a.rsplit(":", 1)[1])) for a in sys.argv[1:]]
    sys.exit(0 if results and all(results) else 1)
