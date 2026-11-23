"""Preuzima Whisper modele za diktiranje u folder modeli/ (jednom; posle radi bez interneta).

    python tools/portable/preuzmi_model.py                      u modeli/ pored programa
    python tools/portable/preuzmi_model.py --u D:\\modeli        u zadati folder
    python tools/portable/preuzmi_model.py --samo-konacni       samo whisper-large-v3 (bez brzog modela uživo)
    python tools/portable/preuzmi_model.py --kandidati          i modeli doučeni za srpski (za poređenje)
    python tools/portable/preuzmi_model.py --model whisper-large-v3-sr   jedan zadati model
    python tools/portable/preuzmi_model.py --proxy http://192.168.10.254:8080   preko zadatog proxy-ja

Proxy: --proxy, inače HTTPS_PROXY / HTTP_PROXY, inače proxy iz Windows podešavanja (Internet opcije).

whisper-large-v3 (~3 GB): konačni, tačniji prepis. whisper-large-v3-turbo (~1,6 GB): tekst uživo dok se govori.
Kandidati za poređenje (Podešavanja → Poređenje modela za diktiranje), ~3 GB svaki:
  whisper-large-v3-sr      Sagicc/faster-whisper-large-v3-sr (Common Voice 13, Fleurs, Južne vesti)
  whisper-large-v3-sr-v2   Sagicc/faster-whisper-large-sr-v2 (Common Voice 16, Fleurs, ParlaSpeech-RS)
Folder modeli/ se može kopirati na druge računare (npr. bez interneta).
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for base in (HERE, *HERE.parents[:2]):          # prenosiva verzija (skripta u korenu) ili tools/portable u izvornom kodu
    if (base / "sinoptik").is_dir():
        sys.path.insert(0, str(base))
        break

from sinoptik import dictation  # noqa: E402

def use_proxy(proxy: str | None = None) -> str | None:
    """Postavlja HTTP(S)_PROXY za preuzimanje (huggingface_hub, pip) i vraća proxy koji se koristi."""
    import os
    import urllib.request
    if not proxy:
        proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or \
            os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    if not proxy:
        found = urllib.request.getproxies()          # na Windows-u čita i podešavanja iz registra
        proxy = found.get("https") or found.get("http")
    if proxy:
        if "://" not in proxy:
            proxy = "http://" + proxy
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            os.environ[k] = proxy
    return proxy


FILES = ["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"]


def download(name: str, dest_root: Path) -> Path:
    from huggingface_hub import snapshot_download
    dest = dest_root / name
    if dictation.model_path(name, dest_root):
        print(f"{name}: već postoji ({dest})")
        return dest
    repo = dictation.MODEL_REPOS[name]
    print(f"{name}: preuzimam {repo} -> {dest} (može potrajati)", flush=True)
    snapshot_download(repo, local_dir=str(dest), allow_patterns=FILES)
    if not dictation.model_path(name, dest_root):
        raise SystemExit(f"{name}: preuzimanje nije potpuno (nema model.bin / config.json)")
    return dest


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--u", dest="dest", help="folder za modele (podrazumevano: modeli/ pored programa)")
    ap.add_argument("--samo-konacni", action="store_true", help="samo whisper-large-v3")
    ap.add_argument("--kandidati", action="store_true", help="i svi modeli za poređenje (doučeni za srpski)")
    ap.add_argument("--model", action="append", choices=sorted(dictation.MODEL_REPOS),
                    help="samo zadati model (može više puta)")
    ap.add_argument("--proxy", help="npr. http://192.168.10.254:8080 (podrazumevano: iz okruženja / Windows-a)")
    a = ap.parse_args(argv)
    proxy = use_proxy(a.proxy)
    if proxy:
        print(f"Proxy: {proxy}")
    dest = Path(a.dest) if a.dest else dictation.model_root()
    dest.mkdir(parents=True, exist_ok=True)
    if a.model:
        names = a.model
    else:
        names = [dictation.FINAL_MODEL] + ([] if a.samo_konacni else [dictation.LIVE_MODEL])
        if a.kandidati:
            names += [n for n in dictation.CANDIDATES if n not in names]
    for n in names:
        download(n, dest)
    print(f"Gotovo. Modeli su u {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
