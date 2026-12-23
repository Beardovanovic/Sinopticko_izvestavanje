"""BRPIS – pravi prenosivu (portable) verziju za Windows: folder + zip, bez instalacije.

Sadržaj:  BRPIS/            (folder u zip-u; u starijim verzijama Sinoptik/; ime zip fajla ostaje Sinoptik-…)
            python/            Windows "embeddable" Python + paketi (tools/portable/requirements.txt)
            sinoptik/, protocols/, main.py
            Sinoptik.bat, Sinoptik (sa konzolom).bat, provera_mreze.bat, server_task.bat
            Preuzmi model za diktiranje.bat, Preuzmi modele za poredjenje.bat, preuzmi_model.py
            Obuka diktata.bat, Zakazi obuku diktata.bat, Pripremi racunar za obuku diktata.bat, pripremi_obuku.py
            PILOT.md, REGISTAR.md, PROCITAJ.txt, sinoptik.ini.primer
            modeli/            Whisper modeli za diktiranje (~4,6 GB; bez njih: --bez-modela)
            tesseract/         drugo čitanje nalepnica preparata (v0.32.2): tesseract.exe + DLL-ovi, tessdata/eng
                               (tessdata_best), LICENCA.txt; bez njega program čita samo RapidOCR-om
            licence/           tekstovi licenci tuđih delova programa + SADRZAJ.txt (tools/portable/licence_paketa.py);
                               samo fajlovi, u programu se ne prikazuju

    python tools/portable/build_portable.py                    Python kojim je pokrenut (Windows; verzija mora biti
                                                               u EMBED_SHA256, npr. 3.14.11 kao u CI-ju)
    python tools/portable/build_portable.py --python 3.14.11   zadata verzija sa spiska (može i sa Linux-a)
    python tools/portable/build_portable.py --embed-zip python-3.14.11-embed-amd64.zip   bez preuzimanja (zbir se proverava)
    python tools/portable/build_portable.py --bez-modela       bez Whisper modela (manji paket; CI artefakt)
    python tools/portable/build_portable.py --modeli D:/modeli   modeli iz zadatog foldera umesto preuzimanja
    python tools/portable/build_portable.py --tesseract "C:/Program Files/Tesseract-OCR"   Tesseract 5 (UB Mannheim)

Modeli se preuzimaju jednom u build/cache/modeli (tools/portable/preuzmi_model.py) i kopiraju u paket.

Rezultat: build/portable/BRPIS/ i dist/Sinoptik-<verzija>-portable-win64.zip
"""
import argparse
import compileall
import fnmatch
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import check_python  # noqa: E402
sys.path.insert(0, str(HERE))
import licence_paketa  # noqa: E402
import preuzimanje  # noqa: E402

# BP1 (v0.156.1): dva build-a istog commit-a daju iste fajlove, a zamenjeno preuzimanje se ne može uvući u zip.
# Svako preuzimanje build-a je zakucano na verziju (ili oznaku izdanja) i na kontrolni zbir SHA-256; ako se zbir ne
# slaže, build staje (preuzimanje.download_checked). Paketi su u requirements-lock.txt, sa zbirovima, i instaliraju
# se sa pip --require-hashes. Tesseract (tesseract.exe i DLL-ovi) je iz Chocolatey paketa zakucane verzije
# (.github/workflows/windows.yml; Chocolatey sam proverava zbir instalacije).
EMBED_URL = "https://www.python.org/ftp/python/{v}/python-{v}-embed-amd64.zip"
# Windows "embeddable" Python: verzija -> SHA-256 zip-a sa python.org. Nova verzija se dodaje svesno, uz CI
# (PYTHON_VERSION u .github/workflows/*.yml mora biti na ovom spisku: proverava tests/test_ci_paketi.py).
EMBED_SHA256 = {
    "3.14.11": "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",   # 12663205 bajtova
}
# tessdata_best i licenca Tesseract-a: sa oznake izdanja (ne sa grane main), (url, sha256, veličina u bajtima)
TESSDATA = ("https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/4.1.0/eng.traineddata",
            "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba", 15400601)
TESS_LICENSE = ("https://raw.githubusercontent.com/tesseract-ocr/tesseract/5.5.0/LICENSE",
                "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30", 11358)
LOCK_FILE = HERE / "requirements-lock.txt"
TESS_DEFAULT = Path(r"C:\Program Files\Tesseract-OCR")
TESS_NOTE = """Tesseract OCR (drugo čitanje nalepnica preparata u BRPIS-u, v0.32.2)

tesseract.exe i DLL-ovi su iz Windows build-a Tesseract-a 5 (UB Mannheim, https://github.com/UB-Mannheim/tesseract),
model tessdata/eng.traineddata je iz https://github.com/tesseract-ocr/tessdata_best.
Tesseract i modeli su pod licencom Apache 2.0 (tekst ispod). Biblioteke u DLL-ovima (Leptonica, libpng, libjpeg,
libtiff, zlib, libwebp, libarchive, ICU …) imaju svoje slobodne licence (BSD/MIT/zlib i slične).
BRPIS ga pokreće samo lokalno; ništa se ne šalje van računara.

"""

# Qt delovi koje program ne koristi (koristi QtCore, QtGui, QtWidgets i QtPrintSupport – štampa narudžbenica
# laboratorije; njih ne dirati): alati za razvoj, Designer, QML/Quick,
# zaglavlja i skoro svi prevodi. Putanje su relativne prema site-packages/PySide6.
QT_REMOVE = [
    "*.exe",                                    # designer, linguist, lupdate, lrelease, uic, rcc, qml*, ...
    "Qt6Designer*.dll", "Qt6Qml*.dll", "Qt6Quick*.dll", "Qt6LabsQml*.dll", "Qt6Help*.dll", "Qt6UiTools*.dll",
    "Qt6Labs*.dll", "Qt6Lottie*.dll", "pyside6qml.*", "*.lib",
    "QtDesigner.*", "QtQml*.*", "QtQuick*.*", "QtHelp.*", "QtUiTools.*", "QtLabs*.*",
    "qml", "include", "typesystems", "glue", "scripts", "examples", "doc", "metatypes", "resources",
    "plugins/designer", "plugins/qmltooling", "plugins/qmllint", "plugins/qmlls", "plugins/scenegraph",
    "plugins/platforminputcontexts", "plugins/vectorimageformats", "plugins/sqldrivers", "lib",
    "*.pyi", "py.typed",
]
KEEP_TRANSLATIONS = ["qt_sr*.qm", "qtbase_sr*.qm"]     # srpski, ako postoji; ostali jezici se brišu

APP_FILES = {"main.py": "main.py", "docs/PILOT.md": "PILOT.md", "docs/REGISTAR.md": "REGISTAR.md",
             "docs/PREDLOG_TEKSTA.md": "PREDLOG_TEKSTA.md",
             "docs/UCENJE_DIKTATA.md": "UCENJE_DIKTATA.md",
             "tools/sinoptik.ini.primer": "sinoptik.ini.primer",
             "tools/diktiranje_recnik.txt.primer": "diktiranje_recnik.txt.primer"}
# Folder u zip-u. Starter na računarima (sinoptik/update.py, od v0.54.0) nalazi ga po sadržaju, ne po imenu;
# ime ZIP FAJLA (Sinoptik-<verzija>-portable-win64.zip) proverava i zato ostaje.
ZIP_FOLDER = "BRPIS"
PORTABLE_FILES = ["Sinoptik.bat", "Sinoptik (sa konzolom).bat", "provera_mreze.bat", "server_task.bat",
                  "PROCITAJ.txt", "Preuzmi model za diktiranje.bat", "Preuzmi modele za poredjenje.bat",
                  "Test diktiranja (paketno).bat", "Preuzmi model za predlog teksta.bat",
                  "preuzmi_model.py", "preuzmi_model_predloga.py",
                  "preuzimanje.py",          # zakucane verzije i kontrolni zbirovi svih preuzimanja (DL1, DL2, PT1)
                  # v0.60: GLM-OCR, treće čitanje nalepnica preparata (modeli\ocr, nije u zip-u)
                  "Preuzmi model za nalepnice.bat", "preuzmi_model_nalepnica.py",
                  # v0.67: DINOv2-small za proveru organa na fotografijama (modeli\organi, nije u zip-u)
                  "Preuzmi model za proveru organa.bat", "preuzmi_model_organa.py",
                  # provera organa, deo 3: zakazana obuka na Jakom računaru (--obuka-organa --ako-treba)
                  "Zakazi obuku provere organa.bat",
                  # v0.51: obuka modela diktata na jačem računaru (torch & co. instalira pripremi_obuku.py tamo)
                  "Obuka diktata.bat", "Zakazi obuku diktata.bat", "Pripremi racunar za obuku diktata.bat",
                  "pripremi_obuku.py"]


def app_version() -> str:
    for line in (ROOT / "sinoptik" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("__version__"):
            return line.split("=")[1].strip().strip("\"'")
    raise SystemExit("Nema __version__ u sinoptik/__init__.py")


def size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e6


def embed_sha256(version: str) -> str:
    sha = EMBED_SHA256.get(version)
    if sha is None:
        raise SystemExit(f"Python {version} nije na spisku proverenih embeddable verzija (EMBED_SHA256 u "
                         f"tools/portable/build_portable.py: {', '.join(EMBED_SHA256)}). Dodati je sa njenim SHA-256 "
                         "ili build pokrenuti sa --python <verzija sa spiska>.")
    return sha


def get_embed_zip(version: str, given: str | None, cache: Path) -> Path:
    sha = embed_sha256(version)
    if given:
        if not preuzimanje.file_ok(Path(given), sha):
            raise SystemExit(f"{given}: kontrolni zbir se ne slaže sa Python-om {version} sa python.org – ne koristi se.")
        return Path(given)
    dest = cache / f"python-{version}-embed-amd64.zip"
    if not preuzimanje.file_ok(dest, sha):
        url = EMBED_URL.format(v=version)
        print(f"Preuzimam {url}")
        preuzimanje.download_checked(url, dest, sha)
    return dest


def setup_python(pydir: Path, embed_zip: Path, ver: tuple[int, int]) -> None:
    with zipfile.ZipFile(embed_zip) as z:
        z.extractall(pydir)
    pth = pydir / f"python{ver[0]}{ver[1]}._pth"
    if not pth.exists():
        raise SystemExit(f"{pth.name} nije u {embed_zip.name} – da li je to embeddable Python {ver[0]}.{ver[1]}?")
    # putanje su relativne prema python/: paketi u Lib\site-packages, program (main.py, sinoptik\) u ..
    pth.write_text(f"python{ver[0]}{ver[1]}.zip\n.\nLib\\site-packages\n..\nimport site\n", encoding="ascii")


def install_packages(site: Path, ver: tuple[int, int]) -> None:
    site.mkdir(parents=True, exist_ok=True)
    # pun spisak sa kontrolnim zbirovima: svaki paket i svaka zavisnost tačno te verzije, proveren (BP1)
    subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-compile",
                    "--target", str(site), "--only-binary", ":all:", "--implementation", "cp",
                    "--python-version", f"{ver[0]}.{ver[1]}", "--platform", "win_amd64",
                    "--require-hashes", "-r", str(LOCK_FILE)], check=True)
    shutil.rmtree(site / "bin", ignore_errors=True)


def trim_qt(site: Path) -> None:
    qt = site / "PySide6"
    if not qt.is_dir():
        raise SystemExit("PySide6 nije instaliran")
    before = size_mb(qt)
    for pattern in QT_REMOVE:
        for p in qt.glob(pattern):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    tr = qt / "translations"
    if tr.is_dir():
        for p in tr.iterdir():
            if not any(fnmatch.fnmatch(p.name, k) for k in KEEP_TRANSLATIONS):
                shutil.rmtree(p) if p.is_dir() else p.unlink()
    print(f"Qt: {before:.0f} MB -> {size_mb(qt):.0f} MB")


def copy_app(out: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "sinoptik", out / "sinoptik", ignore=ignore)
    shutil.copytree(ROOT / "protocols", out / "protocols", ignore=ignore)
    for src, dst in APP_FILES.items():
        shutil.copy2(ROOT / src, out / dst)
    for name in PORTABLE_FILES:
        shutil.copy2(HERE / name, out / name)


def copy_models(out: Path, src: Path) -> None:
    sys.path.insert(0, str(ROOT))
    from sinoptik import dictation
    for name in (dictation.FINAL_MODEL, dictation.LIVE_MODEL):
        if dictation.model_path(name, src):
            shutil.copytree(src / name, out / "modeli" / name, ignore=shutil.ignore_patterns(".cache", ".git*"))
    if not dictation.model_path(dictation.FINAL_MODEL, out / "modeli"):
        raise SystemExit(f"Nema {dictation.FINAL_MODEL} u {src}")
    print(f"Modeli: {size_mb(out / 'modeli'):.0f} MB")


def _download(pin: tuple[str, str, int], dest: Path) -> Path:
    url, sha, size = pin
    if not preuzimanje.file_ok(dest, sha, size):
        print(f"Preuzimam {url}")
        preuzimanje.download_checked(url, dest, sha, size)
    return dest


def copy_tesseract(out: Path, src: Path, cache: Path) -> bool:
    """tesseract.exe + DLL-ovi iz instaliranog Tesseract-a (bez alata za treniranje), eng iz tessdata_best,
    licenca. False ako Tesseract nije nađen."""
    exe = src / "tesseract.exe"
    if not exe.is_file():
        return False
    dst = out / "tesseract"
    (dst / "tessdata").mkdir(parents=True)
    shutil.copy2(exe, dst)
    for dll in src.glob("*.dll"):
        shutil.copy2(dll, dst)
    shutil.copy2(_download(TESSDATA, cache / "tessdata_best" / "eng.traineddata"), dst / "tessdata")
    lic = _download(TESS_LICENSE, cache / "tessdata_best" / "LICENSE-tesseract.txt")
    (dst / "LICENCA.txt").write_text(TESS_NOTE + lic.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    print(f"Tesseract: {size_mb(dst):.0f} MB")
    return True


def make_zip(folder: Path, zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    zip_path.unlink(missing_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(folder.parent))


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--python", help="puna verzija embeddable Python-a sa spiska EMBED_SHA256, npr. 3.14.11 (podrazumevano: ovaj Python)")
    ap.add_argument("--embed-zip", help="već preuzet python-X.Y.Z-embed-amd64.zip")
    ap.add_argument("--out", default=str(ROOT / "build" / "portable"), help="folder za build")
    ap.add_argument("--no-zip", action="store_true", help="samo folder, bez zip-a")
    ap.add_argument("--bez-modela", action="store_true", help="bez Whisper modela za diktiranje")
    ap.add_argument("--proxy", help="proxy za preuzimanje, npr. http://192.168.10.254:8080 (podrazumevano: Windows)")
    ap.add_argument("--modeli", help="folder sa već preuzetim modelima (whisper-large-v3, whisper-large-v3-turbo)")
    ap.add_argument("--tesseract", help=f"folder instaliranog Tesseract-a 5 (podrazumevano: {TESS_DEFAULT})")
    ap.add_argument("--tesseract-obavezan", action="store_true", help="greška ako Tesseract nije nađen (CI)")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(HERE))
    from preuzmi_model import use_proxy                 # proxy bolnice: Python, pip i modeli
    proxy = use_proxy(a.proxy)
    if proxy:
        print(f"Proxy: {proxy}")

    full = a.python or platform.python_version()
    ver = tuple(int(x) for x in full.split(".")[:2])
    if check_python.main(["--version", f"{ver[0]}.{ver[1]}"]) != 0:      # npr. 3.15 bez sqlcipher3-wheels
        return 1

    version = app_version()
    out = Path(a.out) / ZIP_FOLDER
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    print(f"BRPIS {version}, Python {full} -> {out}")

    setup_python(out / "python", get_embed_zip(full, a.embed_zip, ROOT / "build" / "cache"), ver)
    site = out / "python" / "Lib" / "site-packages"
    install_packages(site, ver)
    trim_qt(site)
    copy_app(out)
    if not copy_tesseract(out, Path(a.tesseract) if a.tesseract else TESS_DEFAULT, ROOT / "build" / "cache"):
        if a.tesseract_obavezan:
            raise SystemExit("Tesseract nije nađen (--tesseract)")
        print("UPOZORENJE: Tesseract nije nađen – nalepnice preparata će čitati samo RapidOCR (bez drugog čitanja)")
    if not a.bez_modela:
        src = Path(a.modeli) if a.modeli else ROOT / "build" / "cache" / "modeli"
        if not a.modeli:
            subprocess.run([sys.executable, str(HERE / "preuzmi_model.py"), "--u", str(src)]
                           + (["--proxy", proxy] if proxy else []), check=True)
        copy_models(out, src)
    for warning in licence_paketa.write(out, site, full, version):
        print(f"UPOZORENJE (licence): {warning}")
    print(f"Licence: {len(list((out / 'licence').rglob('*')))} fajlova u licence\\")
    if sys.version_info[:2] == ver:            # .pyc samo kada se pravi istim Python-om (brži prvi start)
        compileall.compile_dir(out, quiet=1, workers=0)
    print(f"Folder: {out} ({size_mb(out):.0f} MB)")

    if not a.no_zip:
        zip_path = ROOT / "dist" / f"Sinoptik-{version}-portable-win64.zip"
        make_zip(out, zip_path)
        print(f"Zip: {zip_path} ({zip_path.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
