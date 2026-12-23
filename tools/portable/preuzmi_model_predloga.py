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
Izdanje llama.cpp i podrazumevani model su zakucani na tačnu verziju i kontrolni zbir (preuzimanje.py). Drugi
model (--repo) se preuzima samo sa zadatom revizijom, datotekom i kontrolnim zbirom:
    ... --repo Qwen/Qwen3.5-4B-GGUF --revizija <commit> --datoteka <ime>.gguf --sha256 <zbir>
"""
import argparse
import fnmatch
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for base in (HERE, *HERE.parents[:2]):
    if (base / "sinoptik").is_dir():
        sys.path.insert(0, str(base))
        break
sys.path.insert(0, str(HERE))

import preuzimanje  # noqa: E402
from sinoptik import wording_model  # noqa: E402

DEFAULT_REPO = "unsloth/gemma-4-E4B-it-GGUF"
QUANTS = ("Q4_K_M", "Q4_0", "Q5_K_M", "Q4_K_S")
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


def get_llama(target: Path) -> None:
    """The pinned llama.cpp build for the processor (DL2), checked by its SHA-256."""
    asset = pick_asset([{"name": n} for n in preuzimanje.LLAMA_ASSETS])
    if asset is None:
        raise SystemExit(f"Na spisku proverenih izdanja llama.cpp nema datoteke {LLAMA_ASSET}.")
    preuzimanje.llama_download(target, [asset["name"]])


def get_model(target: Path, repo: str, quant: str | None, revision: str | None = None, name: str | None = None,
              sha: str | None = None) -> Path:
    """The default model from the pinned list; another repository only with its revision, file and check sum."""
    if repo in preuzimanje.HF_PINS:
        name = pick_gguf(list(preuzimanje.hf_pin(repo)["files"]), quant)
        if name is None or (quant and quant.lower() not in name.lower()):
            raise SystemExit(f"Za {repo} su proverene samo kvantizacije {', '.join(QUANTS)}.")
        print(f"Model: {repo} / {name}")
        return preuzimanje.hf_download(repo, target, [name], append=True)[0]
    if not (revision and name and sha):
        raise SystemExit(f"{repo} nije na spisku proverenih modela: navedite --revizija, --datoteka i --sha256 "
                         "(zbir sa stranice datoteke na Hugging Face-u).")
    print(f"Model: {repo} / {name} (revizija {revision})")
    out = preuzimanje.download_checked(preuzimanje.hf_url(repo, revision, name), target / name, sha.lower())
    preuzimanje.write_source(target, repo, revision, {name: (sha.lower(), out.stat().st_size)}, append=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--kvant", default=None)
    ap.add_argument("--revizija", default=None, help="commit repozitorijuma (samo za --repo van spiska)")
    ap.add_argument("--datoteka", default=None, help=".gguf datoteka (samo za --repo van spiska)")
    ap.add_argument("--sha256", default=None, help="kontrolni zbir datoteke (samo za --repo van spiska)")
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
    get_model(target, a.repo, a.kvant, a.revizija, a.datoteka, a.sha256)
    ok, why = wording_model.available({"mode": "local"}, target)
    print(why)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
