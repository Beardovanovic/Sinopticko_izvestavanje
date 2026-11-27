"""Priprema jači računar za obuku modela diktata (v0.51; jednom, potreban je internet).

Obuka (Obuka diktata.bat, sinoptik/dictation_train.py) uči model diktata svakog korisnika posebno, samo iz
njegovih snimaka, i radi bez interneta. Za nju su potrebni veliki paketi koji NISU u običnoj prenosivoj verziji
(nisu potrebni računarima za diktiranje): torch, transformers, peft, accelerate i, ako može, bitsandbytes
(8-bit model za grafičke kartice sa malo memorije). Ova skripta ih instalira u python\\ prenosive verzije i
preuzima osnovni model u formatu transformers (openai/whisper-large-v3, ~3 GB) u modeli\\_obuka\\.

    python\\python.exe pripremi_obuku.py                   torch za NVIDIA kartice (CUDA 12.6, ~2,5 GB)
    python\\python.exe pripremi_obuku.py --cpu             torch samo za procesor (bez grafičke kartice, ~200 MB)
    python\\python.exe pripremi_obuku.py --osnova REPO     drugi osnovni model sa Hugging Face-a
    python\\python.exe pripremi_obuku.py --bez-paketa      samo osnovni model
    python\\python.exe pripremi_obuku.py --bez-modela      samo paketi
    python\\python.exe pripremi_obuku.py --proxy http://192.168.10.254:8080

Proxy: --proxy, inače HTTPS_PROXY / HTTP_PROXY, inače proxy iz Windows podešavanja (kao preuzmi_model.py).
Grafička kartica nije obavezna: na kraju se ispiše šta torch vidi i koliko je memorije slobodno.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE
for base in (HERE, *HERE.parents[:2]):      # prenosiva verzija (skripta u korenu) ili tools/portable u izvornom kodu
    if (base / "sinoptik").is_dir():
        APP = base
        sys.path.insert(0, str(base))
        break
sys.path.insert(0, str(HERE))

from preuzmi_model import use_proxy  # noqa: E402
from sinoptik import dictation  # noqa: E402

TORCH_CUDA = "https://download.pytorch.org/whl/cu126"
TORCH_CPU = "https://download.pytorch.org/whl/cpu"
PACKAGES = ["transformers", "peft", "accelerate"]
OPTIONAL = ["bitsandbytes"]                      # 8-bit osnova za kartice sa < 7 GB slobodne memorije
GET_PIP = "https://bootstrap.pypa.io/get-pip.py"
BASE_REPO = "openai/whisper-large-v3"
BASE_PATTERNS = ["*.json", "*.safetensors", "*.txt"]
BASE_IGNORE = ["*fp32*", "*.msgpack", "*.bin", "*.h5", "*.onnx*"]   # samo fp16 safetensors (~3 GB), bez duplikata


def pip(*args: str, check: bool = True) -> bool:
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
           "--prefer-binary", *args]
    print(">", " ".join(cmd[3:]), flush=True)
    r = subprocess.run(cmd)
    if check and r.returncode:
        raise SystemExit(f"pip nije uspeo ({' '.join(args)}), kod {r.returncode}")
    return r.returncode == 0


def ensure_pip() -> None:
    """Prenosivi (embeddable) Python nema pip: preuzima se get-pip.py i pokreće jednom."""
    if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode == 0:
        return
    print(f"pip nije instaliran – preuzimam {GET_PIP}", flush=True)
    with tempfile.TemporaryDirectory() as t:
        dest = Path(t) / "get-pip.py"
        with urllib.request.urlopen(GET_PIP, timeout=120) as r:
            dest.write_bytes(r.read())
        subprocess.run([sys.executable, str(dest), "--no-warn-script-location"], check=True)


def install(cpu: bool) -> None:
    ensure_pip()
    pip("torch", "--index-url", TORCH_CPU if cpu else TORCH_CUDA)
    pip(*PACKAGES)
    if not cpu:
        for name in OPTIONAL:
            if not pip(name, check=False):
                print(f"{name} nije instaliran (nije obavezan): kartice sa malo memorije rade sa zamrznutim "
                      "enkoderom", flush=True)


def download_base(repo: str, dest_root: Path) -> Path:
    from huggingface_hub import snapshot_download
    name = repo.rstrip("/").split("/")[-1]
    dest = dest_root / name
    print(f"Osnovni model: preuzimam {repo} -> {dest} (~3 GB, može potrajati)", flush=True)
    snapshot_download(repo, local_dir=str(dest), allow_patterns=BASE_PATTERNS, ignore_patterns=BASE_IGNORE)
    need = ["config.json", "preprocessor_config.json", "tokenizer.json", "generation_config.json"]
    missing = [f for f in need if not (dest / f).is_file()]
    if missing or not any(dest.glob("*.safetensors")):
        raise SystemExit(f"Preuzimanje nije potpuno: nedostaje {', '.join(missing) or '*.safetensors'} u {dest}")
    print(f"Osnovni model: gotovo ({dest})")
    return dest


def report() -> int:
    """Šta torch vidi – u posebnom procesu, da se učitaju upravo instalirani paketi."""
    code = ("from sinoptik import dictation_train as t\n"
            "for line in t.gpu_report(): print(line)\n"
            "m = t.missing_packages()\n"
            "print('Paketi za obuku: ' + ('svi su tu' if not m else 'nedostaju ' + ', '.join(m)))\n")
    return subprocess.run([sys.executable, "-c", code], cwd=str(APP)).returncode


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cpu", action="store_true", help="torch samo za procesor (računar bez NVIDIA kartice)")
    ap.add_argument("--osnova", default=BASE_REPO, help=f"osnovni model na Hugging Face-u (podrazumevano {BASE_REPO})")
    ap.add_argument("--u", dest="dest", help="folder za osnovni model (podrazumevano: modeli/_obuka pored programa)")
    ap.add_argument("--bez-paketa", action="store_true", help="ne instalira pakete")
    ap.add_argument("--bez-modela", action="store_true", help="ne preuzima osnovni model")
    ap.add_argument("--proxy", help="npr. http://192.168.10.254:8080 (podrazumevano: iz okruženja / Windows-a)")
    a = ap.parse_args(argv)
    proxy = use_proxy(a.proxy)
    if proxy:
        print(f"Proxy: {proxy}")
    if not a.bez_paketa:
        install(a.cpu)
    if not a.bez_modela:
        dest = Path(a.dest) if a.dest else dictation.model_root() / "_obuka"
        dest.mkdir(parents=True, exist_ok=True)
        base = download_base(a.osnova, dest)
        if base.name != "whisper-large-v3":
            print(f"Drugi osnovni model: u sinoptik.ini upišite [obuka] osnova = {base}")
    print()
    report()
    print("\nGotovo. Obuka: 'Obuka diktata.bat' (ručno) ili 'Zakazi obuku diktata.bat' (svake noći kada je na redu).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
