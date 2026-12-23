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
  whisper-large-v3-sr-cmb  Sagicc/whisper-large-v3-sr-cmb (najnoviji srpski)            -- pretvara se
  whisper-large-v3-turbo-hr GoranS/whisper-large-v3-turbo-hr-parla (hrvatski turbo)      -- pretvara se
Modeli „pretvara se” objavljeni su samo u formatu transformers; posle preuzimanja (~3-6 GB) pretvaraju se u
CTranslate2 (float16). Za to su jednom potrebni paketi transformers i torch (~1 GB, samo za pretvaranje):
    python\\python.exe -m pip install transformers
    python\\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
Folder modeli/ se može kopirati na druge računare (npr. bez interneta).
Svaki model je zakucan na tačnu reviziju repozitorijuma i kontrolni zbir svake datoteke (preuzimanje.py); posle
preuzimanja zbir se proverava, a u folder modela se upisuje IZVOR.txt (repozitorijum, revizija, zbirovi).
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for base in (HERE, *HERE.parents[:2]):          # prenosiva verzija (skripta u korenu) ili tools/portable u izvornom kodu
    if (base / "sinoptik").is_dir():
        sys.path.insert(0, str(base))
        break

sys.path.insert(0, str(HERE))

import preuzimanje  # noqa: E402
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


SOURCE_FILES = ["*.json", "*.safetensors", "*.txt", "*.model"]
CONVERT_HELP = ("Za pretvaranje su potrebni transformers i torch:\n"
                "    python\\python.exe -m pip install transformers\n"
                "    python\\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu")


def pinned_files(repo: str, patterns: list[str]) -> list[str]:
    """The pinned files of repo that match the patterns (DL1: never "whatever the repository has today")."""
    import fnmatch
    return [n for n in preuzimanje.hf_pin(repo)["files"] if any(fnmatch.fnmatch(n, p) for p in patterns)]


def convert(name: str, dest_root: Path) -> Path:
    """Preuzima model u formatu transformers u modeli/_izvor/<ime> i pretvara ga u modeli/<ime> (CTranslate2)."""
    dest = dest_root / name
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
        from ctranslate2.converters import TransformersConverter
    except ImportError as e:
        raise SystemExit(f"{name}: nedostaje paket ({e}).\n{CONVERT_HELP}")
    src = dest_root / "_izvor" / name
    repo = dictation.MODEL_REPOS[name]
    print(f"{name}: preuzimam {repo} -> {src} (može potrajati)", flush=True)
    preuzimanje.hf_download(repo, src, pinned_files(repo, SOURCE_FILES))
    print(f"{name}: pretvaram u CTranslate2 -> {dest}", flush=True)
    copy = [f for f in ("tokenizer.json", "preprocessor_config.json") if (src / f).is_file()]
    TransformersConverter(str(src), copy_files=copy, load_as_float16=True).convert(
        str(dest), quantization="float16", force=True)
    if not dictation.model_path(name, dest_root):
        raise SystemExit(f"{name}: pretvaranje nije uspelo (nema model.bin / config.json)")
    pin = preuzimanje.hf_pin(repo)
    preuzimanje.write_source(dest, f"{repo} (pretvoren u CTranslate2 iz modeli/_izvor/{name})", pin["revision"],
                             {n: pin["files"][n] for n in pinned_files(repo, SOURCE_FILES)})
    print(f"{name}: gotovo. Izvorni fajlovi u {src} mogu da se obrišu.")
    return dest


def existing(name: str, dest: Path) -> str:
    """A model folder that is already there: from this pinned revision (IZVOR.txt), checked now against the pins,
    or different (e.g. copied from another source) – then only a warning, nothing is deleted."""
    repo = dictation.MODEL_REPOS[name]
    pin = preuzimanje.hf_pin(repo)
    if preuzimanje.source_matches(dest, repo, pin["revision"]) or name in dictation.CONVERT:
        return f"{name}: već postoji ({dest})"
    bad = preuzimanje.check_folder(repo, dest, pinned_files(repo, FILES))
    if not bad:
        preuzimanje.write_source(dest, repo, pin["revision"],
                                 {n: pin["files"][n] for n in pinned_files(repo, FILES)})
        return f"{name}: već postoji i odgovara zakucanoj verziji ({dest})"
    return (f"{name}: već postoji, ali se NE slaže sa zakucanom verzijom ({', '.join(bad)}). Ako ga niste namerno "
            f"doneli odnekud drugde, obrišite folder {dest} i pokrenite preuzimanje ponovo.")


def download(name: str, dest_root: Path) -> Path:
    dest = dest_root / name
    if dictation.model_path(name, dest_root):
        print(existing(name, dest))
        return dest
    if name in dictation.CONVERT:
        return convert(name, dest_root)
    repo = dictation.MODEL_REPOS[name]
    print(f"{name}: preuzimam {repo} -> {dest} (može potrajati)", flush=True)
    preuzimanje.hf_download(repo, dest, pinned_files(repo, FILES))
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
    failed = []
    for n in names:
        try:
            download(n, dest)
        except SystemExit as e:                  # jedan model ne sme da zaustavi ostale
            print(e)
            failed.append(n)
    if failed:
        print(f"Nisu preuzeti: {', '.join(failed)}")
        return 1
    print(f"Gotovo. Modeli su u {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
