"""Preuzima lokalni jezički model za „Prepiši mojim stilom” u folder modeli/predlog/ (jednom; posle radi bez interneta).

    python tools/portable/preuzmi_model_predloga.py                       Gemma 4 E4B (Q4, ~4,5 GB) + llama-server
    python tools/portable/preuzmi_model_predloga.py --repo Qwen/Qwen3.5-4B-GGUF       drugi model (GGUF repozitorijum)
    python tools/portable/preuzmi_model_predloga.py --kvant Q5_K_M        druga kvantizacija
    python tools/portable/preuzmi_model_predloga.py --u D:\\modeli\\predlog   u zadati folder
    python tools/portable/preuzmi_model_predloga.py --proxy http://192.168.10.254:8080

Preuzima dve stvari: llama.cpp za Windows (procesor, x64; program llama-server.exe sa svojim DLL datotekama) sa
GitHub stranice izdanja i jednu .gguf datoteku modela sa Hugging Face. Folder modeli/predlog se može kopirati na
druge računare ili na jači računar u bolnici. Na tom računaru model se pokreće ovako (adresa se upisuje u
Podešavanja → Predlog teksta):
    llama-server.exe -m <model>.gguf --host 0.0.0.0 --port 8080 -c 4096 -ngl 99
Antivirus ponekad pogrešno prijavi llama.cpp: dozvolite folder modeli\\predlog (IT služba).
"""
import argparse
import fnmatch
import json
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

from sinoptik import wording_model  # noqa: E402

DEFAULT_REPO = "unsloth/gemma-4-E4B-it-GGUF"
QUANTS = ("Q4_K_M", "Q4_0", "Q5_K_M", "Q4_K_S")
LLAMA_RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
LLAMA_ASSET = "*bin-win-cpu-x64.zip"


def pick_gguf(files: list[str], quant: str | None = None) -> str | None:
    """The model file of a GGUF repository: the wanted quantisation (else the usual Q4 ones), never a vision
    projector (mmproj) or a split part other than the first."""
    cands = [f for f in files if f.lower().endswith(".gguf") and "mmproj" not in f.lower()
             and ("-of-" not in f or "-00001-of-" in f)]
    for q in ((quant,) if quant else ()) + QUANTS:
        hit = [f for f in cands if q.lower() in f.lower()]
        if hit:
            return sorted(hit, key=len)[0]
    return None


def pick_asset(assets: list[dict]) -> dict | None:
    return next((a for a in assets if fnmatch.fnmatch(a.get("name", ""), LLAMA_ASSET)), None)


def use_proxy(proxy: str | None):
    from preuzmi_model import use_proxy as up      # isti način kao za modele diktiranja
    return up(proxy)


def download(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)


def get_llama(target: Path) -> None:
    with urllib.request.urlopen(LLAMA_RELEASES, timeout=60) as r:
        rel = json.loads(r.read().decode("utf-8"))
    asset = pick_asset(rel.get("assets", []))
    if asset is None:
        raise SystemExit(f"U izdanju {rel.get('tag_name')} nema datoteke {LLAMA_ASSET}.")
    print(f"llama.cpp {rel.get('tag_name')}: {asset['name']}")
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / asset["name"]
        download(asset["browser_download_url"], z)
        with zipfile.ZipFile(z) as zf:
            for name in zf.namelist():
                base = Path(name).name
                if base and not name.endswith("/") and (base.lower().endswith((".exe", ".dll"))):
                    with zf.open(name) as src, open(target / base, "wb") as out:
                        shutil.copyfileobj(src, out)


def get_model(target: Path, repo: str, quant: str | None) -> Path:
    from huggingface_hub import hf_hub_download, list_repo_files
    name = pick_gguf(list_repo_files(repo), quant)
    if name is None:
        raise SystemExit(f"U {repo} nema .gguf datoteke ({quant or ', '.join(QUANTS)}).")
    print(f"Model: {repo} / {name}")
    return Path(hf_hub_download(repo, name, local_dir=str(target)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--kvant", default=None)
    ap.add_argument("--u", default=None)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--bez-programa", action="store_true", help="samo model (llama-server već postoji)")
    a = ap.parse_args(argv)
    target = Path(a.u) if a.u else wording_model.model_root()
    target.mkdir(parents=True, exist_ok=True)
    p = use_proxy(a.proxy)
    if p:
        print(f"Proxy: {p}")
    if not a.bez_programa:
        get_llama(target)
    get_model(target, a.repo, a.kvant)
    ok, why = wording_model.available({"mode": "local"}, target)
    print(why)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
