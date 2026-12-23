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
Izdanje llama.cpp i model su zakucani na tačnu verziju i kontrolni zbir (preuzimanje.py); posle preuzimanja zbir se
proverava, iz zip-a se uzimaju samo llama-server.exe i DLL datoteke, a u folder se upisuje IZVOR.txt.
"""
import argparse
import fnmatch
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for base in (HERE, *HERE.parents[:2]):
    if (base / "sinoptik").is_dir():
        sys.path.insert(0, str(base))
        break
sys.path.insert(0, str(HERE))

import preuzimanje  # noqa: E402
from sinoptik import ocr3  # noqa: E402

REPO = "ggml-org/GLM-OCR-GGUF"
QUANT = "Q8_0"                       # measured 29 Nov 2026: 98 of 98 printed test labels, as the full model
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


def get_llama(target: Path, gpu: bool) -> None:
    """The pinned llama.cpp build (DL2: one release, each zip checked by its SHA-256, never "the latest")."""
    chosen = pick_assets([{"name": n} for n in preuzimanje.LLAMA_ASSETS], gpu)
    if not chosen:
        raise SystemExit(f"Na spisku proverenih izdanja llama.cpp nema datoteke {GPU_ASSET if gpu else CPU_ASSET}.")
    preuzimanje.llama_download(target, [a["name"] for a in chosen])


def get_model(target: Path, quant: str) -> None:
    model, proj = pick_files(list(preuzimanje.hf_pin(REPO)["files"]), quant)
    if model is None or proj is None or quant.lower() not in model.lower():
        raise SystemExit(f"Za {REPO} je proverena samo kvantizacija {QUANT}; {quant} se ne preuzima.")
    print(f"Model: {REPO} / {model}, {proj}")
    preuzimanje.hf_download(REPO, target, [model, proj], append=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--gpu", action="store_true", help="llama.cpp za Nvidia grafičku kartu (CUDA 12)")
    g.add_argument("--cpu", action="store_true", help="llama.cpp samo za procesor")
    ap.add_argument("--kvant", default=QUANT, help=f"samo proverena: {QUANT}")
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
