"""„Prepiši mojim stilom” – the optional offline language model of the wording suggestions (v0.50, part B).

Stage 2 of the staged plan Bojan chose on 27 Nov 2026: the statistics of wording.py give the draft; a local model
may then rewrite that draft more freely, with the user's own (or the department's) most similar signed texts as
examples. Nothing is trained here, and nothing ever leaves the hospital:

  * the model runs either on this PC (llama.cpp's llama-server.exe and one .gguf model file in modeli\\predlog\\
    beside the program, started on 127.0.0.1 when first needed) or on the hospital's strong machine, whose address
    is a setting; an address must be on the local network (private IPv4, localhost, a bare computer name or .local /
    .lan) – no internet address is accepted, and the system proxy is never used;
  * the model sees only masked text (wording.mask): no number, date or case number of any patient. The draft's
    slots are shown to it as {A}, {B} …; it must keep each one exactly once and may not write a digit (a grammar
    forbids digits and Cyrillic, and the answer is checked again), then the program fills the slots from this
    case's protocol data like any proposal (wording.fill);
  * the three levels of language: general Serbian comes from the base model, medical Serbian from a glossary of the
    case's MKB-10 names and chosen answers (wording.glossary), the pathologist's style from the retrieved texts.

The button is hidden while the model is off or its files / server are not there (available()). Default models (the
research of 27 Nov 2026, Apache 2.0): Gemma 4 E4B-it Q4 (~4.5 GB) or Qwen3.5-4B on a PC; on the hospital machine
with more memory a 7–9B model (e.g. Qwen3.5-9B) – see docs/PREDLOG_TEKSTA.md.

No Qt in this module.
"""
from __future__ import annotations

import atexit
import ipaddress
import json
import os
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

SETTING = "wording_model"            # shared database setting (JSON): the same for every PC
MODES = {"off": "Isključeno", "local": "Na ovom računaru (modeli\\predlog)", "server": "Na računaru u bolnici"}
DEFAULT = {"mode": "off", "url": "", "threads": 0}
LOCAL_DIR = "predlog"
SERVER_EXE = "llama-server.exe" if os.name == "nt" else "llama-server"
TIMEOUT = 180                        # s, one rewrite on a slow processor
MAX_EXAMPLES = 3
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# answer: any text without digits and without Cyrillic (GBNF of llama.cpp)
GRAMMAR = 'root ::= [^0-9\\u0400-\\u04FF]+'
IJEKAVIAN = ("mjer", "bijel", "cijel", "tijel", "rijetk", "vrijem", "mjest", "promjen", "lijev", "dijel", "gdje",
             "ovdje", "uvijek", "tjedan", "žlijezd", "presjek", "isječ", "cjel", "mjeseč", "sljedeć", "uvjet")


class ModelError(Exception):
    pass


# ---------------------------------------------------------------- settings
def config(db) -> dict:
    try:
        cfg = json.loads(db.setting(SETTING) or "{}")
    except ValueError:
        cfg = {}
    return {**DEFAULT, **{k: v for k, v in cfg.items() if k in DEFAULT}}


def save_config(db, cfg: dict, user=None) -> None:
    """Administrator only (wording.require_admin)."""
    from .wording import require_admin
    require_admin(user)
    clean = {**DEFAULT, **{k: v for k, v in cfg.items() if k in DEFAULT}}
    if clean["mode"] not in MODES:
        raise ValueError(clean["mode"])
    if clean["mode"] == "server":
        why = url_problem(clean["url"])
        if why:
            raise ValueError(why)
    db.set_setting(SETTING, json.dumps(clean))


def url_problem(url: str) -> str | None:
    """Why an address is not accepted (None = fine): only http(s) on the hospital's own network."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return "Adresa nije ispravna."
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "Upišite adresu u obliku http://192.168.x.x:8080"
    host = parts.hostname
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith((".local", ".lan", ".localdomain")) or host == "localhost":
            return None
        return "Dozvoljen je samo računar u bolničkoj mreži (ime računara ili lokalna IP adresa), ne adresa na internetu."
    if ip.is_private or ip.is_loopback or ip.is_link_local:
        return None
    return "Dozvoljena je samo lokalna IP adresa (10.x, 172.16–31.x, 192.168.x), ne adresa na internetu."


def model_root() -> Path:
    from .dictation import model_root as root
    return root() / LOCAL_DIR


def local_files(root: Path | None = None) -> tuple[Path | None, Path | None]:
    """(llama-server, the .gguf model) in modeli\\predlog\\, or None where missing. The largest .gguf is the model
    (a vision projector 'mmproj-*.gguf' is not)."""
    root = root or model_root()
    exe = root / SERVER_EXE
    ggufs = sorted((p for p in root.glob("*.gguf") if not p.name.lower().startswith("mmproj")),
                   key=lambda p: p.stat().st_size, reverse=True) if root.is_dir() else []
    return (exe if exe.is_file() else None), (ggufs[0] if ggufs else None)


def available(cfg: dict, root: Path | None = None) -> tuple[bool, str]:
    """Whether the button „Prepiši mojim stilom” is shown, and why not."""
    mode = cfg.get("mode", "off")
    if mode == "off":
        return False, "Model je isključen (Podešavanja → Predlog teksta)."
    if mode == "server":
        why = url_problem(cfg.get("url", ""))
        return (why is None), (why or f"Model na računaru {cfg['url']}")
    exe, gguf = local_files(root)
    if exe is None or gguf is None:
        return False, f"U folderu {root or model_root()} nema programa {SERVER_EXE} i modela .gguf."
    return True, f"Model {gguf.name} na ovom računaru"


# ---------------------------------------------------------------- the local server
class LocalServer:
    """llama-server started once per program on 127.0.0.1 and a free port; stopped when the program ends."""
    _proc: subprocess.Popen | None = None
    _url: str | None = None

    @classmethod
    def url(cls, cfg: dict, root: Path | None = None, wait: float = 120.0) -> str:
        if cls._proc is not None and cls._proc.poll() is None and cls._url:
            return cls._url
        exe, gguf = local_files(root)
        if exe is None or gguf is None:
            raise ModelError(available(cfg, root)[1])
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        args = [str(exe), "-m", str(gguf), "--host", "127.0.0.1", "--port", str(port), "-c", "4096",
                "--no-webui"]
        if cfg.get("threads"):
            args += ["-t", str(int(cfg["threads"]))]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cls._proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
                                     cwd=str(exe.parent))
        cls._url = f"http://127.0.0.1:{port}"
        atexit.register(cls.stop)
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if cls._proc.poll() is not None:
                raise ModelError("Program modela se zatvorio odmah po pokretanju (proverite antivirus i datoteke "
                                 "u modeli\\predlog).")
            try:
                if _get(cls._url + "/health", 2).get("status") == "ok":
                    return cls._url
            except (OSError, ValueError, ModelError):
                pass
            time.sleep(0.5)
        raise ModelError("Model se nije učitao za dva minuta.")

    @classmethod
    def stop(cls) -> None:
        if cls._proc is not None and cls._proc.poll() is None:
            cls._proc.terminate()
        cls._proc = None


def endpoint(cfg: dict, root: Path | None = None) -> str:
    if cfg.get("mode") == "server":
        why = url_problem(cfg.get("url", ""))
        if why:
            raise ModelError(why)
        return cfg["url"].rstrip("/")
    if cfg.get("mode") == "local":
        return LocalServer.url(cfg, root)
    raise ModelError("Model je isključen.")


# ---------------------------------------------------------------- HTTP (never through a proxy)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(url: str, timeout: float) -> dict:
    try:
        with _OPENER.open(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.URLError as e:
        raise ModelError(f"Model nije dostupan ({e.reason}).") from e


def _post(url: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise ModelError(f"Model je odbio zahtev (HTTP {e.code}).") from e
    except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
        raise ModelError(f"Model nije odgovorio ({getattr(e, 'reason', e)}).") from e


def check_connection(cfg: dict, root: Path | None = None) -> str:
    base = endpoint(cfg, root)
    info = _get(base + "/health", 10)
    return f"Veza je u redu ({base}, stanje: {info.get('status', '?')})."


# ---------------------------------------------------------------- prompt and answer
_SLOT_RE = re.compile(r"⟦[^⟧]*⟧")
_LETTER_RE = re.compile(r"\{([A-Z])\}")


def to_letters(masked: str) -> tuple[str, dict[str, str]]:
    """Slots of the draft -> {A}, {B} … (and the map back)."""
    mapping: dict[str, str] = {}

    def rep(m):
        letter = LETTERS[len(mapping)] if len(mapping) < len(LETTERS) else None
        if letter is None:
            raise ModelError("Predlog ima previše podataka za prepis.")
        mapping[letter] = m.group(0)
        return "{" + letter + "}"
    return _SLOT_RE.sub(rep, masked), mapping


def example_text(masked: str) -> str:
    return _SLOT_RE.sub("{…}", masked)


FIELD_WORDS = {"gross": "makroskopski opis (opis preparata pri makroskopiji)",
               "micro": "mikroskopski (patohistološki) opis"}


def messages(fld: str, draft: str, examples: list[str], terms: list[str]) -> list[dict]:
    system = (
        "Ti si pomoćnik patologa u Srbiji. Pišeš isključivo na srpskom jeziku, latinicom, ekavski, stručnim "
        "patološkim jezikom. Ne izmišljaš nalaze: zadržavaš sve što piše u nacrtu i ništa ne dodaješ. "
        "Oznake u vitičastim zagradama, na primer {A}, su podaci koje program sam upisuje: svaku oznaku zadrži "
        "tačno jednom, nepromenjenu. Ne piši nikakve brojke. Mere se pišu u milimetrima (mm), nikad u centimetrima.")
    parts = [f"Prepiši ovaj {FIELD_WORDS[fld]} tako da bude napisan stilom i rečima kao primeri istog patologa."]
    if examples:
        parts.append("Primeri (ranije potpisani tekstovi; {…} su izostavljeni podaci):\n"
                     + "\n\n".join(f"Primer {i + 1}:\n{e}" for i, e in enumerate(examples)))
    if terms:
        parts.append("Stručni termini za ovaj slučaj: " + "; ".join(terms))
    parts.append(f"Nacrt:\n{draft}\n\nVrati samo prepisan tekst, bez objašnjenja.")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]


def check_answer(text: str, letters: dict[str, str]) -> str | None:
    """Why the model's answer is not shown (None = fine): a digit, Cyrillic, a slot lost, repeated or made up."""
    if re.search(r"\d", text):
        return "Model je napisao brojku."
    if re.search(r"[Ѐ-ӿ]", text):
        return "Model je pisao ćirilicom."
    found = _LETTER_RE.findall(text)
    if sorted(found) != sorted(letters):
        return "Model je izostavio, ponovio ili izmislio podatak iz nacrta."
    if not text.strip():
        return "Model nije vratio tekst."
    return None


def ijekavian_words(text: str) -> list[str]:
    words = re.findall(r"[^\W\d_]+", (text or "").lower())
    return sorted({w for w in words if any(s in w for s in IJEKAVIAN)})


def clean(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^(prepisan tekst|tekst)\s*:\s*", "", t, flags=re.I)
    return t.strip().strip('"„”').strip()


def rewrite(cfg: dict, fld: str, draft_masked: str, examples_masked: list[str], terms: list[str],
            root: Path | None = None, timeout: float = TIMEOUT) -> str:
    """The draft rewritten in the style of the examples, as masked text (slots back in place), ready for
    wording.fill(). Raises ModelError when the model is not there or its answer breaks a rule."""
    draft, letters = to_letters(draft_masked)
    base = endpoint(cfg, root)
    body = {"messages": messages(fld, draft, [example_text(e) for e in examples_masked[:MAX_EXAMPLES]], terms),
            "temperature": 0.2, "max_tokens": 700, "grammar": GRAMMAR, "stream": False}
    data = _post(base + "/v1/chat/completions", body, timeout)
    try:
        text = clean(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as e:
        raise ModelError("Model je vratio neočekivan odgovor.") from e
    why = check_answer(text, letters)
    if why:
        raise ModelError(why + " Prepis nije prikazan; predlog iz statistike ostaje.")
    return _LETTER_RE.sub(lambda m: letters[m.group(1)], text)
