"""Provera gotove prenosive verzije, pokrenuta NJENIM Python-om (CI, ili ručno posle build-a):

    build\\portable\\Sinoptik\\python\\python.exe tools\\portable\\smoke_test.py

Proverava da su na mestu Python, paketi (posle skraćivanja Qt-a), šifrovanje, protokoli i glavni prozor, i da
radi "--provera" kao iz provera_mreze.bat. Izlaz 0 = sve u redu.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # bez ekrana (CI)


def step(name):
    print(f"- {name}", flush=True)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    bundle = Path(sys.executable).resolve().parent.parent
    print(f"Prenosiva verzija: {bundle}\nPython {sys.version}")
    assert (bundle / "main.py").is_file(), "main.py nije u folderu prenosive verzije"
    for name in ("Sinoptik.bat", "Sinoptik (sa konzolom).bat", "provera_mreze.bat", "server_task.bat",
                 "PILOT.md", "REGISTAR.md", "PROCITAJ.txt", "sinoptik.ini.primer", "python/pythonw.exe"):
        assert (bundle / name).is_file(), f"nedostaje {name}"

    step("paketi i Sinoptik iz prenosive verzije")
    import docx  # noqa: F401
    import openpyxl  # noqa: F401
    import sinoptik
    from sinoptik import storage
    assert Path(sinoptik.__file__).resolve().is_relative_to(bundle), f"sinoptik je učitan van paketa: {sinoptik.__file__}"
    assert storage.app_dir() == bundle, f"app_dir {storage.app_dir()} != {bundle} (sinoptik.ini ne bi bio nađen)"

    step("šifrovanje (sqlcipher3)")
    assert storage.cipher_available(), "sqlcipher3 nije dostupan – šifrovana baza ne bi radila"
    with tempfile.TemporaryDirectory() as tmp:
        db, key = Path(tmp) / "s.db", storage.new_key()
        c = storage.connect(db, key)
        c.execute("CREATE TABLE t (x TEXT)")
        c.execute("INSERT INTO t VALUES ('PID-PROBA-4242')")
        c.commit()
        c.close()
        raw = db.read_bytes()
        assert not storage.is_plain_sqlite(db) and b"PID-PROBA-4242" not in raw, "baza nije šifrovana"
        c = storage.connect(db, key)
        assert c.execute("SELECT x FROM t").fetchone()[0] == "PID-PROBA-4242"
        c.close()

    step("protokoli")
    from sinoptik.engine import load_all
    protocols = load_all(bundle / "protocols")
    assert len(protocols) >= 100, f"samo {len(protocols)} protokola"

    step("Qt (QtCore, QtGui, QtWidgets) i glavni prozor")
    from PySide6.QtWidgets import QApplication, QLabel
    import sinoptik.ui.main_window  # noqa: F401  (uvozi ceo korisnički interfejs)
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    w = QLabel("Sinoptik")
    w.show()
    app.processEvents()
    w.close()

    step("main.py --provera (kao provera_mreze.bat)")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, APPDATA=tmp, PROGRAMDATA=tmp)
        r = subprocess.run([sys.executable, str(bundle / "main.py"), "--provera", tmp], env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        print(r.stdout[-2000:], r.stderr[-2000:])
        assert r.returncode in (0, 1), f"--provera je vratio {r.returncode}"
        reports = list((Path(tmp) / "Sinoptik").glob("provera_*.txt"))
        assert reports, "izveštaj provere nije napravljen"
        text = reports[0].read_text(encoding="utf-8", errors="replace")
        assert "NIJE dostupno" not in text, "provera kaže da šifrovanje nije dostupno"

    print("OK: prenosiva verzija radi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
