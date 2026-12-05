"""Licence texts in the portable zip (folder licence\\, tools/portable/licence_paketa.py): every text the index
names is in the repository, real (not a stub), copied into the bundle; package licences are copied from
*.dist-info; nothing is shown in the program (Bojan dropped the "Izvori i licence" screen, 3 Dec 2026)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "portable"))
import licence_paketa as L  # noqa: E402


def _dist(site: Path, name: str, version: str, files: dict[str, str], meta: str = "License-Expression: MIT"):
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n{meta}\n\nopis\n",
                                   encoding="utf-8")
    (info / "RECORD").write_text("", encoding="utf-8")
    for rel, text in files.items():
        (info / rel).parent.mkdir(parents=True, exist_ok=True)
        (info / rel).write_text(text, encoding="utf-8")
    return info


def _site(tmp_path: Path) -> Path:
    site = tmp_path / "site-packages"
    _dist(site, "PySide6-Essentials", "6.12.0", {"licenses/LicenseRef-Qt-Commercial.txt": "commercial"},
          "License: LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only")
    _dist(site, "shiboken6", "6.12.0", {"licenses/LicenseRef-Qt-Commercial.txt": "commercial"})
    _dist(site, "av", "19.0.2", {"licenses/LICENSE.txt": "BSD", "licenses/AUTHORS.py": "code, not a licence"},
          "License-Expression: BSD-3-Clause")
    _dist(site, "ctranslate2", "4.9.1", {}, "License: MIT")
    _dist(site, "sqlcipher3-wheels", "0.5.7", {"licenses/LICENSE": "zlib"}, "License: zlib/libpng")
    _dist(site, "numpy", "2.5.5", {"licenses/LICENSE.txt": "BSD", "licenses/numpy/ma/LICENSE": "ma"})
    _dist(site, "onnxruntime", "1.32.0", {}, "Classifier: License :: OSI Approved :: MIT License")
    (site / "onnxruntime").mkdir()
    (site / "onnxruntime" / "ThirdPartyNotices.txt").write_text("notices", encoding="utf-8")
    (site / "onnxruntime" / "LICENSE").write_text("MIT", encoding="utf-8")
    return site


def test_every_named_text_is_real_and_none_is_orphaned():
    named = L.text_files()
    on_disk = {p.name for p in L.TEXTS.iterdir() if p.is_file()}
    assert set(named) == on_disk, f"orphans: {on_disk - set(named)}, missing: {set(named) - on_disk}"
    for name in named:
        text = (L.TEXTS / name).read_text(encoding="utf-8")
        assert len(text) > 900, f"{name} looks like a stub ({len(text)} chars)"
        assert "�" not in text, f"{name} has broken characters"
    for k in L.KOMPONENTE:
        assert k.source.startswith(("https://", "PyPI ")), k.name
    models = (L.TEXTS / L.MODELS).read_text(encoding="utf-8")
    assert all(name in models for name in L.MODEL_TEXTS)


def test_upstream_texts_are_the_real_ones():
    """Spot checks of wording that only the real upstream texts have (never written from memory)."""
    def t(name):
        return (L.TEXTS / name).read_text(encoding="utf-8")
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in t("LGPL-3.0.txt") and "Version 3, 29 June 2007" in t("LGPL-3.0.txt")
    assert "Version 3, 29 June 2007" in t("GPL-3.0.txt") and "Version 2, June 1991" in t("GPL-2.0.txt")
    assert "Version 2.1, February 1999" in t("LGPL-2.1.txt")
    assert "--enable-version3" in t("FFmpeg-LICENSE.md") and "libx264" in t("FFmpeg-LICENSE.md")
    assert "x265" in t("x265-COPYING.txt") and "GENERAL PUBLIC LICENSE" in t("x264-COPYING.txt")
    assert "NVIDIA" in t("NVIDIA-cuDNN-License.txt") and "Intel" in t("Intel-OpenMP-EULA.txt")
    assert "ZETETIC LLC" in t("SQLCipher-LICENSE.md") and "Apache License" in t("OpenSSL-LICENSE.txt")
    assert "PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2" in t("Python-LICENSE.txt")
    assert "Brian Paul" in t("Mesa-llvmpipe.txt") and "OpenNMT" in t("CTranslate2-LICENSE.txt")
    assert "GCC RUNTIME LIBRARY EXCEPTION" in t("GCC-RUNTIME-EXCEPTION.txt")


def test_write_builds_the_folder_and_index(tmp_path):
    out = tmp_path / "Sinoptik"
    (out / "tesseract").mkdir(parents=True)
    (out / "tesseract" / "LICENCA.txt").write_text("Apache", encoding="utf-8")
    warnings = L.write(out, _site(tmp_path), "3.14.2", "0.80.0")
    assert warnings == []
    lic = out / "licence"
    for name in L.text_files():
        assert (lic / name).read_bytes() == (L.TEXTS / name).read_bytes(), f"{name} changed on copy"
    assert (lic / "paketi" / "av-19.0.2" / "LICENSE.txt").is_file()
    assert not (lic / "paketi" / "av-19.0.2" / "AUTHORS.py").exists()          # code, not a licence
    assert (lic / "paketi" / "numpy-2.5.5" / "numpy" / "ma" / "LICENSE").is_file()
    assert (lic / "paketi" / "onnxruntime-1.32.0" / "ThirdPartyNotices.txt").is_file()
    raw = (lic / L.INDEX).read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw                    # Notepad, like PROCITAJ.txt
    index = raw.decode("utf-8-sig")
    assert "BRPIS 0.80.0" in index and "Python 3.14.2" in index
    for k in L.KOMPONENTE:
        assert k.name in index and all(f in index for f in k.files)
    assert "paket PySide6-Essentials 6.12.0" in index and "paket av 19.0.2" in index
    assert "ctranslate2 4.9.1 – MIT" in index and "onnxruntime 1.32.0 – MIT License" in index
    assert "tesseract\\LICENCA.txt" in index and "UPOZORENJE" not in index
    assert "Tesseract nije" not in index


def test_package_without_any_licence_is_reported(tmp_path):
    site = _site(tmp_path)
    _dist(site, "nepoznat-paket", "1.0", {}, "License: nešto")
    warnings = L.write(tmp_path / "Sinoptik", site, "3.14.2", "0.80.0")
    assert warnings == ["nepoznat-paket 1.0: u paketu nema teksta licence"]
    index = (tmp_path / "Sinoptik" / "licence" / L.INDEX).read_text(encoding="utf-8-sig")
    assert "UPOZORENJE: paket ne nosi tekst licence" in index and "Tesseract nije u ovom paketu." in index


def test_build_and_smoke_test_use_it_and_the_program_shows_nothing():
    build = (ROOT / "tools" / "portable" / "build_portable.py").read_text(encoding="utf-8")
    assert "licence_paketa.write(out, site, full, version)" in build
    smoke = (ROOT / "tools" / "portable" / "smoke_test.py").read_text(encoding="utf-8")
    assert '"licence"' in smoke and "SADRZAJ.txt" in smoke
    assert "licence\\SADRZAJ.txt" in (ROOT / "tools" / "portable" / "PROCITAJ.txt").read_text(encoding="utf-8-sig")
    for f in (ROOT / "sinoptik").rglob("*.py"):                     # no screen, menu item or dialog
        text = f.read_text(encoding="utf-8")
        assert "SADRZAJ.txt" not in text and "Izvori i licence" not in text, f
