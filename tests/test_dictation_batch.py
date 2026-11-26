"""Paketni test diktiranja (v0.38.3): težine, kritične greške, folder Description/Audio/ReaderN, nastavak, Excel."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation as d  # noqa: E402
from sinoptik import dictation_batch as db  # noqa: E402
from sinoptik import dictation_compare as dc  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def ini_files(tmp_path, monkeypatch):
    from sinoptik import storage
    files = [tmp_path / "app" / storage.INI, tmp_path / "machine" / storage.INI]
    monkeypatch.setattr(storage, "_settings_files", lambda: files)
    return files


def test_weights_by_category():
    t = dc.important_words()
    assert [dc.category(w, t) for w in ["3,5", "cm", "a1", "nije", "bez", "levo", "proksimalnoj", "seroza",
                                        "intaktna", "na"]] == \
        ["broj", "broj", "broj", "negacija", "negacija", "strana", "strana", "stručna", "obična", "mala"]
    assert dc.weight("na", t) == dc.FUNCTION_WEIGHT and dc.weight("bez", t) == dc.CRITICAL_WEIGHT


def test_normalize_cassettes_cyrillic_and_ijekavica_counts():
    assert dc.normalize("Levo, mera 3,5 cm. Kasete A1 do A6, a jedan.") == \
        ["levo", "mera", "3,5", "cm", "kasete", "a1", "do", "a6", "a1"]
    assert dc.normalize("Лево, касета А1") == ["levo", "kaseta", "a1"]
    assert dc.normalize("lijevo") == ["lijevo"]                     # ijekavica je greška, ne menja se
    assert dc.normalize("u 3 kasete") == ["u", "3", "kasete"]       # predlog nije slovo kasete
    assert dc.normalize("nije") == ["nije"]


def test_critical_errors_and_cer():
    ops = dc.align(dc.normalize("Tumor nije zahvatio levu marginu, 3 cm."),
                   dc.normalize("tumor je zahvatio desnu marginu 5 cm"))
    assert dc.critical_errors(ops) == ["negacija: je umesto nije", "strana/položaj: desnu umesto levu",
                                       "broj/mera: 5 umesto 3"]
    assert dc.char_distance("kitten", "sitting") == 3 and dc.char_distance("", "ab") == 2


def _wav(path, seconds=1.0):
    dc.save_wav(path, np.zeros(int(d.SAMPLE_RATE * seconds), dtype="float32"))


def _folder(tmp_path):
    (tmp_path / "Description1.txt").write_text("Tumor veličine 3,5 cm.", encoding="utf-8")
    (tmp_path / "description2.TXT").write_text("Seroza nije zahvaćena.", encoding="utf-8")
    (tmp_path / "Description3.txt").write_text("Kasete A1 do A6.", encoding="utf-8")
    for r in ("Reader1", "Reader2"):
        (tmp_path / r).mkdir()
        _wav(tmp_path / r / "Audio1.wav")
        _wav(tmp_path / r / "audio2.wav", 2)
    _wav(tmp_path / "Reader2" / "Audio9.wav")                     # nema teksta
    (tmp_path / "Reader2" / "beleška.wav").write_bytes(b"")        # nije AudioN, ignoriše se
    return tmp_path


def test_scan_matches_by_number_and_warns(tmp_path):
    sc = db.scan(_folder(tmp_path))
    assert sc.readers == ["Reader1", "Reader2"]
    assert [(c.reader, c.number) for c in sc.clips] == [("Reader1", 1), ("Reader1", 2), ("Reader2", 1), ("Reader2", 2)]
    assert sc.clips[1].reference == "Seroza nije zahvaćena." and round(sc.clips[1].seconds) == 2
    assert any("Audio9" in w for w in sc.warnings) and any("opise 3" in w for w in sc.warnings)


def _loader(texts, loaded):
    def loader(name):
        loaded.append(name)
        return (lambda audio, prompt: texts[name].pop(0)), "cpu"
    return loader


def test_batch_run_resumes_and_writes_excel(tmp_path):
    from openpyxl import load_workbook
    folder = _folder(tmp_path)
    loaded = []
    good = ["Tumor veličine 3,5 cm.", "Seroza nije zahvaćena."] * 2
    bad = ["Tumor veličine 5,5 cm.", "Seroza je zahvaćena.", "Tumor veličine 3,5 cm.", "Seroza nije zahvaćena."]
    sc, res = db.run(folder, ["base", "sr"], loader=_loader({"base": list(bad), "sr": list(good)}, loaded),
                     prompt="Makroskopski opis.")
    assert loaded == ["base", "sr"]
    assert res[0].total.critical == 2 and res[1].total.critical == 0 and dc.best(res) is res[1]
    assert len((folder / db.CACHE_FILE).read_text(encoding="utf-8").splitlines()) == 8

    # drugo pokretanje: sve je već prepisano, modeli se ne učitavaju, rezultat isti
    loaded.clear()
    sc2, res2 = db.run(folder, ["base", "sr"], loader=_loader({"base": [], "sr": []}, loaded), prompt="Makroskopski opis.")
    assert loaded == [] and res2[0].total.critical == 2 and len(res2[1].samples) == 4

    out = db.save_excel(sc2, res2, tmp_path / "out.xlsx")
    wb = load_workbook(out)
    assert wb.sheetnames == ["Sažetak", "Po čitaču", "Po opisu", "Snimci", "Kritične greške", "Težine", "Upozorenja"]
    summ = [r for r in wb["Sažetak"].iter_rows(min_row=2, max_row=3, values_only=True)]
    assert summ[1][0] == "sr ★" and summ[1][5] == 0 and summ[0][5] == 2
    assert wb["Po čitaču"].max_row == 5                            # 2 modela × 2 čitača
    crit = [r[3] for r in wb["Kritične greške"].iter_rows(min_row=2, values_only=True)]
    assert crit == ["broj/mera: 5,5 umesto 3,5", "negacija: je umesto nije"]


def test_changed_audio_is_transcribed_again(tmp_path):
    folder = _folder(tmp_path)
    db.run(folder, ["m"], loader=_loader({"m": ["a"] * 4}, []), prompt="")
    _wav(folder / "Reader1" / "Audio1.wav", 3)                    # novi snimak
    loaded = []
    _sc, res = db.run(folder, ["m"], loader=_loader({"m": ["novo"]}, loaded), prompt="")
    assert loaded == ["m"] and [s.text for s in res[0].samples] == ["novo", "a", "a", "a"]


def test_cli_check_only(tmp_path, capsys):
    assert db.main([str(_folder(tmp_path)), "--samo-provera"]) == 0
    assert "čitača: 2" in capsys.readouterr().out
    assert db.main([str(tmp_path / "nema")]) == 2


def test_dialog_batch_button(qapp, tmp_path, monkeypatch):
    from sinoptik.ui import dictation_compare as ui
    (tmp_path / "test").mkdir()
    folder = _folder(tmp_path / "test")
    monkeypatch.setattr(d, "installed", lambda root=None: ["m"])
    dlg = ui.CompareDialog(folder=tmp_path / "uzorci", loader=_loader({"m": ["Tumor veličine 3,5 cm."] * 4}, []))
    assert dlg.b_batch.isEnabled()
    dlg.run_batch(folder, wait=True)
    qapp.processEvents()
    assert "rezultati_diktiranja_" in dlg.status.text() and dlg.table.rowCount() == 1
    assert list(folder.glob("rezultati_diktiranja_*.xlsx"))


def test_new_candidates_need_conversion_and_explain_packages(tmp_path, monkeypatch):
    import builtins
    import importlib.util
    from pathlib import Path
    assert {"whisper-large-v3-sr-cmb", "whisper-large-v3-turbo-hr"} <= set(d.CANDIDATES) and d.CONVERT <= set(d.CANDIDATES)
    spec = importlib.util.spec_from_file_location(
        "preuzmi_model", Path(__file__).resolve().parents[1] / "tools" / "portable" / "preuzmi_model.py")
    pm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pm)
    real = builtins.__import__

    def no_torch(name, *a, **k):
        if name in ("torch", "transformers"):
            raise ImportError(f"No module named '{name}'")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_torch)
    with pytest.raises(SystemExit) as e:
        pm.download("whisper-large-v3-sr-cmb", tmp_path)
    assert "pip install transformers" in str(e.value)
