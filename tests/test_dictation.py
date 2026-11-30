"""Diktiranje (v0.28): logika bez pravog modela i mikrofona – lažni model i lažni zvučni tok."""
import os
import threading
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sinoptik import dictation as d  # noqa: E402


def test_transliteration_and_commands():
    assert d.transliterate("Преглед ткива, љубичаста џепна ЊИВА") == "Pregled tkiva, ljubičasta džepna NJIVA"
    assert d.clean("Tumor sivobele boje. Novi red. Margine slobodne.") == "Tumor sivobele boje.\nMargine slobodne."
    assert d.clean("  туmor   2 cm ") == "tumor 2 cm"


def test_join_text():
    assert d.join_text("Preparat", "tumor") == " tumor"
    assert d.join_text("Preparat ", "tumor") == "tumor"
    assert d.join_text("Preparat", ", tumor") == ", tumor"
    assert d.join_text("", "Tumor") == "Tumor"
    assert d.join_text("x", "") == ""


def test_prompt_has_terms_user_words_and_fits(tmp_path):
    f = tmp_path / d.WORDLIST_FILE
    f.write_text("# reči ustanove\nKrukenbergov tumor, Paget\nmezorektum\n", encoding="utf-8")
    p = d.load_prompt(f)
    assert p.startswith(d.BASE_PROMPT) and "Krukenbergov tumor" in p and "Paget" in p
    assert p.lower().count("mezorektum") == 1
    assert len(p) <= d.PROMPT_MAX_CHARS
    assert not any("Ѐ" <= ch <= "ӿ" for ch in p), "prompt mora biti latinicom"
    many = tmp_path / "puno.txt"
    many.write_text("\n".join(f"rec{i}" for i in range(500)), encoding="utf-8")
    assert len(d.load_prompt(many)) <= d.PROMPT_MAX_CHARS


def _fake_model(root, name):
    p = root / name
    p.mkdir(parents=True)
    (p / "model.bin").write_bytes(b"x")
    (p / "config.json").write_text("{}")
    return p


def test_model_selection(tmp_path):
    assert d.models(tmp_path) == (None, None)
    final = _fake_model(tmp_path, d.FINAL_MODEL)
    assert d.models(tmp_path) == (final, final)              # jedan model za oba prolaza
    live = _fake_model(tmp_path, d.LIVE_MODEL)
    assert d.models(tmp_path) == (live, final)
    os.environ["SINOPTIK_MODELI"] = str(tmp_path)
    try:
        assert d.model_root() == tmp_path
    finally:
        del os.environ["SINOPTIK_MODELI"]


def test_status_without_models_is_explained(tmp_path):
    st = d.status(tmp_path)
    assert not st.ok and st.message


def test_resample_to_16k():
    x = np.ones(48000, dtype="float32")
    y = d.resample(x, 48000)
    assert len(y) == 16000 and y.dtype == np.float32


class FakeModels:
    """Kao dictation.Models, bez faster-whisper: vraća broj sekundi zvuka."""

    def __init__(self):
        self.ready = threading.Event()
        self.ready.set()
        self.error = None
        self.calls = []

    def start(self):
        pass

    def transcribe(self, audio, final, prompt):
        self.calls.append((len(audio), final))
        return ("konačno" if final else "uživo") + f" {len(audio) / d.SAMPLE_RATE:.0f} s"


class FakeStream:
    def __init__(self, callback, seconds=3):
        self.callback, self.seconds = callback, seconds

    def start(self):
        block = np.full((d.SAMPLE_RATE, 1), 0.1, dtype="float32")
        for _ in range(self.seconds):
            self.callback(block, len(block), None, None)

    def stop(self):
        pass

    def close(self):
        pass


def _wait(pred, timeout=10):
    t = time.monotonic()
    while not pred():
        if time.monotonic() - t > timeout:
            raise AssertionError("isteklo vreme")
        time.sleep(0.05)


def test_session_live_then_final(monkeypatch):
    monkeypatch.setattr(d, "LIVE_INTERVAL", 0.05)
    m, live, final = FakeModels(), [], []
    s = d.Session(m, live.append, final.append, pytest.fail, prompt="p", stream_factory=FakeStream)
    s.start()
    _wait(lambda: live)
    assert live[0] == "uživo 3 s"
    s.stop()
    _wait(lambda: final)
    assert final == ["konačno 3 s"]
    assert any(f for _, f in m.calls) and any(not f for _, f in m.calls)


def test_session_too_short_gives_empty(monkeypatch):
    m, final = FakeModels(), []
    s = d.Session(m, lambda t: None, final.append, pytest.fail, prompt="p",
                  stream_factory=lambda cb: FakeStream(cb, seconds=0))
    s.start()
    s.stop()
    _wait(lambda: final)
    assert final == [""] and not any(f for _, f in m.calls)


# ---------------------------------------------------------------- Qt
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class ManualSession:
    """Sesija kojom test upravlja ručno (rezultati se šalju kao iz pozadinske niti)."""
    last = None

    def __init__(self, models, on_live, on_final, on_error):
        self.on_live, self.on_final, self.on_error = on_live, on_final, on_error
        self.started = self.stopped = self.cancelled = False
        ManualSession.last = self

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def cancel(self):
        self.cancelled = True


def test_mic_bar_live_and_final_text(qapp):
    from PySide6.QtWidgets import QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar
    edit = QPlainTextEdit()
    edit.setPlainText("Preparat dužine 20 cm.")
    edit.moveCursor(edit.textCursor().MoveOperation.End)
    bar = DictationBar(edit, models=FakeModels(), session_factory=ManualSession, status=d.Status(True, "ok"))
    assert bar.button.isEnabled()
    bar.start()
    s = ManualSession.last
    assert s.started and edit.isReadOnly() and bar.state == "recording"
    s.on_live("Tumor sivo")
    qapp.processEvents()
    assert edit.toPlainText() == "Preparat dužine 20 cm. Tumor sivo"
    s.on_live("Tumor sivobele boje")
    qapp.processEvents()
    assert edit.toPlainText() == "Preparat dužine 20 cm. Tumor sivobele boje"
    bar.stop()
    assert s.stopped and bar.state == "finishing"
    s.on_final("Tumor sivobele boje, 3 cm.")
    qapp.processEvents()
    assert edit.toPlainText() == "Preparat dužine 20 cm. Tumor sivobele boje, 3 cm."
    assert not edit.isReadOnly() and bar.state == "idle" and bar.button.isEnabled()
    cur = edit.textCursor()
    cur.setPosition(len(edit.toPlainText()) - 2)
    assert not cur.charFormat().fontItalic(), "konačni tekst ne sme ostati u formatu teksta uživo"


def test_mic_bar_error_keeps_text_and_unlocks(qapp):
    from PySide6.QtWidgets import QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar
    edit = QPlainTextEdit()
    bar = DictationBar(edit, models=FakeModels(), session_factory=ManualSession, status=d.Status(True, "ok"))
    bar.start()
    s = ManualSession.last
    s.on_live("Delimično")
    s.on_error("Greška pri prepisu: x")
    qapp.processEvents()
    assert edit.toPlainText() == "Delimično" and not edit.isReadOnly() and bar.state == "idle"
    assert s.cancelled and "Greška" in bar.label.text()


def test_mic_bar_disabled_with_reason(qapp):
    from PySide6.QtWidgets import QPlainTextEdit
    from sinoptik.ui.dictation import DictationBar
    bar = DictationBar(QPlainTextEdit(), status=d.Status(False, "Nema Whisper modela."))
    assert not bar.button.isEnabled() and "Nema Whisper modela" in bar.button.toolTip()


def test_mic_above_gross_description_only(qapp):
    from sinoptik.engine import load_all
    from sinoptik.ui.form import ItemWidget
    from pathlib import Path
    protos = load_all(Path(__file__).resolve().parents[1] / "protocols")
    p = next(p for p in protos.values() if any(it.id == "gross_description" for it in p.items())) \
        if isinstance(protos, dict) else next(p for p in protos if any(it.id == "gross_description" for it in p.items()))
    items = {it.id: it for it in p.items()}
    w = ItemWidget(items["gross_description"], {})
    assert hasattr(w, "dictation")
    lay = w.dictation.parentWidget().layout()
    assert lay is not None
    w2 = ItemWidget(items["gross_cassettes"], {})
    assert not hasattr(w2, "dictation")


def test_download_proxy(monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "portable"))
    import preuzmi_model as pm
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("urllib.request.getproxies", lambda: {})
    assert pm.use_proxy() is None and "HTTPS_PROXY" not in os.environ
    assert pm.use_proxy("192.168.10.254:8080") == "http://192.168.10.254:8080"
    assert os.environ["HTTPS_PROXY"] == os.environ["http_proxy"] == "http://192.168.10.254:8080"
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):   # Windows: names ignore case, one variable
        monkeypatch.delenv(k, raising=False)
    assert "HTTPS_PROXY" not in os.environ and "http_proxy" not in os.environ
    monkeypatch.setattr("urllib.request.getproxies", lambda: {"https": "http://proxy.bolnica:3128"})
    assert pm.use_proxy() == "http://proxy.bolnica:3128"       # iz Windows podešavanja


def test_cuda_failure_falls_back_to_cpu(monkeypatch):
    """Slaba kartica (nema cuBLAS/cuDNN ili memorije): prepis se ponovi na procesoru, bez greške korisniku."""
    m = d.Models()
    m.device = "cuda"
    calls = []

    def fake_transcribe(audio, final, prompt):
        calls.append(m.device)
        if m.device == "cuda":
            raise RuntimeError("Library cublas64_12.dll is not found")
        return "tekst"

    def fake_cpu():
        m.device = "cpu"

    monkeypatch.setattr(m, "_transcribe", fake_transcribe)
    monkeypatch.setattr(m, "_load_cpu", fake_cpu)
    assert m.transcribe([], final=True, prompt="") == "tekst"
    assert calls == ["cuda", "cpu"] and m.device == "cpu"
    m.device = "cpu"                                         # na procesoru se greška ne skriva
    monkeypatch.setattr(m, "_transcribe", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    try:
        m.transcribe([], final=False, prompt="")
        raise AssertionError("greška je progutana")
    except RuntimeError:
        pass
