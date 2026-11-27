"""v0.50 part B: „Prepiši mojim stilom” – the optional offline model (sinoptik/wording_model.py).

The model only ever sees masked text with {A}, {B} … for the data; it may not write a digit or Cyrillic, must keep
every slot once, and the program fills the slots from the case. Only an address on the hospital's own network is
accepted, and the system proxy is never used."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sinoptik import wording
from sinoptik import wording_model as wm


def test_only_local_network_addresses():
    for ok in ("http://192.168.1.50:8080", "http://10.0.0.7:8080", "http://172.20.1.1", "http://127.0.0.1:9000",
               "http://SERVER-AI:8080", "http://lab-pc.local:8080", "https://[::1]:8080"):
        assert wm.url_problem(ok) is None, ok
    for bad in ("http://8.8.8.8:8080", "http://example.com", "https://api.openai.com", "ftp://192.168.1.5",
                "192.168.1.5:8080", ""):
        assert wm.url_problem(bad), bad


def test_slots_become_letters_and_answers_are_checked():
    masked = "Isečak dužine ⟦DUZ:cm⟧, dimenzija ⟦DIM:cm⟧, u ⟦CNT:kaseta⟧."
    draft, letters = wm.to_letters(masked)
    assert draft == "Isečak dužine {A}, dimenzija {B}, u {C}." and letters["C"] == "⟦CNT:kaseta⟧"
    assert wm.check_answer("Isečak creva {A}, {B}, kalupisan u {C}.", letters) is None
    assert "brojku" in wm.check_answer("Isečak 3 cm {A} {B} {C}", letters)
    assert "ćirilicom" in wm.check_answer("Исечак {A} {B} {C}", letters)
    assert wm.check_answer("Isečak {A} {B}.", letters)                 # a slot lost
    assert wm.check_answer("Isečak {A} {B} {C} {C}.", letters)         # repeated
    assert wm.check_answer("Isečak {A} {B} {C} {D}.", letters)         # made up
    assert wm.ijekavian_words("Bijele boje, promjer i mjesto presjeka; bela boja.") == \
        ["bijele", "mjesto", "presjeka", "promjer"]


def test_available_only_with_files_or_a_server(tmp_path):
    assert wm.available({"mode": "off"})[0] is False
    assert wm.available({"mode": "local"}, tmp_path)[0] is False
    (tmp_path / wm.SERVER_EXE).write_bytes(b"x")
    (tmp_path / "mmproj-x.gguf").write_bytes(b"x" * 10)
    assert wm.available({"mode": "local"}, tmp_path)[0] is False
    (tmp_path / "gemma-4-E4B-it-Q4_0.gguf").write_bytes(b"x")
    assert wm.available({"mode": "local"}, tmp_path) == (True, "Model gemma-4-E4B-it-Q4_0.gguf na ovom računaru")
    assert wm.available({"mode": "server", "url": "http://192.168.0.9:8080"})[0] is True
    assert wm.available({"mode": "server", "url": "http://1.2.3.4:8080"})[0] is False


class _Fake(BaseHTTPRequestHandler):
    answer = ""
    seen: list = []

    def do_GET(self):
        self._send({"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Fake.seen.append(body)
        self._send({"choices": [{"message": {"content": _Fake.answer}}]})

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _Fake.seen = []
    yield {"mode": "server", "url": f"http://127.0.0.1:{srv.server_port}"}
    srv.shutdown()


def test_rewrite_sees_no_patient_data_and_slots_are_filled_by_the_program(server):
    source = "Primljena 3 fragmenta sluznice, najveći 0,4 cm, broj 812/26."
    masked = wording.mask(source)
    _Fake.answer = "Prepisan tekst: {A} sluzokože, najveći dijametar {B}; slučaj {C}."
    out = wm.rewrite(server, "gross", masked, [wording.mask("Dva fragmenta, 0,2 cm.")], ["Hronični kolitis"])
    sent = json.dumps(_Fake.seen[0], ensure_ascii=False)
    for secret in ("3 fragmenta", "0,4", "812", "26", "0,2"):
        assert secret not in sent, secret
    assert _Fake.seen[0]["grammar"] == wm.GRAMMAR and _Fake.seen[0]["temperature"] <= 0.3
    assert "Hronični kolitis" in sent and "{…}" in sent
    assert out == "⟦CNT:fragment⟧ sluzokože, najveći dijametar ⟦MERA:cm⟧; slučaj ⟦BROJ_SLUCAJA⟧."
    text, missing = wording.fill(out, None, {"fragments": 2})
    assert text == "2 fragmenta sluzokože, najveći dijametar [___ cm]; slučaj [___]." and missing == 2


def test_rewrite_refused_when_the_model_breaks_a_rule(server):
    masked = wording.mask("Primljena 3 fragmenta.")
    _Fake.answer = "Primljena tri fragmenta od 4 mm."
    with pytest.raises(wm.ModelError, match="brojku"):
        wm.rewrite(server, "gross", masked, [], [])
    _Fake.answer = "Primljeni fragmenti."
    with pytest.raises(wm.ModelError, match="izostavio"):
        wm.rewrite(server, "gross", masked, [], [])


def test_no_model_no_request():
    with pytest.raises(wm.ModelError):
        wm.rewrite({"mode": "off"}, "gross", "Tekst.", [], [])
    with pytest.raises(wm.ModelError):
        wm.rewrite({"mode": "server", "url": "http://8.8.8.8:80"}, "gross", "Tekst.", [], [])


def test_download_script_picks_the_right_files(monkeypatch):
    import sys
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools" / "portable"))
    sys.modules.pop("preuzmi_model_predloga", None)
    import preuzmi_model_predloga as pp
    files = ["README.md", "mmproj-F16.gguf", "gemma-4-E4B-it-Q8_0.gguf", "gemma-4-E4B-it-Q4_K_M.gguf",
             "gemma-4-E4B-it-Q4_0.gguf", "gemma-4-E4B-it-UD-Q4_K_M.gguf"]
    assert pp.pick_gguf(files) == "gemma-4-E4B-it-Q4_K_M.gguf"
    assert pp.pick_gguf(files, "Q8_0") == "gemma-4-E4B-it-Q8_0.gguf"
    assert pp.pick_gguf(["a-00002-of-00002-Q4_K_M.gguf", "a-00001-of-00002-Q4_K_M.gguf"]) == \
        "a-00001-of-00002-Q4_K_M.gguf"
    assert pp.pick_gguf(["mmproj-Q4_K_M.gguf"]) is None
    assets = [{"name": "llama-b9000-bin-win-cuda-12.4-x64.zip"}, {"name": "llama-b9000-bin-win-cpu-x64.zip"},
              {"name": "llama-b9000-bin-win-cpu-arm64.zip"}]
    assert pp.pick_asset(assets)["name"] == "llama-b9000-bin-win-cpu-x64.zip"
