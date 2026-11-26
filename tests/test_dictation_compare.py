"""Poređenje modela za diktiranje (v0.29): poravnanje reči, ocene, uzorci, izbor modela u sinoptik.ini, prozor."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation as d  # noqa: E402
from sinoptik import dictation_compare as dc  # noqa: E402
from sinoptik import storage  # noqa: E402


@pytest.fixture(autouse=True)
def ini_files(tmp_path, monkeypatch):
    """sinoptik.ini pored programa i u %PROGRAMDATA% – u privremenom folderu."""
    files = [tmp_path / "app" / storage.INI, tmp_path / "machine" / storage.INI]
    monkeypatch.setattr(storage, "_settings_files", lambda: files)
    return files


def _fake_model(root, name):
    p = root / name
    p.mkdir(parents=True)
    (p / "model.bin").write_bytes(b"x")
    (p / "config.json").write_text("{}")
    return p


def test_normalize_units_numbers_and_cyrillic():
    assert dc.normalize("Tumor veličine 3,5 × 2 × 1,8 cm, mase 320 g.") == \
        ["tumor", "veličine", "3,5", "x", "2", "x", "1,8", "cm", "mase", "320", "g"]
    assert dc.normalize("тумор величине три кома пет пута два центиметара, масе триста двадесет грама") == \
        ["tumor", "veličine", "3,5", "x", "2", "cm", "mase", "320", "g"]
    assert dc.normalize("3x2cm, 10%") == ["3", "x", "2", "cm", "10", "%"]
    assert dc.normalize("dvadeset tri koma pet posto") == ["23,5", "%"]
    assert dc.normalize("pet šest") == ["5", "6"]


def test_align_and_weighted_score():
    ref = dc.normalize("Tumor veličine 3,5 cm, seroza intaktna.")
    hyp = dc.normalize("tumor veličina 3,2 cm seroza intaktna mase")
    ops = dc.align(ref, hyp)
    kinds = [(o.kind, o.ref, o.hyp) for o in ops]
    assert ("sub", "veličine", "veličina") in kinds and ("sub", "3,5", "3,2") in kinds and ("ins", "", "mase") in kinds
    s = dc.score(ops, dc.important_words())
    assert (s.words, s.errors, s.numbers, s.number_errors) == (6, 3, 2, 1)
    assert s.wer == pytest.approx(0.5)
    # brojevi/mere 5, stručne reči (tumor, seroza) 3, ostalo 1: greške veličine 1 + 3,5 5 + višak „mase” 1 = 7
    # od tumor 3 + veličine 1 + 3,5 5 + cm 5 + seroza 3 + intaktna 1 = 18
    assert s.weighted == pytest.approx(7 / 18)
    assert s.critical == 1 and 0 < s.cer < s.wer
    assert dc.score(dc.align(ref, ref), set()).errors == 0
    html = dc.diff_html(ops)
    assert "<b>3,2</b>" in html and "(3,5)" in html and "mase" in html


def test_deleted_words_are_struck_through():
    ops = dc.align(["tumor", "2", "cm"], ["tumor", "cm"])
    assert [o.kind for o in ops] == ["ok", "del", "ok"]
    assert "line-through\">2<" in dc.diff_html(ops)


def test_samples_roundtrip(tmp_path):
    sr = d.SAMPLE_RATE
    audio = (0.1 * np.sin(2 * np.pi * 300 * np.arange(sr * 2) / sr)).astype("float32")
    s1 = dc.add_sample(audio, "Prvi opis.", tmp_path)
    s2 = dc.add_sample(audio[: sr], "Drugi opis.\n", tmp_path)
    assert (s1.name, s2.name) == ("01", "02")
    got = dc.list_samples(tmp_path)
    assert [(s.name, s.reference, round(s.seconds)) for s in got] == [("01", "Prvi opis.", 2), ("02", "Drugi opis.", 1)]
    back = dc.load_wav(s1.wav)
    assert len(back) == len(audio) and np.abs(back - audio).max() < 1e-3
    assert dc.next_name(tmp_path) == "03"


def _fake_loader(outputs, loaded):
    def loader(name):
        loaded.append(name)
        if name == "pokvaren":
            raise RuntimeError("nema memorije")
        texts = iter(outputs[name])
        return (lambda audio, prompt: next(texts)), "cpu"
    return loader


def test_compare_one_model_at_a_time_and_best(tmp_path):
    a = np.zeros(d.SAMPLE_RATE, dtype="float32")
    dc.add_sample(a, "Tumor veličine 3,5 cm.", tmp_path)
    dc.add_sample(a, "Seroza intaktna.", tmp_path)
    loaded = []
    outputs = {"dobar": ["Tumor veličine 3,5 cm.", "Seroza intaktna."],
               "los": ["Tumor veličine 3,2 cm.", "Seroza intaktna."]}
    msgs = []
    res = dc.compare(["los", "pokvaren", "dobar"], dc.list_samples(tmp_path), loader=_fake_loader(outputs, loaded),
                     progress=msgs.append, prompt="Makroskopski opis.")
    assert loaded == ["los", "pokvaren", "dobar"]                  # redom, jedan po jedan
    assert [r.name for r in res] == ["los", "pokvaren", "dobar"]
    assert res[1].error.startswith("nije učitan") and not res[1].samples
    assert res[2].total.errors == 0 and res[0].total.number_errors == 1
    assert dc.best(res) is res[2]
    rep = dc.report(res)
    assert "dobar" in rep and "<- najbolji" in rep and "3,2 (tačno: 3,5)" in rep and "nije učitan" in rep
    p = dc.save_report(res, tmp_path)
    assert p.read_text(encoding="utf-8") == rep
    assert any("uzorak 2/2" in m for m in msgs)


def test_compare_can_be_cancelled(tmp_path):
    dc.add_sample(np.zeros(d.SAMPLE_RATE, dtype="float32"), "Tekst.", tmp_path)
    res = dc.compare(["a", "b"], dc.list_samples(tmp_path), loader=_fake_loader({}, []), prompt="",
                     cancelled=lambda: True)
    assert res == []


def test_selected_model_in_ini_and_fallback(tmp_path, ini_files):
    root = tmp_path / "modeli"
    base = _fake_model(root, d.FINAL_MODEL)
    sr = _fake_model(root, "whisper-large-v3-sr")
    _fake_model(root, d.LIVE_MODEL)
    other = _fake_model(root, "moj-whisper")
    assert d.selected_model() == d.FINAL_MODEL
    assert d.installed(root) == [d.FINAL_MODEL, "whisper-large-v3-sr", d.LIVE_MODEL, "moj-whisper"]
    assert d.models(root)[1] == base
    written = d.select_model("whisper-large-v3-sr")
    assert written == ini_files[0] and "[diktiranje]" in written.read_text(encoding="utf-8")
    assert d.selected_model() == "whisper-large-v3-sr" and d.models(root)[1] == sr
    assert d.models(root, "moj-whisper")[1] == other
    d.select_model("whisper-large-v3-sr-v2")                       # izabran, ali nije preuzet: large-v3
    assert d.models(root)[1] == base


def test_ini_value_keeps_other_sections_and_comments(ini_files):
    machine = ini_files[1]
    machine.parent.mkdir(parents=True)
    machine.write_text("; Sinoptik – podešavanje baze\n[baza]\nputanja = \\\\SERVER\\s.db\n; ključ\nkljuc =\n",
                       encoding="utf-8")
    assert storage.set_ini_value("diktiranje", "model", "a") == machine      # postojeći fajl, ne novi
    storage.set_ini_value("diktiranje", "model", "b")
    text = machine.read_text(encoding="utf-8")
    assert text.count("[diktiranje]") == 1 and "model = b" in text and "model = a" not in text
    assert "; ključ" in text and "putanja = \\\\SERVER\\s.db" in text
    assert storage.ini_value("diktiranje", "model") == "b"
    assert not ini_files[0].exists()


def test_config_ignores_ini_without_database_and_save_keeps_dictation(tmp_path, monkeypatch):
    app, data = tmp_path / "app", tmp_path / "data"
    app.mkdir()
    data.mkdir()
    monkeypatch.setattr(storage, "app_dir", lambda: app)
    monkeypatch.setattr(storage, "machine_dir", lambda: tmp_path / "machine")
    (app / storage.INI).write_text("[diktiranje]\nmodel = whisper-large-v3-sr\n", encoding="utf-8")
    (data / storage.INI).write_text("[baza]\nputanja = D:\\baza\\s.db\nsifrovana = da\n", encoding="utf-8")
    cfg = storage.load_config(data, argv=[])
    assert cfg.source == data / storage.INI and cfg.encrypted                # ini samo sa [diktiranje] ne smeta
    (app / storage.INI).write_text("[baza]\nputanja = X\n\n[diktiranje]\nmodel = m\n", encoding="utf-8")
    cfg = storage.load_config(data, argv=[])
    assert cfg.source == app / storage.INI
    storage.save_config(cfg)
    text = (app / storage.INI).read_text(encoding="utf-8")
    assert "[baza]" in text and "model = m" in text


# ---------------------------------------------------------------- prozor
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class FakeRecorder:
    def start(self):
        pass

    def stop(self):
        return np.zeros(2 * d.SAMPLE_RATE, dtype="float32")


def test_sample_dialog_records_and_saves(qapp):
    from sinoptik.ui.dictation_compare import SampleDialog
    dlg = SampleDialog(recorder_factory=FakeRecorder)
    dlg.text.setPlainText("Tačan tekst.")
    dlg.toggle()
    assert dlg.rec.text().startswith("■")
    dlg.toggle()
    assert dlg.audio is not None and "2 s" in dlg.info.text()
    dlg.save()
    from PySide6.QtWidgets import QDialog
    assert dlg.result() == QDialog.Accepted


def test_compare_dialog_runs_and_selects_winner(qapp, tmp_path, monkeypatch):
    from sinoptik.ui.dictation_compare import CompareDialog
    root, folder = tmp_path / "modeli", tmp_path / "uzorci"
    _fake_model(root, d.FINAL_MODEL)
    _fake_model(root, "whisper-large-v3-sr")
    dc.add_sample(np.zeros(d.SAMPLE_RATE, dtype="float32"), "Tumor 3,5 cm.", folder)
    outputs = {d.FINAL_MODEL: ["Tumor 3,2 cm."], "whisper-large-v3-sr": ["Tumor 3,5 cm."]}
    dlg = CompareDialog(folder=folder, root=root, loader=_fake_loader(outputs, []))
    assert dlg.samples.count() == 1 and dlg.engines.count() == 2 and dlg.b_run.isEnabled()
    assert "whisper-large-v3-sr-v2" in dlg.missing.text()
    dlg.run(wait=True)
    qapp.processEvents()
    assert dlg.table.rowCount() == 2
    assert "najbolji" in dlg.table.item(1, 0).text() and dlg.table.item(0, 5).text() == "1 / 2"
    assert dlg.selected_result().name == "whisper-large-v3-sr"
    assert "Tumor" in dlg.detail.toPlainText()
    assert list(folder.glob("rezultati_*.txt"))
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    dlg.use_selected()
    assert d.selected_model() == "whisper-large-v3-sr"
    assert "whisper-large-v3-sr" in dlg.chosen.text()
