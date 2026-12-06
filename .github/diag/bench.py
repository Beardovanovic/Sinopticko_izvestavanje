"""Temporary CI diagnosis (CI thread, 6 Dec 2026): file and SQLite speed in a folder. Removed before merge."""
import os, sqlite3, sys, time, tempfile, pathlib

def bench(base):
    base = pathlib.Path(base)
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"{base}: not available ({e})"); return
    d = pathlib.Path(tempfile.mkdtemp(dir=base))
    t = time.perf_counter()
    for i in range(300):
        p = d / f"f{i}.tmp"; p.write_bytes(b"x" * 4096); p.unlink()
    files = time.perf_counter() - t
    con = sqlite3.connect(d / "a.db"); con.execute("PRAGMA journal_mode=DELETE"); con.execute("create table t(x)")
    con.commit()
    t = time.perf_counter()
    for i in range(200):
        con.execute("insert into t values (?)", (i,)); con.commit()
    commits = time.perf_counter() - t
    con.close()
    print(f"{base}: 300 file create+delete {files:.2f}s | 200 sqlite commits {commits:.2f}s ({commits/200*1000:.1f} ms each)")

for b in sys.argv[1:]:
    bench(b)
