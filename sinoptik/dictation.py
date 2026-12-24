"""Diktiranje (govor u tekst) za "Makroskopski opis" – lokalno, bez interneta (v0.28; izbor modela v0.29).

Whisper preko paketa faster-whisper. Dva velika modela iz foldera ``modeli/`` pored programa:

  modeli/whisper-large-v3-turbo   brzi prikaz teksta dok patolog govori (uživo)
  modeli/whisper-large-v3         konačni, tačniji prolaz kada se mikrofon pusti

Ako postoji samo jedan od njih, koristi se za oba prolaza. Folder se može zadati i promenljivom okruženja
SINOPTIK_MODELI. Zvuk se snima paketom sounddevice (PortAudio). Ništa se ne šalje van računara.

Modul se uvozi i bez faster-whisper / sounddevice / numpy (testovi, računari bez diktiranja);
``status()`` kaže šta nedostaje, a dugme mikrofona je tada isključeno sa objašnjenjem.
"""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SAMPLE_RATE = 16000                    # Whisper radi sa 16 kHz mono
FINAL_MODEL = "whisper-large-v3"
LIVE_MODEL = "whisper-large-v3-turbo"
# Modeli za konačni prolaz među kojima se bira (alat „Poređenje modela za diktiranje”, sinoptik.ini [diktiranje]).
# Svi su veliki (large-v3, ~3 GB) i rade u faster-whisper (format CTranslate2). Tekst uživo uvek daje LIVE_MODEL.
CANDIDATES = {
    FINAL_MODEL: ("Systran/faster-whisper-large-v3",
                  "OpenAI Whisper large-v3, višejezični (podrazumevani)"),
    "whisper-large-v3-sr": ("Sagicc/faster-whisper-large-v3-sr",
                            "large-v3 doučen za srpski: Common Voice 13, Fleurs, Južne vesti"),
    "whisper-large-v3-sr-v2": ("Sagicc/faster-whisper-large-sr-v2",
                               "large-v3 doučen za srpski, v2: Common Voice 16, Fleurs, ParlaSpeech-RS"),
    # v0.38.3: najnoviji srpski i hrvatski turbo; objavljeni su samo u formatu transformers, pa ih
    # preuzmi_model.py pri preuzimanju pretvara u CTranslate2 (potrebni su paketi transformers i torch).
    "whisper-large-v3-sr-cmb": ("Sagicc/whisper-large-v3-sr-cmb",
                                "large-v3 doučen za srpski, najnoviji (~120 h govora)"),
    "whisper-large-v3-turbo-hr": ("GoranS/whisper-large-v3-turbo-hr-parla",
                                  "turbo doučen za hrvatski (sabor); mogući ijekavski oblici"),
}
CONVERT = {"whisper-large-v3-sr-cmb", "whisper-large-v3-turbo-hr"}   # transformers -> CTranslate2 pri preuzimanju
MODEL_REPOS = {**{k: v[0] for k, v in CANDIDATES.items()},
               LIVE_MODEL: "mobiuslabsgmbh/faster-whisper-large-v3-turbo"}
INI_SECTION, INI_KEY = "diktiranje", "model"
LANGUAGE = "sr"
LIVE_INTERVAL = 0.5                    # s između dva prikaza uživo; na slabijem računaru čim prethodni završi
LIVE_MIN_AUDIO = 0.3                   # s novog zvuka pre sledećeg prikaza uživo
LIVE_WINDOW = 15.0                     # s; duži snimak se uživo prepisuje u delovima (kraći prozor = brži prikaz)
MAX_SECONDS = 10 * 60                  # C62 (code review, coordinator 22 Dec 2026): one dictation lasts at most 10 min
IDLE_UNLOAD = 20 * 60                  # s bez diktiranja posle kojih se oba modela izbacuju iz memorije (PR B)
IDLE_CHECK = 60.0                      # s između dve provere da li su modeli dugo neiskorišćeni
WORDLIST_FILE = "diktiranje_recnik.txt"
PROMPT_MAX_CHARS = 600                 # Whisper uzima ~224 tokena prompta; srpska reč je 2–4 tokena

# Početni prompt: rečenice u stilu makroskopskog opisa, latinicom. Whisper nastavlja stil prompta, pa piše
# latinicom, sa interpunkcijom, brojevima i jedinicama, i bolje prepoznaje stručne reči.
BASE_PROMPT = (
    "Makroskopski opis. Preparat fiksiran u 10% puferisanom formalinu, dimenzija 250 × 60 × 40 mm, mase 320 g. "
    "Na preseku se nalazi tumor sivobele boje, čvrste konzistencije, nejasno ograničen, veličine 35 × 20 × 18 mm, "
    "udaljen 12 mm od proksimalne resekcione margine. Serozna površina glatka i sjajna. Margine obeležene tušem. "
    "Izolovano 14 limfnih čvorova. Kasete A1 do A6."
)
TERMS = (
    "mezorektum", "seroza", "mukoza", "submukoza", "muskularis propria", "subseroza", "parenhim", "kapsula",
    "nekroza", "hemoragija", "ulceracija", "polipoidan", "egzofitičan", "infiltrativan", "cistično", "multinodularno",
    "lobulirano", "kolon", "sigmoidni kolon", "rektum", "cekum", "apendiks", "želudac", "jednjak",
    "duodenum", "pankreas", "holecista", "jetra", "slezina", "bubreg", "pijelon", "ureter", "mokraćna bešika",
    "prostata", "semene kesice", "testis", "dojka", "areola", "bradavica", "aksila", "materica", "endometrijum",
    "miometrijum", "grlić", "jajnik", "jajovod", "omentum", "štitasta žlezda", "paraštitasta", "nadbubreg",
    "pluće", "bronh", "pleura", "koža", "potkožno masno tkivo", "fascija", "kost", "hrskavica",
    "klinasta ekscizija", "lumpektomija", "mastektomija", "kolektomija", "gastrektomija", "lobektomija",
    "histerektomija", "adneksektomija", "nefrektomija", "prostatektomija", "tiroidektomija",
)

_CYR = dict(zip("абвгдђежзијклљмнњопрстћуфхцчџшАБВГДЂЕЖЗИЈКЛЉМНЊОПРСТЋУФХЦЧЏШ",
                ["a", "b", "v", "g", "d", "đ", "e", "ž", "z", "i", "j", "k", "l", "lj", "m", "n", "nj", "o", "p",
                 "r", "s", "t", "ć", "u", "f", "h", "c", "č", "dž", "š",
                 "A", "B", "V", "G", "D", "Đ", "E", "Ž", "Z", "I", "J", "K", "L", "Lj", "M", "N", "Nj", "O", "P",
                 "R", "S", "T", "Ć", "U", "F", "H", "C", "Č", "Dž", "Š"]))
_CYR_TABLE = str.maketrans(_CYR)
_UPPER_DIGRAPH = re.compile(r"(Lj|Nj|Dž)(?=[A-ZČĆŽŠĐ])")

# Glasovne komande koje se pretvaraju u znakove (reč sama, između znakova interpunkcije ili razmaka).
COMMANDS = [
    (re.compile(r"\s*\b(novi red|nov red|novi pasus)\b[,.]?\s*", re.I), "\n"),
]


def transliterate(text: str) -> str:
    """Srpska ćirilica -> latinica (Whisper za srpski ponekad piše ćirilicom)."""
    out = text.translate(_CYR_TABLE)
    return _UPPER_DIGRAPH.sub(lambda m: m.group(1).upper(), out)       # "LJUBLJANA", ne "LjUBLJANA"


def clean(text: str) -> str:
    """Latinica, glasovne komande, višak razmaka."""
    t = transliterate(text).strip()
    for rx, rep in COMMANDS:
        t = rx.sub(rep, t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    return t.strip(" ")


def join_text(before: str, new: str) -> str:
    """Razmak između postojećeg teksta i diktiranog, ako treba."""
    if not new:
        return ""
    if before and not before[-1].isspace() and new[0] not in ",.;:!?\n":
        return " " + new
    return new


def model_root() -> Path:
    env = os.environ.get("SINOPTIK_MODELI")
    if env:
        return Path(env)
    from .storage import app_dir
    return app_dir() / "modeli"


def model_path(name: str, root: Path | None = None) -> Path | None:
    p = (root or model_root()) / name
    return p if (p / "model.bin").is_file() and (p / "config.json").is_file() else None


def selected_model() -> str:
    """Konačni model iz sinoptik.ini ([diktiranje] model = ...), inače whisper-large-v3."""
    try:
        from .storage import ini_value
        name = (ini_value(INI_SECTION, INI_KEY) or "").strip()
    except Exception:                                        # noqa: BLE001
        name = ""
    return name or FINAL_MODEL


def select_model(name: str) -> Path:
    """Upisuje izabrani konačni model u sinoptik.ini; važi posle ponovnog pokretanja programa."""
    from .storage import set_ini_value
    return set_ini_value(INI_SECTION, INI_KEY, name)


def installed(root: Path | None = None) -> list[str]:
    """Modeli za konačni prolaz koji postoje u folderu modeli/ (poznati kandidati, osnovni turbo kao drugo
    poređenje i bilo koji drugi Whisper folder)."""
    r = root or model_root()
    names = [n for n in CANDIDATES if model_path(n, r)]
    if model_path(LIVE_MODEL, r):
        names.append(LIVE_MODEL)
    if r.is_dir():
        names += sorted(p.name for p in r.iterdir()
                        if p.name not in names and not p.name.startswith(("_", ".")) and model_path(p.name, r))
    return names


def models(root: Path | None = None, final_name: str | None = None) -> tuple[Path | None, Path | None]:
    """(model uživo, konačni model); ako postoji samo jedan, koristi se za oba.

    Konačni: zadati, inače izabrani u sinoptik.ini, inače whisper-large-v3 (ako izabrani nije preuzet)."""
    final = model_path(final_name or selected_model(), root) or model_path(FINAL_MODEL, root)
    live = model_path(LIVE_MODEL, root)
    return (live or final, final or live)


# v0.51: the signed-in user's learned words and corrections (dictation_learn.user_context), set at sign-in
USER = None


def set_user_context(ctx) -> None:
    global USER
    USER = ctx


def apply_user_fixes(text: str) -> str:
    return apply_user_fixes_detailed(text)[0]


def apply_user_fixes_detailed(text: str) -> tuple[str, list[dict]]:
    """(text, corrections applied) – C59: the bar shows the applied corrections and can undo each one."""
    if USER is None or not getattr(USER, "fixes", None):
        return text, []
    from .dictation_learn import apply_fixes_detailed
    return apply_fixes_detailed(text, list(USER.fixes))


def no_internet() -> None:
    """DA2: the model libraries never reach the internet from the program (models are local folders); a
    download script sets nothing of this and runs in its own process."""
    for k in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
        os.environ[k] = "1"


def load_prompt(extra_file: Path | None = None) -> str:
    """Osnovni prompt + stručne reči + naučene reči korisnika (v0.51) + reči iz diktiranje_recnik.txt (jedna ili
    više po redu, # komentar). Reči na kraju liste imaju prednost kad se prompt skraćuje."""
    words = list(TERMS) + list(reversed(getattr(USER, "terms", ()) or ()))
    f = extra_file
    if f is None:
        try:
            from .storage import app_dir
            f = app_dir() / WORDLIST_FILE
        except Exception:                                    # noqa: BLE001
            f = None
    if f and f.is_file():
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.split("#", 1)[0].strip()
            words += [w.strip() for w in re.split(r"[,;]", line) if w.strip()]
    seen, user = set(), []
    for w in reversed(words):            # reči korisnika (na kraju liste) imaju prednost kad se skraćuje
        k = w.lower()
        if k not in seen:
            seen.add(k)
            user.append(w)
    tail = ""
    for w in user:
        cand = (w + ", " + tail) if tail else w
        if len(BASE_PROMPT) + 11 + len(cand) > PROMPT_MAX_CHARS:
            break
        tail = cand
    return f"{BASE_PROMPT} Pojmovi: {tail}." if tail else BASE_PROMPT


@dataclass
class Status:
    ok: bool
    message: str


def status(root: Path | None = None) -> Status:
    missing = []
    for mod in ("numpy", "faster_whisper", "sounddevice"):
        try:
            __import__(mod)
        except Exception as e:                               # noqa: BLE001 (npr. OSError: nema PortAudio)
            missing.append(f"{mod} ({type(e).__name__})")
    if missing:
        return Status(False, "Diktiranje nije instalirano: nedostaje " + ", ".join(missing) + ".")
    live, final = models(root)
    if not final:
        r = root or model_root()
        return Status(False, f"Nema Whisper modela u folderu {r}. Pokrenite „Preuzmi model za diktiranje.bat” "
                             "(jednom, potreban je internet) ili kopirajte folder modeli sa drugog računara.")
    try:
        import sounddevice as sd
        sd.query_devices(kind="input")
    except Exception:                                        # noqa: BLE001
        return Status(False, "Nije pronađen mikrofon (ulazni zvučni uređaj).")
    note = "" if live != final else " (jedan model za uživo i konačni prolaz)"
    chosen = selected_model()
    if chosen != final.name:
        note += f"; izabrani model {chosen} nije u folderu modeli, koristi se {final.name}"
    return Status(True, f"Diktiranje: {final.name}{note}.")


# ---------------------------------------------------------------- models
def cuda_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:                                        # noqa: BLE001
        return False


def cpu_threads(live: bool = False) -> int:
    """Niti procesora za jedan model: konačni prolaz sva jezgra osim jednog; prikaz uživo (PR B) pola jezgara,
    jer se ponavlja svakih pola sekunde dok patolog govori i inače drži procesor skoro na 100 %."""
    cores = os.cpu_count() or 4
    return max(1, cores // 2) if live else max(1, cores - 1)


def load_whisper(path: Path, device: str | None = None, threads: int | None = None):
    """(WhisperModel, uređaj). Grafička kartica: int8_float16 (~1,5 GB za large-v3 umesto ~3 GB; radi i na
    slabijim karticama); ako ne uspe (memorija, CUDA biblioteke) ili kartice nema: procesor, int8."""
    no_internet()                                            # DA2
    from faster_whisper import WhisperModel
    threads = threads or cpu_threads()
    if device in (None, "cuda") and cuda_available():
        try:
            return WhisperModel(str(path), device="cuda", compute_type="int8_float16", cpu_threads=threads), "cuda"
        except Exception:                                    # noqa: BLE001
            if device == "cuda":
                raise
    return WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=threads), "cpu"


def free_memory() -> None:
    """A full collection after a model was let go (GC1, code review of v0.157.0). In the program with a window the
    collector must never run in a background thread – it could destroy Qt objects of the window's thread there – so
    the window's thread is asked to collect (ui/collector, which the program installs); without a window (command
    line, tests) the collection is made in place."""
    import sys
    col = sys.modules.get("sinoptik.ui.collector")       # imported only by the program with a window
    if col is not None and col.collect_on_window_thread():
        return
    import gc
    gc.collect()


class Models:
    """Učitani modeli (jednom po programu, u pozadini). Na grafičkoj kartici (CUDA) int8_float16, inače int8 na procesoru.

    PR B (6 Dec 2026): modeli se učitavaju tek kad patolog uđe u polje sa diktiranjem ili pritisne „Diktiraj”
    (start()), ne kad se otvori obrazac, i izbacuju se iz memorije posle IDLE_UNLOAD sekundi bez diktiranja
    (unload_if_idle); sledeće diktiranje ih učita ponovo, a snimanje za to vreme teče (Session čeka ready)."""

    def __init__(self, root: Path | None = None, final_name: str | None = None, clock=time.monotonic,
                 idle_unload: float | None = None):
        self.root, self.final_name = root, final_name
        self.live = self.final = None
        self.error: str | None = None
        self.ready = threading.Event()
        self._lock = threading.Lock()                        # jedan prepis u isto vreme (CPU)
        self._started = False
        self.device = ""
        self.user_final: Path | None = None     # v0.51: the signed-in user's own model (dictation_models.sync)
        self.final_label = ""
        self._live_path: Path | None = None
        self.clock = clock
        self.idle_unload = IDLE_UNLOAD if idle_unload is None else idle_unload
        self.last_used = clock()
        self.sessions = 0                       # diktiranja u toku (snimanje ili konačni prolaz)
        self._watch: threading.Thread | None = None

    def use_user_model(self, path: Path | None, label: str = "") -> None:
        """Final pass on the user's own model (None: the base model); reloads in the background if it changed."""
        path = Path(path) if path else None
        if path == self.user_final and self._started:
            return
        self.user_final, self.final_label = path, label
        if self._started:
            with self._lock:
                self.ready.clear()
                self._started = False
                self.final = None
            self.start()

    def final_path(self) -> Path | None:
        live_p, final_p = models(self.root, self.final_name)
        if self.user_final is not None and (self.user_final / "model.bin").is_file():
            return self.user_final
        return final_p

    def touch(self) -> None:
        self.last_used = self.clock()

    @property
    def loaded(self) -> bool:
        return self.final is not None or self.live is not None

    def start(self) -> None:
        self.touch()
        if not self._started:
            self._started = True
            threading.Thread(target=self._load, name="whisper-load", daemon=True).start()
            if self.idle_unload and (self._watch is None or not self._watch.is_alive()):
                self._watch = threading.Thread(target=self._watch_idle, name="whisper-idle", daemon=True)
                self._watch.start()

    def session_started(self) -> None:
        self.sessions += 1
        self.touch()

    def session_ended(self) -> None:
        self.sessions = max(0, self.sessions - 1)
        self.touch()

    def unload_if_idle(self, now: float | None = None) -> bool:
        """Both models out of memory when nobody dictated for idle_unload seconds. True when it unloaded. Never
        while a model is loading, a dictation is running or a transcription holds the lock."""
        now = self.clock() if now is None else now
        if not self._started or not self.ready.is_set() or self.sessions or not self.idle_unload:
            return False
        if now - self.last_used < self.idle_unload:
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self.sessions or self.clock() - self.last_used < self.idle_unload:
                return False
            self.final = self.live = None
            self._live_path = None
            self.ready.clear()
            self._started = False
        finally:
            self._lock.release()
        free_memory()                         # not here when this is the worker thread „whisper-idle” (GC1)
        return True

    def _watch_idle(self) -> None:
        while self._started:
            time.sleep(min(IDLE_CHECK, max(1.0, self.idle_unload / 4)))
            if self.unload_if_idle():
                return

    def _load(self) -> None:
        try:
            live_p, _base = models(self.root, self.final_name)
            final_p = self.final_path()
            if not final_p:
                raise RuntimeError("nema modela")
            self.error = None
            keep_live = self.live is not None and self._live_path == live_p and live_p != final_p
            if not keep_live:
                self.live = None
            self.final, self.device = load_whisper(final_p)
            try:
                if not keep_live:
                    self.live = self.final if live_p == final_p else \
                        load_whisper(live_p, self.device, cpu_threads(live=True))[0]
                    self._live_path = live_p
            except Exception:                                # noqa: BLE001 (oba ne staju na karticu)
                self._load_cpu()
        except Exception as e:                               # noqa: BLE001
            self.error = f"Model za diktiranje nije učitan: {e}"
        finally:
            self.ready.set()

    def transcribe(self, audio, final: bool, prompt: str) -> str:
        self.touch()
        with self._lock:
            try:
                return self._transcribe(audio, final, prompt)
            except Exception:                                # noqa: BLE001
                if self.device != "cuda":
                    raise
                # Kartica bez potrebnih CUDA biblioteka (cuBLAS/cuDNN) ili bez dovoljno memorije: prelazak na procesor.
                self._load_cpu()
                return self._transcribe(audio, final, prompt)

    def _load_cpu(self) -> None:
        live_p, _base = models(self.root, self.final_name)
        final_p = self.final_path()
        self.final = self.live = None
        self._live_path = live_p
        self.final, _ = load_whisper(final_p, "cpu")
        self.live = self.final if live_p == final_p else load_whisper(live_p, "cpu", cpu_threads(live=True))[0]
        self.device = "cpu"

    def _transcribe(self, audio, final: bool, prompt: str) -> str:
        return run_whisper(self.final if final else self.live, audio, final, prompt)

    def transcribe_segments(self, audio, prompt: str) -> tuple[str, list]:
        """Final pass with the segments and their times (v0.51: what the learning stores)."""
        self.touch()
        with self._lock:
            try:
                return run_whisper_segments(self.final, audio, prompt)
            except Exception:                                # noqa: BLE001
                if self.device != "cuda":
                    raise
                self._load_cpu()
                return run_whisper_segments(self.final, audio, prompt)

    def model_label(self) -> str:
        p = self.final_path()
        return self.final_label or (p.name if p else "")


def _whisper(model, audio, final: bool, prompt: str, timestamps: bool):
    segs, _info = model.transcribe(
        audio, language=LANGUAGE, initial_prompt=prompt, task="transcribe",
        beam_size=5 if final else 1, best_of=5 if final else 1, temperature=(0.0, 0.2, 0.4) if final else 0.0,
        vad_filter=final, condition_on_previous_text=final, without_timestamps=not timestamps)
    return segs


def run_whisper(model, audio, final: bool, prompt: str) -> str:
    """Jedan prepis. Konačni: beam 5, VAD, nastavak konteksta; uživo: brzo (beam 1)."""
    segs = _whisper(model, audio, final, prompt, False)
    return clean(" ".join(s.text.strip() for s in segs))          # prepis se dešava ovde (generator)


def run_whisper_segments(model, audio, prompt: str) -> tuple[str, list]:
    """Konačni prepis sa delovima i njihovim vremenima: (tekst, [[početak, kraj, tekst], ...])."""
    out = [[float(s.start), float(s.end), clean(s.text.strip())] for s in _whisper(model, audio, True, prompt, True)]
    out = [o for o in out if o[2]]
    return clean(" ".join(o[2] for o in out)), out


_MODELS: Models | None = None


def shared_models() -> Models:
    global _MODELS
    if _MODELS is None:
        _MODELS = Models()
    return _MODELS


# ---------------------------------------------------------------- session
def resample(chunk, rate: int):
    import numpy as np
    if rate == SAMPLE_RATE or len(chunk) == 0:
        return chunk.astype("float32")
    n = int(round(len(chunk) * SAMPLE_RATE / rate))
    x = np.linspace(0, len(chunk) - 1, n)
    return np.interp(x, np.arange(len(chunk)), chunk).astype("float32")


def open_input(callback):
    """(sounddevice.InputStream, frekvencija): mono float32, 16 kHz ako ga mikrofon podržava."""
    import sounddevice as sd
    dev = sd.query_devices(kind="input")
    rate = int(dev.get("default_samplerate") or SAMPLE_RATE)
    try:
        sd.check_input_settings(samplerate=SAMPLE_RATE, channels=1, dtype="float32")
        rate = SAMPLE_RATE
    except Exception:                                        # noqa: BLE001 (uređaj ne podržava 16 kHz)
        pass
    return sd.InputStream(samplerate=rate, channels=1, dtype="float32", callback=callback), rate


class Recorder:
    """Samo snimanje (uzorci za poređenje modela), bez prepisa."""

    def __init__(self, stream_factory=None):
        self._chunks: list = []
        self._lock = threading.Lock()
        self._stream, self._rate, self._factory = None, SAMPLE_RATE, stream_factory

    def _callback(self, indata, frames, t, st):
        ch = resample(indata[:, 0].copy(), self._rate)
        with self._lock:
            self._chunks.append(ch)

    def start(self) -> None:
        self._chunks = []
        if self._factory:
            self._stream = self._factory(self._callback)
        else:
            self._stream, self._rate = open_input(self._callback)
        self._stream.start()

    def stop(self):
        import numpy as np
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:                                    # noqa: BLE001
            pass
        with self._lock:
            return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype="float32")


class Session:
    """Jedno diktiranje: snimanje, prikaz uživo i konačni prolaz.

    on_live(text)   – tekst do sada (zove se iz pozadinske niti)
    on_final(text)  – konačni tekst posle stop()
    on_error(msg)
    """

    def __init__(self, models: Models, on_live: Callable[[str], None], on_final: Callable[[str], None],
                 on_error: Callable[[str], None], prompt: str | None = None, stream_factory=None):
        self.models, self.on_live, self.on_final, self.on_error = models, on_live, on_final, on_error
        self.prompt = prompt if prompt is not None else load_prompt()
        self._chunks: list = []
        self._samples = 0
        self._lock = threading.Lock()
        self._recording = threading.Event()
        self._stream = None
        self._stream_factory = stream_factory
        self._rate = SAMPLE_RATE
        self._committed = ""                 # tekst uživo iz prethodnih prozora
        self._window_start = 0               # broj uzoraka na početku trenutnog prozora uživo
        self.raw_text = ""                   # v0.51: Whisper's final text before the learned corrections
        self.applied_fixes: list = []        # C59: the learned corrections the final text got (shown, undoable)
        self.max_seconds = MAX_SECONDS       # C62/DA2: audio beyond this is not kept (the bar stops at it)
        self.too_long = False
        self.segments: list = []
        self.final_audio = None
        self._counted = False                # PR B: Models.sessions holds the models in memory while this runs

    # audio
    def _callback(self, indata, frames, t, st):            # nit PortAudio-a
        if self._recording.is_set():
            ch = resample(indata[:, 0].copy(), self._rate)
            with self._lock:
                room = int(self.max_seconds * SAMPLE_RATE) - self._samples
                if room <= 0:
                    self.too_long = True             # the bar sees it and ends the dictation
                    return
                ch = ch[:room]
                self._chunks.append(ch)
                self._samples += len(ch)

    def audio(self):
        import numpy as np
        with self._lock:
            return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype="float32")

    def _begin(self) -> None:
        if hasattr(self.models, "start"):    # PR B: models load on the first dictation; recording starts at once
            self.models.start()
        if hasattr(self.models, "session_started"):
            self.models.session_started()
            self._counted = True

    def _end(self) -> None:
        if self._counted:
            self._counted = False
            self.models.session_ended()

    def start(self) -> None:
        self._begin()
        try:
            self._start_stream()
        except Exception:
            self._end()
            raise
        threading.Thread(target=self._live_loop, name="whisper-live", daemon=True).start()

    def _start_stream(self) -> None:
        if self._stream_factory:
            self._stream = self._stream_factory(self._callback)
        else:
            self._stream, self._rate = open_input(self._callback)
        self._recording.set()
        self._stream.start()

    def stop(self) -> None:
        """Kraj snimanja; konačni prolaz u pozadini, rezultat preko on_final."""
        self._recording.clear()
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        except Exception:                                    # noqa: BLE001
            pass
        threading.Thread(target=self._final, name="whisper-final", daemon=True).start()

    def cancel(self) -> None:
        """Prekid bez konačnog prolaza (greška)."""
        self._recording.clear()
        self._end()
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        except Exception:                                    # noqa: BLE001
            pass

    # transcription
    def _live_loop(self) -> None:
        self.models.ready.wait()
        done = 0
        last = time.monotonic()
        while self._recording.is_set():
            time.sleep(max(0.05, LIVE_INTERVAL - (time.monotonic() - last)))   # prepis koji traje duže = odmah sledeći
            last = time.monotonic()
            audio = self.audio()
            if not self._recording.is_set() or self.models.error:
                break
            if (len(audio) - done) < LIVE_MIN_AUDIO * SAMPLE_RATE:
                continue
            done = len(audio)
            window = audio[self._window_start:]
            try:
                text = self.models.transcribe(window, final=False, prompt=self.prompt)
            except Exception as e:                           # noqa: BLE001
                self.on_error(f"Greška pri prepisu: {e}")
                return
            if not self._recording.is_set():
                break
            text = apply_user_fixes(text)
            full = (self._committed + join_text(self._committed, text)) if text else self._committed
            self.on_live(full)
            if len(window) > LIVE_WINDOW * SAMPLE_RATE:      # zaključaj prozor, sledeći kreće od kraja
                self._committed, self._window_start = full, len(audio)

    def _final(self) -> None:
        try:
            self._final_pass()
        finally:
            self._end()

    def _final_pass(self) -> None:
        self.models.ready.wait()
        if self.models.error:
            self.on_error(self.models.error)
            return
        audio = self.audio()
        if len(audio) < 0.3 * SAMPLE_RATE:
            self.on_final("")
            return
        self.final_audio = audio
        try:
            if hasattr(self.models, "transcribe_segments"):
                self.raw_text, self.segments = self.models.transcribe_segments(audio, prompt=self.prompt)
            else:                                            # a stand-in in the tests
                self.raw_text = self.models.transcribe(audio, final=True, prompt=self.prompt)
                self.segments = []
            text, self.applied_fixes = apply_user_fixes_detailed(self.raw_text)
            self.on_final(text)
        except Exception as e:                               # noqa: BLE001
            self.on_error(f"Greška pri prepisu: {e}")


# ---------------------------------------------------------------- playback (v0.51, „Reprodukuj”)
_PLAY = {"until": 0.0}


def play(audio, rate: int = SAMPLE_RATE) -> float:
    """Plays the audio on the default output device (no waiting); returns its length in seconds."""
    import sounddevice as sd
    sd.stop()
    sd.play(audio, rate)
    secs = len(audio) / rate
    _PLAY["until"] = time.monotonic() + secs
    return secs


def stop_playback() -> None:
    try:
        import sounddevice as sd
        sd.stop()
    except Exception:                                        # noqa: BLE001
        pass
    _PLAY["until"] = 0.0


def playing() -> bool:
    return time.monotonic() < _PLAY["until"]
