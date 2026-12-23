"""Priprema jači računar za obuku modela diktata (v0.51; jednom, potreban je internet).

Obuka (Obuka diktata.bat, sinoptik/dictation_train.py) uči model diktata svakog korisnika posebno, samo iz
njegovih snimaka, i radi bez interneta. Za nju su potrebni veliki paketi koji NISU u običnoj prenosivoj verziji
(nisu potrebni računarima za diktiranje): torch, transformers, peft, accelerate i, ako može, bitsandbytes
(8-bit model za grafičke kartice sa malo memorije). Ova skripta ih instalira u python\\ prenosive verzije i
preuzima osnovni model u formatu transformers (openai/whisper-large-v3, ~3 GB) u modeli\\_obuka\\.

    python\\python.exe pripremi_obuku.py                   torch za NVIDIA kartice (CUDA 12.6, ~2,5 GB)
    python\\python.exe pripremi_obuku.py --cpu             torch samo za procesor (bez grafičke kartice, ~200 MB)
    python\\python.exe pripremi_obuku.py --osnova REPO     drugi osnovni model (samo sa spiska u preuzimanje.py)
    python\\python.exe pripremi_obuku.py --bez-paketa      samo osnovni model
    python\\python.exe pripremi_obuku.py --bez-modela      samo paketi
    python\\python.exe pripremi_obuku.py --proxy http://192.168.10.254:8080

Proxy: --proxy, inače HTTPS_PROXY / HTTP_PROXY, inače proxy iz Windows podešavanja (kao preuzmi_model.py).
Grafička kartica nije obavezna: na kraju se ispiše šta torch vidi i koliko je memorije slobodno.

Sve je zakucano (PT1, DL1): tačne verzije paketa (torch, transformers, peft, accelerate, bitsandbytes), pip iz
proverenog wheel-a umesto neproverenog get-pip.py, osnovni model na tačnoj reviziji sa kontrolnim zbirom svake
datoteke. Paketi koje prenosiva verzija već ima (numpy, tokenizers, ctranslate2, ...) se NE menjaju: pip dobija
spisak njihovih verzija kao ograničenje, pa javi grešku umesto da ih tiho zameni.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE
for base in (HERE, *HERE.parents[:2]):      # prenosiva verzija (skripta u korenu) ili tools/portable u izvornom kodu
    if (base / "sinoptik").is_dir():
        APP = base
        sys.path.insert(0, str(base))
        break
sys.path.insert(0, str(HERE))

import preuzimanje  # noqa: E402
from preuzmi_model import use_proxy  # noqa: E402
from sinoptik import dictation  # noqa: E402

TORCH_CUDA = "https://download.pytorch.org/whl/cu126"
# PT1: tačne verzije. torch 2.14.1 je poslednje izdanje sa CUDA 12.6 (od 2.15 se ne objavljuje); za procesor se
# wheel preuzima sa PyPI-ja i proverava kontrolnim zbirom (samo za Python 3.14 prenosive verzije).
TORCH_VERSION = "2.14.1"
TORCH_CPU_WHEELS = {
    "cp314": ("https://files.pythonhosted.org/packages/d9/dc/a36a4431ab5e3ad168a75f341e24677a4bbbf0c5dda59c97a7079262bb94/"
              "torch-2.14.1-cp314-cp314-win_amd64.whl",
              "d02a4c48a2ca5fb7654e36e71f710f74494d83f1f10aaff8e059dd554adca956", 124110781),
}
# (wheel sa PyPI-ja, sha256, veličina) – preuzima se, proverava i tek onda instalira
WHEELS = {
    "transformers": ("https://files.pythonhosted.org/packages/07/b3/ddfec4c96dec0665e71b5d3df9137959e934888d392fa49153"
                     "2b90e8ba12/transformers-5.27.1-py3-none-any.whl",
                     "fa82934c056b7cbec8f5db14b2a9ed6ea80ca9e61594f35e434ce208ed5f3ca8", None),
    "peft": ("https://files.pythonhosted.org/packages/60/f2/107e752b64f5636ff92aed4010bad2448d9dd15d9fcf6c1c01b1075dfd76/"
             "peft-0.22.0-py3-none-any.whl", "397f09710e3e1b6ad730211468839aa271732b51a50e99d4f44f2a6e8d9a9f0b", None),
    "accelerate": ("https://files.pythonhosted.org/packages/29/8e/d77aa769cf76472ede10e73e5c27ed22587ff12091fdd7408bc390"
                   "f41af7/accelerate-1.16.0-py3-none-any.whl",
                   "180885b6d7b05a19dc2dd6f722c5ce930f615e81e9e5f79d3ca910ddb9e6859e", None),
}
OPTIONAL_WHEELS = {                              # 8-bit osnova za kartice sa < 7 GB slobodne memorije
    "bitsandbytes": ("https://files.pythonhosted.org/packages/1f/8a/860351ae531add1f770492d6adb8d61a08457e23222acae434"
                     "bb6a301e65/bitsandbytes-0.51.0-py3-none-win_amd64.whl",
                     "e4b144f135cdab7d3bb0ca9deca9522d1a5736f636091352d5f1e0f30202c037", None),
}
PIP_WHEEL = ("https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/"
             "pip-26.3.1-py3-none-any.whl", "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb", None)
# Ovi se smeju menjati (programu nisu bitni, a novi paketi traže novije); sve ostalo što je već u python\ ostaje.
MAY_CHANGE = {"pip", "setuptools", "wheel", "huggingface-hub", "typing-extensions", "filelock", "fsspec", "packaging",
              "tqdm"}
BASE_REPO = "openai/whisper-large-v3"
BASE_PATTERNS = ["*.json", "*.safetensors", "*.txt"]
BASE_IGNORE = ["*fp32*", "*.msgpack", "*.bin", "*.h5", "*.onnx*"]   # samo fp16 safetensors (~3 GB), bez duplikata


def _norm(name: str) -> str:
    import re
    return re.sub(r"[-_.]+", "-", name).lower()


def constraints(dists=None) -> list[str]:
    """name==version of every package the portable version already has (except MAY_CHANGE): pip may add packages
    but never replace one the program was built and tested with."""
    if dists is None:
        from importlib import metadata
        dists = metadata.distributions()
    out = {}
    for d in dists:
        name = d.metadata["Name"] if hasattr(d, "metadata") else d[0]
        ver = d.version if hasattr(d, "version") else d[1]
        if name and _norm(name) not in MAY_CHANGE:
            out[_norm(name)] = f"{_norm(name)}=={ver}"
    return sorted(out.values())


def pip(*args: str, check: bool = True, constraint: Path | None = None) -> bool:
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
           "--prefer-binary", *(["-c", str(constraint)] if constraint else []), *args]
    print(">", " ".join(cmd[3:]), flush=True)
    r = subprocess.run(cmd)
    if check and r.returncode:
        raise SystemExit(f"pip nije uspeo ({' '.join(args)}), kod {r.returncode}. Paketi prenosive verzije se ne "
                         "menjaju; ako pip javlja sukob verzija, javite administratoru.")
    return r.returncode == 0


def fetch(url: str, sha: str, size: int | None, folder: Path) -> Path:
    """A pinned wheel, downloaded and checked by its SHA-256 (a mismatch stops before anything is installed)."""
    return preuzimanje.download_checked(url, Path(folder) / url.rsplit("/", 1)[-1], sha, size)


def ensure_pip(tmp: Path) -> None:
    """Prenosivi (embeddable) Python nema pip: instalira se iz proverenog pip wheel-a (ne iz get-pip.py)."""
    if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode == 0:
        return
    print("pip nije instaliran – preuzimam proveren pip wheel", flush=True)
    whl = fetch(*PIP_WHEEL, tmp)
    subprocess.run([sys.executable, str(whl / "pip"), "install", "--no-index", "--no-warn-script-location",
                    str(whl)], check=True)


def install(cpu: bool) -> None:
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        ensure_pip(tmp)
        cons = tmp / "ograničenja.txt"
        cons.write_text("\n".join(constraints()) + "\n", encoding="utf-8")
        tag = f"cp{sys.version_info[0]}{sys.version_info[1]}"
        if cpu:
            if tag not in TORCH_CPU_WHEELS:
                raise SystemExit(f"Za Python {sys.version_info[0]}.{sys.version_info[1]} nema proverenog torch "
                                 f"{TORCH_VERSION} (samo {', '.join(TORCH_CPU_WHEELS)}).")
            pip(str(fetch(*TORCH_CPU_WHEELS[tag], tmp)), constraint=cons)
        else:
            pip(f"torch=={TORCH_VERSION}", "--index-url", TORCH_CUDA, constraint=cons)
        pip(*(str(fetch(*w, tmp)) for w in WHEELS.values()), constraint=cons)
        if not cpu:
            for name, w in OPTIONAL_WHEELS.items():
                if not pip(str(fetch(*w, tmp)), check=False, constraint=cons):
                    print(f"{name} nije instaliran (nije obavezan): kartice sa malo memorije rade sa zamrznutim "
                          "enkoderom", flush=True)


def download_base(repo: str, dest_root: Path) -> Path:
    import fnmatch
    name = repo.rstrip("/").split("/")[-1]
    dest = dest_root / name
    files = [n for n in preuzimanje.hf_pin(repo)["files"]
             if any(fnmatch.fnmatch(n, p) for p in BASE_PATTERNS)
             and not any(fnmatch.fnmatch(n, p) for p in BASE_IGNORE)]
    print(f"Osnovni model: preuzimam {repo} -> {dest} (~3 GB, može potrajati)", flush=True)
    preuzimanje.hf_download(repo, dest, files)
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
