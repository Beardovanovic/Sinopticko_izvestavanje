"""Preuzima model slike DINOv2-small za proveru organa na fotografijama makroskopije u folder modeli/organi/
(jednom, ~89 MB; posle radi bez interneta).

    python tools/portable/preuzmi_model_organa.py                          u modeli\\organi pored programa
    python tools/portable/preuzmi_model_organa.py --u D:\\modeli\\organi     u zadati folder
    python tools/portable/preuzmi_model_organa.py --proxy http://192.168.10.254:8080

Preuzima jednu datoteku (onnx/model.onnx iz onnx-community/dinov2-small na Hugging Face, tačno određena verzija)
i proverava njen kontrolni zbir (sha256). Model je potreban na Jakom računaru (obuka) i, od sledeće verzije, na
računaru za makroskopiju (provera). Folder modeli\\organi se može kopirati USB-om na drugi računar. Model ne šalje
ništa van računara; fotografije se nikada ne šalju nikuda.
"""
import argparse
import hashlib
import os
import shutil
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
for base in (HERE, *HERE.parents[:2]):
    if (base / "sinoptik").is_dir():
        sys.path.insert(0, str(base))
        break
sys.path.insert(0, str(HERE))

from sinoptik import organ_check as OC  # noqa: E402

URL = f"https://huggingface.co/{OC.MODEL_REPO}/resolve/{OC.MODEL_REVISION}/{OC.MODEL_REMOTE}"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, dest: Path) -> None:
    part = dest.with_name(dest.name + ".preuzimanje")
    with urllib.request.urlopen(url, timeout=60) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    got = sha256(part)
    if got != OC.MODEL_SHA256:
        part.unlink(missing_ok=True)
        raise SystemExit(f"Kontrolni zbir preuzetog modela se ne slaže ({got}); pokušajte ponovo.")
    os.replace(part, dest)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--u", default=None, help="folder za model (podrazumevano modeli\\organi)")
    ap.add_argument("--proxy", default=None)
    a = ap.parse_args(argv)
    target = Path(a.u) / OC.MODEL_FILE if a.u else OC.model_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and sha256(target) == OC.MODEL_SHA256:
        print(f"Model je već preuzet i ispravan: {target}")
        return 0
    from preuzmi_model import use_proxy                # isti način kao za modele diktiranja
    p = use_proxy(a.proxy)
    if p:
        print(f"Proxy: {p}")
    print(f"Preuzimam {OC.MODEL_REPO} / {OC.MODEL_REMOTE} (~{OC.MODEL_BYTES / 1e6:.0f} MB)…")
    download(URL, target)
    print(f"Gotovo, kontrolni zbir je ispravan: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
