"""Provera gotove prenosive verzije, pokrenuta NJENIM Python-om (CI, ili ručno posle build-a):

    build\\portable\\BRPIS\\python\\python.exe tools\\portable\\smoke_test.py

Proverava da su na mestu Python, paketi (posle skraćivanja Qt-a), šifrovanje, protokoli i glavni prozor, i da
radi "--provera" kao iz provera_mreze.bat. Od v0.156.1 (CI3): svaki fajl koji build_portable.py stavlja u zip, i
baza slučajeva kakva je na serveru – šifrovana, sa nalogom table "Skener", otvorena samo za čitanje (i kroz mrežnu
putanju \\localhost\\X$\\…, gde je računar ima). Izlaz 0 = sve u redu.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # bez ekrana (CI)


def _memory_mb() -> float:
    """Radni skup procesa (Windows) ili RSS (Linux), u MB."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi")
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return pmc.WorkingSetSize / 1e6
    try:
        return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError):
        return 0.0


def step(name):
    print(f"- {name}", flush=True)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    bundle = Path(sys.executable).resolve().parent.parent
    print(f"Prenosiva verzija: {bundle}\nPython {sys.version}")
    assert (bundle / "main.py").is_file(), "main.py nije u folderu prenosive verzije"
    assert (bundle / "python" / "pythonw.exe").is_file(), "nedostaje python/pythonw.exe"
    # CI3 (v0.156.1): spisak je isti kao u build_portable.py (ranije ručni spisak bez fajlova dodatih posle v0.51)
    sys.path.insert(0, str(HERE))       # embeddable Python (._pth) ne dodaje folder skripte sam
    import build_portable
    names = list(build_portable.APP_FILES.values()) + list(build_portable.PORTABLE_FILES)
    missing = [n for n in names if not (bundle / n).is_file()]
    assert not missing, f"nedostaje u prenosivoj verziji: {', '.join(missing)}"
    print(f"  svih {len(names)} fajlova programa je tu")

    step("licence (folder licence, bez prikaza u programu)")
    lic = bundle / "licence"
    for name in ("SADRZAJ.txt", "MODELI.txt", "LGPL-3.0.txt", "GPL-3.0.txt", "x264-COPYING.txt",
                 "NVIDIA-cuDNN-License.txt", "SQLCipher-LICENSE.md", "OpenSSL-LICENSE.txt", "Python-LICENSE.txt"):
        assert (lic / name).is_file() and (lic / name).stat().st_size > 500, f"nedostaje licence/{name}"
    index = (lic / "SADRZAJ.txt").read_text(encoding="utf-8-sig")
    assert "PySide6-Essentials" in index and "x264" in index, "SADRZAJ.txt licenci nije potpun"

    step("paketi i Sinoptik iz prenosive verzije")
    import docx  # noqa: F401
    import openpyxl  # noqa: F401
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401  (v0.51: šifrovani diktati)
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

    step("baza slučajeva kao na serveru: šifrovana CaseDB, nalog table Skener, samo za čitanje (CI3)")
    from sinoptik import scanner_orders as SO
    from sinoptik.db import CaseDB
    with tempfile.TemporaryDirectory() as tmp:
        path, key = Path(tmp) / "Sinoptik" / "sinoptik.db", storage.new_key()
        db = CaseDB(path, key=key)
        raw = getattr(db.conn, "raw", db.conn)          # v0.158.0: CaseDB.conn je zamena (SharedConnection)
        assert type(raw).__module__.startswith("sqlcipher3"), f"CaseDB nije šifrovana: {type(raw)}"
        with db.conn:
            db.conn.execute("INSERT INTO scanner_orders (folder, created_at, reason, readings) VALUES (?,?,?,?)",
                            ("preparat-proba", "2026-12-23T10:00:00Z", SO.UNREADABLE, '{"a": "10741/26"}'))
        rows = SO.open_orders(db.conn)                  # C50: tabla Skener na šifrovanoj bazi
        assert [(r["folder"], r["readings"]) for r in rows] == [("preparat-proba", {"a": "10741/26"})], rows
        assert SO.get(db.conn, "preparat-proba")["reason"] == SO.UNREADABLE
        db.conn.close()
        assert not storage.is_plain_sqlite(path) and b"preparat-proba" not in path.read_bytes(), "baza nije šifrovana"
        ways = [path]
        if sys.platform == "win32" and len(path.drive) == 2:          # C1: mrežna putanja \\SERVER\Folder
            share = Path(f"\\\\localhost\\{path.drive[0]}$\\") / path.relative_to(path.anchor)
            if share.exists():
                ways.append(share)
            else:
                print(f"  {share}: administrativni deo ovde nije dostupan; samo za čitanje proveravano preko {path}")
        for p in ways:
            assert storage.verify(p, key) == 0, p        # samo za čitanje (kao premeštanje baze i oporavak ključa)
            c = storage.connect(p, key, readonly=True)
            try:
                assert c.execute("SELECT count(*) FROM scanner_orders").fetchone()[0] == 1
                try:
                    c.execute("DELETE FROM scanner_orders")
                except storage.Errors:
                    pass
                else:
                    raise AssertionError(f"otvaranje samo za čitanje dozvoljava upis: {p}")
            finally:
                c.close()
            print(f"  samo za čitanje: {p}")
        db = CaseDB(path, key=key, create=False)        # drugi računar otvara postojeću bazu
        assert SO.get(db.conn, "preparat-proba") is not None
        db.conn.close()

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

    step("laboratorija: tabla i štampa narudžbenice (QtPrintSupport, u PDF)")
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
    from sinoptik.ui.lab_orders import print_html
    from sinoptik.ui.lab_window import LabWindow  # noqa: F401
    QPrinterInfo.availablePrinterNames()             # spisak štampača se čita bez greške (može biti prazan)
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "narudzbenica.pdf"
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(str(pdf))
        print_html("<html><body><b>Narudžbenica za dodatnu obradu materijala – proba</b></body></html>",
                   printer=printer)
        del printer                                  # datoteka se oslobađa pre brisanja privremenog foldera
        assert pdf.read_bytes().startswith(b"%PDF"), "narudžbenica nije odštampana u PDF"

    step("skenirani preparati (pydicom, RapidOCR)")
    import pydicom  # noqa: F401
    from sinoptik import ocr
    from sinoptik.ui.slides import SlidePanel  # noqa: F401
    assert ocr.available(), "RapidOCR nije dostupan"
    import cv2
    import numpy as np
    img = np.full((240, 640, 3), 230, np.uint8)
    cv2.putText(img, "10741/26", (40, 150), cv2.FONT_HERSHEY_SIMPLEX, 3, (20, 20, 20), 6)
    ok, jpg = cv2.imencode(".jpg", img)
    assert ok, f"OpenCV {cv2.__version__} ne pravi JPEG"
    back = cv2.imdecode(np.frombuffer(jpg.tobytes(), np.uint8), cv2.IMREAD_COLOR)     # v0.60.2
    assert back is not None and back.shape == img.shape, f"OpenCV {cv2.__version__} ne otvara JPEG"
    print(f"  OpenCV {cv2.__version__}: JPEG se pravi i otvara")
    lines = ocr.read_lines(jpg.tobytes())
    assert any("10741/26" in t.replace(" ", "") for t in lines), f"OCR nije pročitao broj: {lines}"
    import rapidocr  # noqa: F401                      # v0.32.2: RapidOCR 3 (PP-OCRv6), ne stari rapidocr_onnxruntime

    step("drugo čitanje nalepnica (Tesseract iz foldera tesseract)")
    assert ocr.ENGINE_B.exe is not None and Path(ocr.ENGINE_B.exe).resolve().is_relative_to(bundle), \
        f"Tesseract nije iz paketa: {ocr.ENGINE_B.exe}"
    assert (bundle / "tesseract" / "LICENCA.txt").is_file(), "nema licence Tesseract-a"
    assert ocr.ENGINE_B.available(), ocr.ENGINE_B.check()[1]
    from sinoptik import slides
    r = slides.read_label(jpg.tobytes(), ocr.read_label_lines, ocr.second_engine())
    assert r.second and r.case_b == "10741/26", f"Tesseract nije pročitao broj: {r}"
    print(f"  {ocr.status()}")

    step("kod na fotografiji makroskopije (zxing-cpp, libdmtx) – v0.63")
    import zxingcpp  # noqa: F401
    from sinoptik import casecode, datamatrix
    casecode.ensure_distutils_version()                 # pylibdmtx traži distutils, kog nema od Python-a 3.12
    from pylibdmtx import pylibdmtx  # noqa: F401   (OSError ako libdmtx DLL nije u paketu)
    from sinoptik.ui.casecode import render_photo_tag
    assert casecode.read_image_codes(render_photo_tag("10741/26", "qr", "a6")) == ["10741/26"], "oznaka nije pročitana"
    m = datamatrix.encode("10741/26-000001")
    g = np.full(((len(m) + 4) * 8, (len(m) + 4) * 8), 255, np.uint8)
    for y, row in enumerate(m):
        for x, v in enumerate(row):
            if v:
                g[(y + 2) * 8:(y + 3) * 8, (x + 2) * 8:(x + 3) * 8] = 0
    assert casecode.decode_dmtx(g) == ["10741/26-000001"], "libdmtx nije pročitao DataMatrix"

    step("provera pravopisa (spylls, rečnici sr-Latn i en_US) – P16")
    import time
    from sinoptik import spell
    assert spell._engine() is not None                 # spylls iz sinoptik\vendor
    before = _memory_mb()
    t = time.monotonic()
    chk = spell.Checker()
    chk.start({})
    assert chk.wait(300), "rečnici se nisu učitali za 5 min"
    assert chk.error is None and len(chk.dicts) == 2, chk.error
    print(f"  učitano za {time.monotonic() - t:.1f} s, memorija +{_memory_mb() - before:.0f} MB")
    bad = [w for _, _, w in chk.misspelled("Invazivni karcinom dojke, the tumour, karcinmo.")]
    assert bad == ["karcinmo"], bad
    chk.own.add("karcinom")                             # kao reč iz šablona: brzi predlog, bez motora
    t = time.monotonic()
    quick = chk.quick_suggest("karcinmo")
    print(f"  brzi predlozi (naše liste) za 'karcinmo': {quick} ({(time.monotonic() - t) * 1000:.0f} ms)")
    assert "karcinom" in quick, quick
    t = time.monotonic()
    print(f"  predlozi rečnika za 'karcinmo': {chk.suggest('karcinmo')} ({time.monotonic() - t:.1f} s, "
          f"granica {spell.SUGGEST_SECONDS:.0f} s)")
    chk = None

    step("diktiranje (faster-whisper, sounddevice / PortAudio)")
    import faster_whisper  # noqa: F401
    import numpy as np
    import sounddevice  # noqa: F401   (OSError ako PortAudio DLL nije u paketu)
    import huggingface_hub  # noqa: F401  (preuzmi_model.py)
    from sinoptik import dictation
    from sinoptik import dictation_compare
    from sinoptik.ui.dictation import DictationBar  # noqa: F401
    from sinoptik.ui.dictation_compare import CompareDialog  # noqa: F401
    root = dictation.model_root()
    print(f"  modeli: {root}; {dictation.status().message}")
    live, final = dictation.models(root)
    if os.environ.get("SINOPTIK_PROVERA_MODELA") == "da" or final:
        assert final, f"nema Whisper modela u {root}"
        import time
        m = dictation.Models(root)
        t = time.monotonic()
        m.start()
        assert m.ready.wait(900), "model se nije učitao za 15 min"
        assert not m.error, m.error
        print(f"  učitano za {time.monotonic() - t:.0f} s ({final.name}, uživo: {live.name})")
        sr = dictation.SAMPLE_RATE
        tone = (0.05 * np.sin(2 * np.pi * 220 * np.arange(2 * sr) / sr)).astype("float32")
        for is_final in (False, True):
            t = time.monotonic()
            text = m.transcribe(tone, final=is_final, prompt=dictation.load_prompt())
            print(f"  prepis ({'konačni' if is_final else 'uživo'}) za {time.monotonic() - t:.1f} s: {text!r}")
            assert isinstance(text, str)
        m = None
        # poređenje modela (Podešavanja → Poređenje modela za diktiranje) sa pravim modelom, na jednom uzorku
        with tempfile.TemporaryDirectory() as tmp:
            dictation_compare.add_sample(tone, "Proba.", Path(tmp))
            t = time.monotonic()
            res = dictation_compare.compare([final.name], dictation_compare.list_samples(Path(tmp)),
                                            loader=lambda n: dictation_compare.whisper_engine(n, root))
            assert res and not res[0].error and len(res[0].samples) == 1, res[0].error
            print(f"  poređenje ({final.name}, {res[0].device}) za {time.monotonic() - t:.0f} s")
            print("  " + dictation_compare.report(res).replace("\n", "\n  ").rstrip())

    step("učenje diktata: FLAC (PyAV) i šifrovanje snimka (cryptography)")
    import numpy as np
    from sinoptik import dictation_learn as dl
    tone = (0.2 * np.sin(np.linspace(0, 2000, dl.SAMPLE_RATE * 2))).astype("float32")
    flac = dl.encode_flac(tone)
    assert flac[:4] == b"fLaC", "FLAC nije napravljen"
    blob = dl.encrypt(b"k" * 32, flac, "probni")
    assert dl.decrypt(b"k" * 32, blob, "probni") == flac
    assert abs(len(dl.decode_flac(flac)) - len(tone)) < 10, "FLAC se ne čita nazad"

    step("provera organa na fotografijama (onnxruntime, Pillow, numpy) – v0.67")
    from PIL import Image
    from sinoptik import organ_check as oc
    from sinoptik.ui.organ_check import OrganCheckDialog  # noqa: F401
    groups = oc.load_groups()
    assert len(groups.order) == 18, f"grupa organa: {len(groups.order)}"
    x = oc.preprocess(Image.new("RGB", (640, 480), (180, 90, 80)))
    assert x.shape == (3, oc.CROP, oc.CROP), x.shape
    import onnxruntime  # noqa: F401
    ok, why = oc.model_ready()
    print(f"  {'model je tu: ' if ok else ''}{why}")      # nije u zip-u: bez modela je provera isključena
    assert (bundle / "preuzmi_model_organa.py").is_file(), "nema preuzmi_model_organa.py"
    from sinoptik import organ_train  # noqa: F401  (deo 3: --obuka-organa iz zakazanog zadatka)
    assert (bundle / "Zakazi obuku provere organa.bat").is_file(), "nema Zakazi obuku provere organa.bat"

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
