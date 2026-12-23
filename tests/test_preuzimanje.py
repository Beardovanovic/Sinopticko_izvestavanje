"""v0.155 (code review DL1, DL2, PT1): every program and model the download scripts fetch is pinned to an exact
version or revision with its SHA-256 and checked after the download; a mismatch deletes the file and stops with a
message. No network here: a fake opener serves the bytes."""
import hashlib
import io
import re
import sys
import zipfile
from pathlib import Path

import pytest

PORTABLE = Path(__file__).resolve().parents[1] / "tools" / "portable"


@pytest.fixture
def pz(monkeypatch):
    monkeypatch.syspath_prepend(str(PORTABLE))
    for m in ("preuzimanje", "preuzmi_model", "preuzmi_model_predloga", "preuzmi_model_nalepnica",
              "pripremi_obuku"):
        sys.modules.pop(m, None)
    import preuzimanje
    return preuzimanje


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Opener:
    """Serves bytes by URL and remembers what was asked for."""

    def __init__(self, files: dict[str, bytes]):
        self.files, self.asked = files, []

    def __call__(self, url, timeout=None):
        self.asked.append(url)
        for key, data in self.files.items():
            if url.endswith(key):
                return io.BytesIO(data)
        raise OSError(f"404 {url}")


def test_a_checked_download_gets_its_name_only_when_it_matches(pz, tmp_path):
    data = b"model" * 100
    dest = tmp_path / "m" / "model.bin"
    pz.download_checked("https://x/model.bin", dest, sha(data), len(data), Opener({"model.bin": data}))
    assert dest.read_bytes() == data and not list(dest.parent.glob("*.preuzimanje"))


@pytest.mark.parametrize("served, size, why", [
    (b"changed", None, "kontrolni zbir se ne slaže"),
    (b"model" * 99, 500, "nije celo"),
])
def test_a_wrong_download_is_deleted_and_stops(pz, tmp_path, served, size, why):
    dest = tmp_path / "model.bin"
    with pytest.raises(SystemExit, match=why):
        pz.download_checked("https://x/model.bin", dest, sha(b"model" * 100), size, Opener({"model.bin": served}))
    assert list(tmp_path.iterdir()) == []


def test_a_failed_connection_leaves_nothing(pz, tmp_path):
    with pytest.raises(SystemExit, match="nije uspelo"):
        pz.download_checked("https://x/nema.bin", tmp_path / "nema.bin", "0" * 64, None, Opener({}))
    assert list(tmp_path.iterdir()) == []


def test_hugging_face_files_come_from_the_pinned_revision(pz, tmp_path, monkeypatch):
    a, b = b"config", b"weights" * 50
    rev = "1" * 40
    monkeypatch.setitem(pz.HF_PINS, "org/model", {"revision": rev, "files": {
        "config.json": (sha(a), len(a)), "model.bin": (sha(b), len(b))}})
    (tmp_path / "config.json").write_bytes(a)                          # already there and right: not again
    op = Opener({"model.bin": b})
    pz.hf_download("org/model", tmp_path, opener=op, log=lambda s: None)
    assert op.asked == [f"https://huggingface.co/org/model/resolve/{rev}/model.bin"]
    assert pz.source_matches(tmp_path, "org/model", rev) and pz.check_folder("org/model", tmp_path) == []
    (tmp_path / "model.bin").write_bytes(b"other")
    assert pz.check_folder("org/model", tmp_path) == ["model.bin"]
    with pytest.raises(SystemExit, match="nije na spisku proverenih datoteka"):
        pz.hf_download("org/model", tmp_path, ["tokenizer.json"], opener=op)
    with pytest.raises(SystemExit, match="nije na spisku proverenih modela"):
        pz.hf_download("org/drugi", tmp_path, opener=op)


def test_llama_cpp_build_is_pinned_and_only_the_server_and_its_libraries_are_taken(pz, tmp_path, monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in ("llama-server.exe", "ggml-cpu.dll", "bin/llama.dll", "llama-cli.exe", "README.md"):
            z.writestr(name, name)
    data = buf.getvalue()
    monkeypatch.setattr(pz, "LLAMA_ASSETS", {"llama-b1-bin-win-cpu-x64.zip": (sha(data), len(data))})
    op = Opener({"llama-b1-bin-win-cpu-x64.zip": data})
    taken = pz.llama_download(tmp_path, ["llama-b1-bin-win-cpu-x64.zip"], opener=op, log=lambda s: None)
    assert sorted(taken) == ["ggml-cpu.dll", "llama-server.exe", "llama.dll"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["IZVOR.txt", "ggml-cpu.dll", "llama-server.exe",
                                                          "llama.dll"]
    assert f"/download/{pz.LLAMA_TAG}/" in op.asked[0]
    with pytest.raises(SystemExit, match="nije na spisku"):
        pz.llama_download(tmp_path, ["llama-b2-bin-win-cpu-x64.zip"], opener=op)


def test_every_pin_is_complete(pz):
    hexa = re.compile(r"[0-9a-f]{64}")
    for repo, pin in pz.HF_PINS.items():
        assert re.fullmatch(r"[0-9a-f]{40}", pin["revision"]), repo
        assert pin["files"], repo
        for name, (s, size) in pin["files"].items():
            assert hexa.fullmatch(s) and size > 0, (repo, name)
    assert pz.LLAMA_ASSETS and all(hexa.fullmatch(s) and n > 0 for s, n in pz.LLAMA_ASSETS.values())
    assert all(LLAMA_NAME.fullmatch(n) for n in pz.LLAMA_ASSETS if n.startswith("llama-"))


LLAMA_NAME = re.compile(r"llama-b\d+-bin-win-[a-z0-9.-]+-x64\.zip")


def test_the_models_the_program_offers_are_all_pinned(pz):
    from sinoptik import dictation, organ_check
    for name, repo in dictation.MODEL_REPOS.items():
        assert repo in pz.HF_PINS, name
    import preuzmi_model_nalepnica as nal
    import preuzmi_model_predloga as pred
    assert nal.REPO in pz.HF_PINS and pred.DEFAULT_REPO in pz.HF_PINS
    assert re.fullmatch(r"[0-9a-f]{64}", organ_check.MODEL_SHA256)        # the organ model was pinned already


def test_scripts_never_ask_for_the_latest_release_or_a_moving_branch():
    for f in PORTABLE.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "releases/latest" not in text and "snapshot_download" not in text, f.name
        assert "/resolve/main/" not in text and "bootstrap.pypa.io" not in text, f.name


def test_another_wording_model_needs_its_revision_file_and_check_sum(pz, tmp_path, monkeypatch):
    import preuzmi_model_predloga as pred
    with pytest.raises(SystemExit, match="--revizija, --datoteka i --sha256"):
        pred.get_model(tmp_path, "org/drugi-model", None)
    calls = []

    def fake(url, dest, s, size=None, opener=None):
        calls.append((url, s))
        Path(dest).write_bytes(b"gguf")
        return Path(dest)

    monkeypatch.setattr(pz, "download_checked", fake)
    pred.get_model(tmp_path, "org/drugi-model", None, "a" * 40, "m-Q4_K_M.gguf", "B" * 64)
    assert calls == [(f"https://huggingface.co/org/drugi-model/resolve/{'a' * 40}/m-Q4_K_M.gguf", "b" * 64)]
    assert pz.source_matches(tmp_path, "org/drugi-model", "a" * 40)


def test_the_label_reader_takes_only_the_pinned_quantisation(pz, tmp_path):
    import preuzmi_model_nalepnica as nal
    with pytest.raises(SystemExit):
        nal.get_model(tmp_path, "Q4_K_M")


def test_training_packages_never_replace_what_the_program_has(pz):
    import pripremi_obuku as po
    got = po.constraints([("torch", "2.14.1"), ("pip", "26.0"), ("Some_Pkg", "1.0"), ("PySide6.Essentials", "6.9")])
    assert got == ["pyside6-essentials==6.9", "some-pkg==1.0", "torch==2.14.1"]
    pinned = [*po.WHEELS.values(), *po.OPTIONAL_WHEELS.values(), po.PIP_WHEEL, *po.TORCH_CPU_WHEELS.values()]
    assert all(url.startswith("https://files.pythonhosted.org/") and re.fullmatch(r"[0-9a-f]{64}", s)
               for url, s, _ in pinned)


def test_the_portable_build_ships_the_shared_download_module():
    assert '"preuzimanje.py"' in (PORTABLE / "build_portable.py").read_text(encoding="utf-8")
