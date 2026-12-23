"""Zajednička provera preuzimanja za skripte „Preuzmi …” i „Pripremi računar za obuku diktata” (DL1, DL2, PT1).

Svaki program i model koji ove skripte preuzimaju sa interneta je zakucan na tačnu verziju (izdanje llama.cpp,
„revision” = commit repozitorijuma na Hugging Face-u, verzija paketa) i na kontrolni zbir SHA-256 svake datoteke.
Posle preuzimanja zbir se proverava; ako se ne slaže, preuzeta datoteka se briše i skripta staje sa porukom –
ništa neprovereno ne ostaje u folderu modela. Preuzimaju se samo javni alati i modeli, nikada podaci pacijenata.
Program BRPIS posle radi bez interneta.

Nova verzija nekog modela ili programa se uvodi svesno: menja se ovaj spisak (revizija i zbirovi), uz proveru.
U svaki folder modela upisuje se IZVOR.txt (repozitorijum, revizija, datoteke i zbirovi), da se zna šta je tu.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import urllib.request
from datetime import datetime
from pathlib import Path

SOURCE_FILE = "IZVOR.txt"
CHUNK = 1 << 20

# Hugging Face: repozitorijum -> revizija (commit) i {datoteka: (sha256, veličina u bajtima)}. Zbirovi su oni koje
# Hugging Face objavljuje za LFS datoteke, a za male datoteke izračunati iz te iste revizije (23.12.2026).
HF_PINS: dict[str, dict] = {
    "Systran/faster-whisper-large-v3": {
        "revision": "edaa852ec7e145841d8ffdb056a99866b5f0a478",
        "files": {
            "config.json": ("a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9", 2394),
            "model.bin": ("69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1", 3087284237),
            "preprocessor_config.json": ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
            "tokenizer.json": ("6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca", 2480617),
            "vocabulary.json": ("c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1", 1068114),
        },
    },
    "Sagicc/faster-whisper-large-v3-sr": {
        "revision": "348712e2a4faa1dd6ab52b357801565522ef18b5",
        "files": {
            "config.json": ("a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9", 2394),
            "model.bin": ("fb5140432b0fccd3906df3d834b3a5e90f26beb5680525cc304af1b6a403395c", 3087284237),
            "preprocessor_config.json": ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
            "tokenizer.json": ("6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca", 2480617),
            "vocabulary.json": ("c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1", 1068114),
        },
    },
    "Sagicc/faster-whisper-large-sr-v2": {
        "revision": "1e1bab6dd089811da64469f30751e5f0d50786e9",
        "files": {
            "config.json": ("a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9", 2394),
            "model.bin": ("09b6d18f5f706090d36fa9c794d979e63057e43a6c1c6246b54acb893b3fbeaf", 3087284237),
            "preprocessor_config.json": ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
            "tokenizer.json": ("6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca", 2480617),
            "vocabulary.json": ("c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1", 1068114),
        },
    },
    "mobiuslabsgmbh/faster-whisper-large-v3-turbo": {
        "revision": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        "files": {
            "config.json": ("b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e", 2263),
            "model.bin": ("e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da", 1617884929),
            "preprocessor_config.json": ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
            "tokenizer.json": ("297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd", 2710337),
            "vocabulary.json": ("c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1", 1068114),
        },
    },
    "Sagicc/whisper-large-v3-sr-cmb": {
        "revision": "ee8c1d786f4119c41c6b6da6a7ee12dcef1279cb",
        "files": {
            "added_tokens.json": ("3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0", 34648),
            "config.json": ("915887c6ef2b6ae36bf3540aa13186b2bb8422fdaef4d8ff3461c731509b7f7d", 1268),
            "generation_config.json": ("1a24d819662e958136c3df3fd196b5f8ecf8fc5caf30b43ed016b9829de3c40f", 3951),
            "merges.txt": ("2df2990a395e35e8dfbc7511e08c12d56018d8d04691e0133e5d63b21e154dc6", 493869),
            "model-00001-of-00002.safetensors": (
                "434e50a2bcf5c3b9e2b9ddaf341c9226bb02045b86410ed973b9cf935ceba8b3", 4993448880),
            "model-00002-of-00002.safetensors": (
                "fb743346410972c0d9c91e62a8ed9d8032f87c6ae7d19acd8dc7b2857c23d01a", 1180663192),
            "model.safetensors.index.json": (
                "42cd1e689ab096987f668b944b9440547114e00ecfe49304e3bc70167234d5b3", 111598),
            "normalizer.json": ("bf1c507dc8724ca9cf9903640dacfb69dae2f00edee4f21ceba106a7392f26dd", 52666),
            "preprocessor_config.json": ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
            "special_tokens_map.json": ("baea4ea09372eb4fca86b4e4346139fd73cb807d5087e9de0948e971739c3e74", 2186),
            "tokenizer.json": ("6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca", 2480617),
            "tokenizer_config.json": ("844b642c73a91359722f47b35705f7174686df33d252695d8572cf9ac03a6389", 282843),
            "vocab.json": ("e2aa043ef015641d363d8288e7c241c85e36a5c761fb303598e0710233344387", 1036558),
        },
    },
    "GoranS/whisper-large-v3-turbo-hr-parla": {
        "revision": "3247238374e3d81f55b1451a105294b306e093bd",
        "files": {
            "added_tokens.json": ("3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0", 34648),
            "config.json": ("800069072a7910cb56e552f47f72d32d33c2b9103dcccc162e5e0f5529902450", 1282),
            "generation_config.json": ("f06e9053da617d25ef3a3aa734b86b2ef01409cc958b44e733d9f775d9ed3d54", 2862),
            "merges.txt": ("2df2990a395e35e8dfbc7511e08c12d56018d8d04691e0133e5d63b21e154dc6", 493869),
            "model.safetensors": ("1fc519ad72278d625746a651939e43db3e98b54ef10a8370cec71461b1f0206c", 3235581408),
            "normalizer.json": ("bf1c507dc8724ca9cf9903640dacfb69dae2f00edee4f21ceba106a7392f26dd", 52666),
            "preprocessor_config.json": ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
            "special_tokens_map.json": ("baea4ea09372eb4fca86b4e4346139fd73cb807d5087e9de0948e971739c3e74", 2186),
            "tokenizer_config.json": ("844b642c73a91359722f47b35705f7174686df33d252695d8572cf9ac03a6389", 282843),
            "vocab.json": ("e2aa043ef015641d363d8288e7c241c85e36a5c761fb303598e0710233344387", 1036558),
        },
    },
    "openai/whisper-large-v3": {
        "revision": "06f233fe06e710322aca913c1bc4249a0d71fce1",
        "files": {
            "added_tokens.json": ("3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0", 34648),
            "config.json": ("ad0e8d1e46f4d01f7861a21509e5d0f977d6cc1f367a370603c92541d819807b", 1272),
            "generation_config.json": ("fbdfa70135de9b1d31553393f14e80aaeb1936ea36576b2ba864055943c09d23", 3903),
            "merges.txt": ("2df2990a395e35e8dfbc7511e08c12d56018d8d04691e0133e5d63b21e154dc6", 493869),
            "model.safetensors": ("a8e94b85976e5864ba3e9525c7e6c83b2a1eca42d4b797a0c7c24d778e40fd95", 3087130976),
            "normalizer.json": ("bf1c507dc8724ca9cf9903640dacfb69dae2f00edee4f21ceba106a7392f26dd", 52666),
            "preprocessor_config.json": ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
            "special_tokens_map.json": ("1c70773c078cb2ca96e0fcff113102f1d3e2b1504272c3bb63b035d4a6700d87", 2072),
            "tokenizer.json": ("6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca", 2480617),
            "tokenizer_config.json": ("844b642c73a91359722f47b35705f7174686df33d252695d8572cf9ac03a6389", 282843),
            "vocab.json": ("e2aa043ef015641d363d8288e7c241c85e36a5c761fb303598e0710233344387", 1036558),
        },
    },
    # Treće čitanje nalepnica preparata (preuzmi_model_nalepnica.py): GLM-OCR, kvantizacija Q8_0
    "ggml-org/GLM-OCR-GGUF": {
        "revision": "65a42de1148dbed2297e922b5dbc7d9b70c36578",
        "files": {
            "GLM-OCR-Q8_0.gguf": ("45bc244a6446aff850521dc41f18bc8d7105ad5f0c2c8c28af04e7cc4f4d50b1", 950433408),
            "mmproj-GLM-OCR-Q8_0.gguf": ("9c4b58e33e316ed142eb5dcb41abec3844d3e6e5dc361ffb782c3fa9d175141f",
                                         484403648),
        },
    },
    # „Prepiši mojim stilom” (preuzmi_model_predloga.py): Gemma 4 E4B, kvantizacije koje skripta nudi
    "unsloth/gemma-4-E4B-it-GGUF": {
        "revision": "bfc15c382204943c3a8fff0c750b94ae2364d7a3",
        "files": {
            "gemma-4-E4B-it-Q4_K_M.gguf": ("85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87",
                                           4977171584),
            "gemma-4-E4B-it-Q4_0.gguf": ("4a403d2e4d80281063e4f517b1c061ded8476b4011a4fc2ba7dbff707075547e",
                                         4836002944),
            "gemma-4-E4B-it-Q5_K_M.gguf": ("a5d6e634db151368d2caa4270fd32ab604d96c2d1291950586989f46d8e17d36",
                                           5481798784),
            "gemma-4-E4B-it-Q4_K_S.gguf": ("0fdbd6df44e505481a0636fe3160d230d6de2ecf0f8a20f06a5c64adef0cae00",
                                           4844850304),
        },
    },
}

# llama.cpp za Windows (llama-server.exe sa DLL datotekama), jedno zakucano izdanje sa GitHub-a. Iz zip-a se
# raspakuju samo llama-server.exe i DLL datoteke; ostali programi iz izdanja nisu potrebni.
LLAMA_TAG = "b13630"
LLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{name}"
LLAMA_ASSETS: dict[str, tuple[str, int]] = {
    "llama-b13630-bin-win-cpu-x64.zip": ("29e3e3f36b67bf7c3bb3b9de22ea687832fd4a58533f84660a4fc30d49f53da2", 27765230),
    "llama-b13630-bin-win-cuda-12.4-x64.zip": ("ac371ed88f298f70ad62bb19a263131e5e136473f037d9bc6943290579246f68",
                                               407669445),
    "cudart-llama-bin-win-cuda-12.4-x64.zip": ("8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
                                               391443627),
}
LLAMA_KEEP_EXE = ("llama-server.exe",)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def file_ok(path: Path, sha: str, size: int | None = None) -> bool:
    """The file is there with the pinned size and check sum."""
    try:
        if size is not None and Path(path).stat().st_size != size:
            return False
        return sha256(path) == sha
    except OSError:
        return False


def download_checked(url: str, dest: Path, sha: str, size: int | None = None, opener=None) -> Path:
    """Downloads url into dest under a temporary name, checks size and SHA-256 and only then gives it its name.
    A mismatch deletes the download and stops with a message (SystemExit)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".preuzimanje")
    opener = opener or urllib.request.urlopen
    try:
        with opener(url, timeout=120) as r, open(part, "wb") as fh:
            shutil.copyfileobj(r, fh, CHUNK)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise SystemExit(f"Preuzimanje {dest.name} nije uspelo ({e}); proverite internet ili proxy i pokušajte "
                         "ponovo.") from None
    got_size = part.stat().st_size
    if size is not None and got_size != size:
        part.unlink(missing_ok=True)
        raise SystemExit(f"{dest.name}: preuzeto {got_size} bajtova, a očekivano {size} – preuzimanje nije celo ili "
                         "je datoteka na serveru promenjena. Ništa nije sačuvano; pokušajte ponovo.")
    got = sha256(part)
    if got != sha:
        part.unlink(missing_ok=True)
        raise SystemExit(f"{dest.name}: kontrolni zbir se ne slaže sa zakucanom verzijom (dobijeno {got}, očekivano "
                         f"{sha}). Datoteka je obrisana i NIJE upotrebljena. Ako se ponovi, datoteka na serveru je "
                         "promenjena – javite administratoru.")
    os.replace(part, dest)
    return dest


def hf_url(repo: str, revision: str, name: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/{revision}/{name}"


def hf_pin(repo: str) -> dict:
    pin = HF_PINS.get(repo)
    if pin is None:
        raise SystemExit(f"{repo} nije na spisku proverenih modela (tools/portable/preuzimanje.py): bez zakucane "
                         "verzije i kontrolnog zbira se ne preuzima.")
    return pin


def hf_download(repo: str, dest: Path, names=None, opener=None, log=print, append: bool = False) -> list[Path]:
    """The pinned files of a Hugging Face repository (all, or names) into dest, each checked; a file already there
    with the right check sum is not downloaded again. Writes IZVOR.txt (append: after what is there, for a folder
    that also holds a program, e.g. llama-server)."""
    pin = hf_pin(repo)
    files = pin["files"]
    names = list(files) if names is None else list(names)
    unknown = [n for n in names if n not in files]
    if unknown:
        raise SystemExit(f"{repo}: {', '.join(unknown)} nije na spisku proverenih datoteka – ne preuzima se.")
    out = []
    for n in names:
        sha, size = files[n]
        target = Path(dest) / n
        if file_ok(target, sha, size):
            log(f"  {n}: već je tu i ispravna")
        else:
            log(f"  {n} ({size / 1e6:.0f} MB)…")
            download_checked(hf_url(repo, pin["revision"], n), target, sha, size, opener)
        out.append(target)
    write_source(dest, repo, pin["revision"], {n: files[n] for n in names}, append=append)
    return out


def write_source(dest: Path, source: str, revision: str, files: dict[str, tuple[str, int]], append=False) -> Path:
    """IZVOR.txt: where the files of this folder came from (source, revision, check sums)."""
    p = Path(dest) / SOURCE_FILE
    lines = [f"Izvor: {source}", f"Revizija: {revision}", f"Preuzeto: {datetime.now():%Y-%m-%d %H:%M}"]
    lines += [f"  {n}  sha256={s}  {z} B" for n, (s, z) in sorted(files.items())]
    old = p.read_text(encoding="utf-8") + "\n" if append and p.is_file() else ""
    p.write_text(old + "\n".join(lines) + "\n", encoding="utf-8")
    return p


def source_matches(dest: Path, source: str, revision: str) -> bool:
    """IZVOR.txt of the folder names this source at this revision (downloaded and checked earlier)."""
    try:
        text = (Path(dest) / SOURCE_FILE).read_text(encoding="utf-8")
    except OSError:
        return False
    return f"Izvor: {source}\nRevizija: {revision}\n" in text


def check_folder(repo: str, dest: Path, names=None) -> list[str]:
    """Files of a folder that do not match the pins (missing or another check sum); [] = all as pinned."""
    files = hf_pin(repo)["files"]
    return [n for n in (names or files) if not file_ok(Path(dest) / n, *files[n])]


def llama_download(target: Path, assets: list[str], opener=None, log=print) -> list[str]:
    """The pinned llama.cpp build into target: each zip checked, then only llama-server.exe and the DLLs taken."""
    import tempfile
    import zipfile
    taken = []
    for name in assets:
        if name not in LLAMA_ASSETS:
            raise SystemExit(f"{name} nije na spisku proverenih izdanja llama.cpp – ne preuzima se.")
        sha, size = LLAMA_ASSETS[name]
        log(f"llama.cpp {LLAMA_TAG}: {name} ({size / 1e6:.0f} MB)…")
        with tempfile.TemporaryDirectory() as tmp:
            z = download_checked(LLAMA_URL.format(tag=LLAMA_TAG, name=name), Path(tmp) / name, sha, size, opener)
            with zipfile.ZipFile(z) as zf:
                for info in zf.infolist():
                    base = Path(info.filename).name
                    low = base.lower()
                    if info.is_dir() or not base or not (low.endswith(".dll") or low in LLAMA_KEEP_EXE):
                        continue
                    with zf.open(info) as src, open(Path(target) / base, "wb") as out:
                        shutil.copyfileobj(src, out, CHUNK)
                    taken.append(base)
    write_source(target, f"github.com/ggml-org/llama.cpp izdanje {LLAMA_TAG}", LLAMA_TAG,
                 {n: LLAMA_ASSETS[n] for n in assets}, append=True)
    return taken
