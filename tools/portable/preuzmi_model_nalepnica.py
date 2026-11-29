"""Preuzima model GLM-OCR za treće čitanje nalepnica preparata u folder modeli/ocr/ (jednom; posle radi bez interneta).

    python tools/portable/preuzmi_model_nalepnica.py                 llama-server + GLM-OCR (Q8_0, ~1,5 GB)
    python tools/portable/preuzmi_model_nalepnica.py --gpu           llama.cpp za Nvidia grafičku kartu (CUDA 12)
    python tools/portable/preuzmi_model_nalepnica.py --cpu           llama.cpp samo za procesor
    python tools/portable/preuzmi_model_nalepnica.py --u D:\\modeli\\ocr      u zadati folder
    python tools/portable/preuzmi_model_nalepnica.py --proxy http://192.168.10.254:8080

Preuzima llama.cpp za Windows (program llama-server.exe sa DLL datotekama; za grafičku kartu i CUDA runtime) sa
GitHub stranice izdanja i dve datoteke modela sa Hugging Face (ggml-org/GLM-OCR-GGUF: model i „mmproj”, deo koji
gleda sliku). Bez --gpu/--cpu bira sam: grafička karta kada je na računaru Nvidia upravljački program
(nvidia-smi). Folder modeli\\ocr se može kopirati USB-om ili preko deljenog foldera na drugi računar (Skladište
preparata, Jak računar). Model ne šalje ništa van računara: Sinoptik ga pokreće na 127.0.0.1.
Antivirus ponekad pogrešno prijavi llama.cpp: dozvolite folder modeli\\ocr (IT služba).
"""
import argparse
import fnmatch
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
for base in (HERE, *HERE.parents[:2]):
    if (base / "sinoptik").is_dir():
        sys.path.insert(0, str(base))
        break
sys.path.insert(0, str(HERE))

from sinoptik import ocr3  # noqa: E402

REPO = "ggml-org/GLM-OCR-GGUF"
QUANT = "Q8_0"                       # measured 29 Nov 2026: 98 of 98 printed test labels, as the full model
LLAMA_RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
CPU_ASSET = "*bin-win-cpu-x64.zip"
GPU_ASSET = "llama-*bin-win-cuda-12*-x64.zip"
CUDART_ASSET = "cudart-*win-cuda-12*-x64.zip"


def pick_files(files: list[str], quant: str = QUANT) -> tuple[str | None, str | None]:
    """(model, mmproj) .gguf of the repository in the wanted quantisation (else the first of each)."""
    ggufs = [f for f in files if f.lower().endswith(".gguf")]
    proj = [f for f in ggufs if "mmproj" in f.lower()]
    model = [f for f in ggufs if "mmproj" not in f.lower()]

    def best(cands):
        hit = [f for f in cands if quant.lower() in f.lower()]
        return sorted(hit or cands, key=len)[0] if (hit or cands) else None
    return best(model), best(proj)


def pick_assets(assets: list[dict], gpu: bool) -> list[dict]:
    names = sorted((a for a in assets if a.get("name")), key=lambda a: a["name"], reverse=True)
    if not gpu:
        return [a for a in names if fnmatch.fnmatch(a["name"], CPU_ASSET)][:1]
    main = [a for a in names if fnmatch.fnmatch(a["name"], GPU_ASSET)][:1]
    rt = [a for a in names if fnmatch.fnmatch(a["name"], CUDART_ASSET)][:1]
    return main + rt if main else []


def has_nvidia() -> bool:
    if shutil.which("nvidia-smi"):
        return True
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return Path(root, "System32", "nvidia-smi.exe").is_file()


def download(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)


def get_llama(target: Path, gpu: bool) -> None:
    with urllib.request.urlopen(LLAMA_RELEASES, timeout=60) as r:
        rel = json.loads(r.read().decode("utf-8"))
    chosen = pick_assets(rel.get("assets", []), gpu)
    if not chosen:
        raise SystemExit(f"U izdanju llama.cpp {rel.get('tag_name')} nema datoteke "
                         f"{GPU_ASSET if gpu else CPU_ASSET}.")
    for asset in chosen:
        print(f"llama.cpp {rel.get('tag_name')}: {asset['name']}")
        with tempfile.TemporaryDirectory() as tmp:
            z = Path(tmp) / asset["name"]
            download(asset["browser_download_url"], z)
            with zipfile.ZipFile(z) as zf:
                for name in zf.namelist():
                    base = Path(name).name
                    if base and not name.endswith("/") and base.lower().endswith((".exe", ".dll")):
                        with zf.open(name) as src, open(target / base, "wb") as out:
                            shutil.copyfileobj(src, out)


def get_model(target: Path, quant: str) -> None:
    from huggingface_hub import hf_hub_download, list_repo_files
    model, proj = pick_files(list_repo_files(REPO), quant)
    if model is None or proj is None:
        raise SystemExit(f"U {REPO} nema modela i mmproj .gguf datoteke.")
    for name in (model, proj):
        print(f"Model: {REPO} / {name}")
        hf_hub_download(REPO, name, local_dir=str(target))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--gpu", action="store_true", help="llama.cpp za Nvidia grafičku kartu (CUDA 12)")
    g.add_argument("--cpu", action="store_true", help="llama.cpp samo za procesor")
    ap.add_argument("--kvant", default=QUANT)
    ap.add_argument("--u", default=None)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--bez-programa", action="store_true", help="samo model (llama-server već postoji)")
    a = ap.parse_args(argv)
    target = Path(a.u) if a.u else ocr3.model_root()
    target.mkdir(parents=True, exist_ok=True)
    from preuzmi_model import use_proxy                # isti način kao za modele diktiranja
    p = use_proxy(a.proxy)
    if p:
        print(f"Proxy: {p}")
    gpu = a.gpu or (not a.cpu and has_nvidia())
    if not a.bez_programa:
        print("llama.cpp za " + ("grafičku kartu (CUDA)" if gpu else "procesor"))
        get_llama(target, gpu)
    get_model(target, a.kvant)
    ok, why = ocr3.installed(target)
    print(why)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
