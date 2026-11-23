"""Preuzima Whisper modele za diktiranje u folder modeli/ (jednom; posle radi bez interneta).

    python tools/portable/preuzmi_model.py                      u modeli/ pored programa
    python tools/portable/preuzmi_model.py --u D:\\modeli        u zadati folder
    python tools/portable/preuzmi_model.py --samo-konacni       samo whisper-large-v3 (bez brzog modela uživo)

whisper-large-v3 (~3 GB): konačni, tačniji prepis. whisper-large-v3-turbo (~1,6 GB): tekst uživo dok se govori.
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
    a = ap.parse_args(argv)
    dest = Path(a.dest) if a.dest else dictation.model_root()
    dest.mkdir(parents=True, exist_ok=True)
    names = [dictation.FINAL_MODEL] + ([] if a.samo_konacni else [dictation.LIVE_MODEL])
    for n in names:
        download(n, dest)
    print(f"Gotovo. Modeli su u {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
