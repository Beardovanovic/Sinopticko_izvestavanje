"""Temporary CI diagnosis (CI thread, 6 Dec 2026): file and SQLite speed in a folder. Removed before merge."""
import os, sqlite3, sys, time, tempfile, pathlib

def bench(base):
    base = pathlib.Path(base); base.mkdir(parents=True, exist_ok=True)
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
    con.execute("PRAGMA synchronous=OFF")
    t = time.perf_counter()
    for i in range(200):
        con.execute("insert into t values (?)", (i,)); con.commit()
    nosync = time.perf_counter() - t
    con.close()
    try:
        import sqlcipher3
        t = time.perf_counter()
        for i in range(5):
            c = sqlcipher3.connect(str(d / f"e{i}.db")); c.execute("PRAGMA key=\"x'" + "ab" * 32 + "'\"")
            c.execute("create table t(x)"); c.commit(); c.close()
        cipher = (time.perf_counter() - t) / 5
    except Exception as e:
        cipher = repr(e)
    print(f"{base}: 300 file create+delete {files:.2f}s | 200 sqlite commits (DELETE journal) {commits:.2f}s"
          f" | 200 commits synchronous=OFF {nosync:.2f}s | sqlcipher open+create per db {cipher}")

for b in sys.argv[1:]:
    bench(b)
