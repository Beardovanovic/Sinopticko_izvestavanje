"""Folder licence\\ u prenosivoj verziji: tekstovi licenci delova BRPIS-a koje su napisali drugi.

Samo tekstualni fajlovi u zip-u; u programu se ništa ne prikazuje (Bojan, 3. dec 2026: bez ekrana
"Izvori i licence"). Pozadina: licencni pregled od 2. dec 2026 – paketi ne nose sve licence koje traže
(Qt LGPL, FFmpeg/x264/x265, cuDNN i Intel OpenMP u ctranslate2, SQLCipher/OpenSSL, Mesa, Python).

    licence/SADRZAJ.txt     spisak: deo programa, verzija, licenca, fajl (pravi se pri svakom build-u)
    licence/*.txt, *.md     izvorni tekstovi licenci, bez izmena (tools/portable/licence/; izvor svakog je
                            naveden u KOMPONENTE i u SADRZAJ.txt)
    licence/MODELI.txt      modeli koji se preuzimaju posebno (nisu u zip-u) i skupovi podataka
    licence/paketi/<paket>-<verzija>/   kopije licenci iz samih Python paketa (*.dist-info)

Tekstove u tools/portable/licence/ ne pisati napamet: uzimati ih od autora (iz paketa ili repozitorijuma).
"""
import re
import shutil
from dataclasses import dataclass, field
from email.parser import HeaderParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEXTS = HERE / "licence"
INDEX = "SADRZAJ.txt"
MODELS = "MODELI.txt"
MODEL_TEXTS = ("Apache-2.0.txt", "Whisper-LICENSE.txt", "llama.cpp-LICENSE.txt")    # navodi ih MODELI.txt
EOL = "\r\n"                                    # kao PROCITAJ.txt: čita se u Notepad-u na Windows-u


@dataclass(frozen=True)
class Komponenta:
    name: str                                   # deo programa
    package: str | None                         # Python paket u kome je (za verziju); None = Python sam
    licence: str
    files: tuple[str, ...]                      # u tools/portable/licence/
    source: str                                 # odakle su tekstovi
    covers: tuple[str, ...] = field(default=())  # paketi čiju licencu ovaj unos daje (paket je ne nosi)
    where: str | None = None                    # deo koji nije u Python paketu (npr. rečnici u sinoptik\data)


_GPL = ("LGPL-3.0.txt", "GPL-3.0.txt", "GPL-2.0.txt")
KOMPONENTE = (
    Komponenta("Qt 6 (PySide6-Essentials i shiboken6)", "PySide6-Essentials",
               "LGPL-3.0 (Qt nudi i GPL-2.0 i GPL-3.0). Qt DLL-ovi su neizmenjeni, u python\\Lib\\site-packages"
               "\\PySide6, i mogu se zameniti drugom verzijom. Izvorni kod: https://code.qt.io",
               _GPL, "https://github.com/qt/qtbase/tree/v6.12.0/LICENSES",
               covers=("pyside6-essentials", "shiboken6")),
    Komponenta("Mesa llvmpipe (opengl32sw.dll, u PySide6)", "PySide6-Essentials", "MIT i Boost 1.0",
               ("Mesa-llvmpipe.txt",), "https://doc.qt.io/qt-6/qt-attribution-llvmpipe.html"),
    Komponenta("FFmpeg 9 (avcodec, avformat, avutil … u av.libs)", "av",
               "LGPL-3.0 ili novija (build sa --enable-version3, kako ga prijavljuje avutil); "
               "FFmpeg je inače LGPL-2.1 ili novija", ("FFmpeg-LICENSE.md", "LGPL-2.1.txt", "LGPL-3.0.txt",
                                                       "GPL-3.0.txt"),
               "https://github.com/FFmpeg/FFmpeg/tree/n9.0.2"),
    Komponenta("x264 (libx264 u av.libs)", "av", "GPL-2.0 ili novija", ("x264-COPYING.txt", "GPL-2.0.txt"),
               "https://github.com/mirror/x264/blob/master/COPYING"),
    Komponenta("x265 (libx265 u av.libs)", "av", "GPL-2.0 ili novija", ("x265-COPYING.txt", "GPL-2.0.txt"),
               "https://github.com/videolan/x265/blob/master/COPYING"),
    Komponenta("dav1d (u av.libs)", "av", "BSD-2-Clause", ("dav1d-COPYING.txt",),
               "https://github.com/videolan/dav1d/blob/master/COPYING"),
    Komponenta("Opus (u av.libs)", "av", "BSD-3-Clause", ("opus-COPYING.txt",),
               "https://github.com/xiph/opus/blob/main/COPYING"),
    Komponenta("libvpx (u av.libs)", "av", "BSD-3-Clause, sa izjavom o patentima",
               ("libvpx-LICENSE.txt", "libvpx-PATENTS.txt"), "https://github.com/webmproject/libvpx"),
    Komponenta("SVT-AV1 (u av.libs)", "av", "BSD-3-Clause-Clear, sa izjavom o patentima (AOM)",
               ("SVT-AV1-LICENSE.md", "SVT-AV1-PATENTS.md"), "https://github.com/AOMediaCodec/SVT-AV1"),
    Komponenta("libvmaf (u av.libs)", "av", "BSD-2-Clause-Patent", ("vmaf-LICENSE.txt",),
               "https://github.com/Netflix/vmaf/blob/master/LICENSE"),
    Komponenta("libvpl (u av.libs)", "av", "MIT", ("libvpl-LICENSE.txt",),
               "https://github.com/intel/libvpl/blob/main/LICENSE"),
    Komponenta("libwebp (u av.libs)", "av", "BSD-3-Clause, sa izjavom o patentima",
               ("libwebp-COPYING.txt", "libwebp-PATENTS.txt"), "https://github.com/webmproject/libwebp"),
    Komponenta("libiconv i LAME/libmp3lame (u av.libs)", "av", "LGPL", ("LGPL-2.1.txt",),
               "https://github.com/FFmpeg/FFmpeg/blob/n9.0.2/COPYING.LGPLv2.1"),
    Komponenta("zlib (u av.libs)", "av", "zlib", ("zlib-LICENSE.txt",),
               "https://github.com/madler/zlib/blob/master/LICENSE"),
    Komponenta("GCC runtime (libgcc, libstdc++ u av.libs)", "av",
               "GPL-3.0 sa GCC Runtime Library Exception", ("GCC-RUNTIME-EXCEPTION.txt", "GPL-3.0.txt"),
               "https://github.com/gcc-mirror/gcc/blob/master/COPYING.RUNTIME"),
    Komponenta("winpthreads (MinGW-w64, u av.libs)", "av", "MIT i BSD", ("winpthreads-COPYING.txt",),
               "https://github.com/mingw-w64/mingw-w64/blob/master/mingw-w64-libraries/winpthreads/COPYING"),
    Komponenta("CTranslate2", "ctranslate2", "MIT", ("CTranslate2-LICENSE.txt",),
               "https://github.com/OpenNMT/CTranslate2/blob/v4.9.1/LICENSE", covers=("ctranslate2",)),
    Komponenta("NVIDIA cuDNN 9.10 (cudnn64_9.dll, u ctranslate2)", "ctranslate2",
               "NVIDIA licenca za SDK (ponovna distribucija dozvoljena pod uslovima licence)",
               ("NVIDIA-cuDNN-License.txt",), "PyPI nvidia-cudnn-cu12 9.10.2.21 (dist-info/licenses/License.txt)"),
    Komponenta("Intel OpenMP (libiomp5md.dll, u ctranslate2)", "ctranslate2", "Intel EULA za razvojne alate",
               ("Intel-OpenMP-EULA.txt", "Intel-OpenMP-third-party-programs.txt"),
               "PyPI intel-openmp 2025.3.0 (dist-info/LICENSE.txt i third-party-programs.txt; prevedeno iz "
               "cp1252 u UTF-8)"),
    Komponenta("SQLCipher (u sqlcipher3-wheels)", "sqlcipher3-wheels", "BSD-3-Clause (Zetetic)",
               ("SQLCipher-LICENSE.md",), "https://github.com/sqlcipher/sqlcipher/blob/master/LICENSE.md"),
    Komponenta("SQLite (u sqlcipher3-wheels)", "sqlcipher3-wheels", "javno dobro (public domain)",
               ("SQLite-LICENSE.md",), "https://github.com/sqlite/sqlite/blob/master/LICENSE.md"),
    Komponenta("OpenSSL 3.6 (u sqlcipher3-wheels)", "sqlcipher3-wheels", "Apache-2.0", ("OpenSSL-LICENSE.txt",),
               "https://github.com/openssl/openssl/blob/openssl-3.6.0/LICENSE.txt"),
    Komponenta("tokenizers (Hugging Face)", "tokenizers", "Apache-2.0", ("tokenizers-LICENSE.txt",),
               "https://github.com/huggingface/tokenizers/blob/main/LICENSE", covers=("tokenizers",)),
    Komponenta("FlatBuffers", "flatbuffers", "Apache-2.0", ("flatbuffers-LICENSE.txt",),
               "https://github.com/google/flatbuffers/blob/master/LICENSE", covers=("flatbuffers",)),
    Komponenta("spylls 0.1.7 (čitač Hunspell rečnika; provera pravopisa)", None,
               "MPL-2.0 (LICENSE u paketu i u repozitorijumu; stara PyPI oznaka „MIT” ne odgovara tekstu licence). "
               "Fajlovi su neizmenjeni, sa svojim LICENSE", ("MPL-2.0.txt",),
               "https://github.com/zverok/spylls/blob/master/LICENSE (isto kao LICENSE u "
               "spylls-0.1.7-py2.py3-none-any.whl sa PyPI-ja)",
               where="sinoptik\\vendor\\spylls"),
    Komponenta("Rečnik srpskog jezika, latinica (sr-Latn.aff, sr-Latn.dic; provera pravopisa)", None,
               "MPL-2.0 (autor Milutin Smiljanić nudi izbor LGPL-3.0+ / MPL-2.0+ / GPL-3.0+; BRPIS ga koristi pod "
               "MPL-2.0). Fajlovi su neizmenjeni; autorov README je sinoptik\\data\\spell\\README_sr.txt",
               ("MPL-2.0.txt",), "https://github.com/LibreOffice/dictionaries/tree/master/sr (README.txt; tekst "
               "MPL-2.0 iz https://github.com/LibreOffice/core/blob/master/COPYING.MPL)",
               where="sinoptik\\data\\spell (iz LibreOffice dictionaries, sr)"),
    Komponenta("Rečnik engleskog jezika en_US (en_US.aff, en_US.dic; provera pravopisa)", None,
               "SCOWL licenca (dozvoljava upotrebu, kopiranje i distribuciju uz napomenu o autorskim pravima). "
               "Fajlovi su neizmenjeni", ("SCOWL-en_US-README.txt",),
               "https://github.com/LibreOffice/dictionaries/blob/master/en/README_en_US.txt",
               where="sinoptik\\data\\spell (iz LibreOffice dictionaries, en)"),
    Komponenta("Python (embeddable, folder python)", None, "PSF-2.0", ("Python-LICENSE.txt",),
               "https://github.com/python/cpython/blob/3.14/LICENSE"),
)

# licence koje paket nosi van *.dist-info (u samom paketu)
IN_PACKAGE = {"onnxruntime": ("onnxruntime/LICENSE", "onnxruntime/ThirdPartyNotices.txt"),
              "pylibdmtx": ("pylibdmtx/libdmtx-LICENSE.txt",)}
_LICENCE_NAME = re.compile(r"licen[cs]e|copying|notice|authors|attribution|patents", re.I)


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def text_files() -> list[str]:
    """Svi fajlovi koje unosi u KOMPONENTE koriste (bez ponavljanja), MODELI.txt i tekstovi koje on navodi."""
    seen = dict.fromkeys(f for k in KOMPONENTE for f in k.files)
    return [*seen, MODELS, *MODEL_TEXTS]


@dataclass
class Paket:
    name: str
    version: str
    licence: str
    files: list[str]                            # relativno prema licence/


def _licence_of(meta) -> str:
    expr = (meta.get("License-Expression") or "").strip()
    if expr:
        return expr
    lic = (meta.get("License") or "").strip().splitlines()
    if lic and len(lic[0]) <= 60:
        return lic[0].strip()
    classes = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return ", ".join(classes) or (lic[0][:60] + "…" if lic else "nije navedena u paketu")


def copy_packages(site: Path, dest: Path) -> list[Paket]:
    """Licence iz *.dist-info (i IN_PACKAGE) svakog instaliranog paketa -> dest/<paket>-<verzija>/."""
    out = []
    for info in sorted(site.glob("*.dist-info"), key=lambda p: p.name.lower()):
        meta_file = info / "METADATA"
        if not meta_file.is_file():
            continue
        meta = HeaderParser().parsestr(meta_file.read_text(encoding="utf-8", errors="replace"))
        name, version = meta["Name"], meta["Version"]
        target = dest / f"{name}-{version}"
        files = []
        for f in sorted(info.rglob("*")):
            rel = f.relative_to(info)
            if f.is_file() and _LICENCE_NAME.search(str(rel)) and f.suffix != ".py":
                files.append((f, Path(*rel.parts[1:]) if rel.parts[0] == "licenses" and len(rel.parts) > 1
                              else rel))
        for rel in IN_PACKAGE.get(norm(name), ()):
            if (site / rel).is_file():
                files.append((site / rel, Path(rel).name))
        copied = []
        for src, rel in files:
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target / rel)
            copied.append((target / rel).relative_to(dest.parent).as_posix())
        out.append(Paket(name, version, _licence_of(meta), copied))
    return out


def _versions(packages: list[Paket]) -> dict[str, str]:
    return {norm(p.name): p.version for p in packages}


def write(out: Path, site: Path, python_version: str, app_version: str) -> list[str]:
    """Pravi out/licence/. Vraća upozorenja (paket bez ijednog teksta licence)."""
    dest = out / "licence"
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    for name in text_files():
        shutil.copy2(TEXTS / name, dest / name)
    packages = copy_packages(site, dest / "paketi")
    versions = _versions(packages)
    covered = {c for k in KOMPONENTE for c in k.covers}
    warnings = [f"{p.name} {p.version}: u paketu nema teksta licence"
                for p in packages if not p.files and norm(p.name) not in covered]

    lines = [f"BRPIS {app_version} – LICENCE DELOVA PROGRAMA KOJE SU NAPISALI DRUGI",
             "=" * 72, "",
             "BRPIS koristi slobodne programe, biblioteke i modele drugih autora. U ovom folderu su tekstovi",
             "njihovih licenci, preuzeti od samih autora (iz paketa ili iz njihovih repozitorijuma) bez izmena.",
             "Tekstovi licenci su na engleskom. U programu se ovo ne prikazuje; folder je samo za evidenciju.",
             "", "",
             "1. DELOVI UGRAĐENI U PAKETE, ČIJI TEKST LICENCE PAKET NE NOSI", "-" * 72]
    for k in KOMPONENTE:
        where = k.where or (f"Python {python_version}" if k.package is None else f"paket {k.package} "
                            f"{versions.get(norm(k.package), '(nije instaliran)')}")
        lines += ["", k.name, f"    u: {where}", f"    licenca: {k.licence}",
                  f"    tekst: {', '.join(k.files)}", f"    izvor teksta: {k.source}"]
    lines += ["", "", "2. TESSERACT (drugo čitanje nalepnica preparata)", "-" * 72, ""]
    if (out / "tesseract" / "LICENCA.txt").is_file():
        lines.append("Apache-2.0; tekst i napomena o DLL-ovima: tesseract\\LICENCA.txt")
    else:
        lines.append("Tesseract nije u ovom paketu.")
    lines += ["", "", "3. PYTHON PAKETI (python\\Lib\\site-packages)", "-" * 72, "",
              "Licence koje paket nosi su i dalje u svom *.dist-info folderu; kopije su u paketi\\<paket>-<verzija>\\.",
              ""]
    for p in packages:
        lines.append(f"{p.name} {p.version} – {p.licence}")
        lines += [f"    {f.replace('/', chr(92))}" for f in p.files]
        if norm(p.name) in covered:
            lines.append("    licenca koju paket ne nosi: odeljak 1")
        elif not p.files:
            lines.append("    UPOZORENJE: paket ne nosi tekst licence")
    lines += ["", "", "4. MODELI KOJI SE PREUZIMAJU POSEBNO (nisu u zip-u)", "-" * 72, "",
              f"Vidi {MODELS}.", ""]
    (dest / INDEX).write_text(EOL.join(lines), encoding="utf-8-sig", newline="")
    return warnings
