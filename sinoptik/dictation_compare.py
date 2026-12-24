"""Poređenje modela za diktiranje na snimcima patologa (v0.29).

Patolog jednom snimi nekoliko makroskopskih opisa i uz svaki upiše tačan tekst (uzorci u folderu
``diktiranje_uzorci/`` pored programa: ``01.wav`` + ``01.txt``, ...). Svaki preuzeti model prepiše iste snimke,
jedan po jedan (nikada dva modela u isto vreme), a rezultat je:

  - greške po reči (WER): zamenjene, izostavljene i višak reči / broj reči u tačnom tekstu;
  - greške po slovu (CER): isto, ali po slovima (blaže prema „veličina” umesto „veličine”);
  - ponderisane greške: svaka reč tačnog teksta ima težinu (v0.38.3):
      5  brojevi i mere (cm, mm, g, %, x), oznake kaseta (A1), negacije (ne, nije, bez, nema),
         strana i položaj (levo, desno, proksimalni, distalni, ...);
      3  stručne reči (dictation.TERMS i COLON_TERMS);
      1  ostale reči;   0,5  male reči (i, u, na, je, ...);
    ponderisana greška = zbir težina pogrešnih reči / zbir težina svih reči;
  - kritične greške posebno: pogrešan ili izgubljen broj, izgubljena ili dodata negacija, zamenjena strana;
  - vreme prepisa u odnosu na trajanje snimka (1,0 = koliko traje snimak).

Pre poređenja oba teksta se svode na isti oblik: latinica, mala slova, bez interpunkcije, „centimetara” = cm,
„tri koma pet” = 3,5, „×”/„puta” = x. Tako se ne broji kao greška ono što patolog i ne bi ispravljao.
"""
from __future__ import annotations

import re
import time
import wave
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Callable

from . import dictation

SAMPLES_DIR = "diktiranje_uzorci"
IMPORTANT_WEIGHT = 3                   # stručne reči
CRITICAL_WEIGHT = 5                    # brojevi, mere, kasete, negacije, strana/položaj
NORMAL_WEIGHT = 1
FUNCTION_WEIGHT = 0.5                  # male reči
NEGATIONS = {"ne", "nije", "nisu", "nema", "nemaju", "bez", "nisam", "neće", "negativan", "negativna",
             "negativno", "negativni", "negativne", "nijedan", "nijedna", "nijedno", "nikakav", "nikakvih"}
# strana i položaj: osnove reči (levo, levi, leve, ...; proksimalni, proksimalne, proksimalno, ...)
SIDE_STEMS = ("lev", "desn", "proksimal", "distal", "gornj", "donj", "predn", "zadnj", "medijal", "lateral",
              "cirkumferent", "radijal", "bilateral", "obostran", "kranijal", "kaudal", "centraln", "periferi")
FUNCTION_WORDS = {"i", "u", "na", "sa", "s", "od", "do", "je", "se", "su", "a", "da", "za", "po", "iz", "pri",
                  "kao", "ka", "k", "te", "o", "ili", "koji", "koja", "koje", "kojih", "kojim", "što", "uz",
                  "pa", "ali", "jer", "sve", "ga", "ih", "mu", "joj", "oko", "kod", "kroz", "prema", "nad", "pod"}
COLON_TERMS = ("karcinom", "adenokarcinom", "tumor", "polip", "adenom", "mucinozni", "perforacija", "mezokolon",
               "resekciona margina", "limfni čvor", "limfnih čvorova", "ileum", "ileocekalna valvula", "tuš",
               "infiltracija", "stenoza", "invazija", "depoziti", "serozna", "cirkumferentna", "kaseta")
# slovo kasete ispred broja: „A1”, „a jedan” -> „a1" (bez i/u/s/k/o/v/z, to su veznici i predlozi)
CASSETTE_LETTERS = set("abcdefghjlmnprt")

UNITS = {
    "cm": "cm", "centimetar": "cm", "centimetra": "cm", "centimetara": "cm", "centimetre": "cm", "santimetara": "cm",
    "mm": "mm", "milimetar": "mm", "milimetra": "mm", "milimetara": "mm", "milimetre": "mm",
    "g": "g", "gr": "g", "gram": "g", "grama": "g", "grami": "g", "kg": "kg", "kilograma": "kg",
    "ml": "ml", "mililitara": "ml", "%": "%", "posto": "%", "procenat": "%", "procenta": "%", "procenata": "%",
    "x": "x", "×": "x", "puta": "x", "iks": "x",
}
NUMBER_WORDS = {
    "nula": 0, "jedan": 1, "jedna": 1, "jedno": 1, "dva": 2, "dve": 2, "dvije": 2, "tri": 3, "četiri": 4,
    "pet": 5, "šest": 6, "sedam": 7, "osam": 8, "devet": 9, "deset": 10, "jedanaest": 11, "dvanaest": 12,
    "trinaest": 13, "četrnaest": 14, "petnaest": 15, "šesnaest": 16, "sedamnaest": 17, "osamnaest": 18,
    "devetnaest": 19, "dvadeset": 20, "trideset": 30, "četrdeset": 40, "pedeset": 50, "šezdeset": 60,
    "sedamdeset": 70, "osamdeset": 80, "devedeset": 90, "sto": 100, "dvesta": 200, "dvjesta": 200,
    "trista": 300, "četiristo": 400, "petsto": 500, "šeststo": 600, "sedamsto": 700, "osamsto": 800,
    "devetsto": 900, "hiljadu": 1000,
}
DECIMAL_WORDS = {"koma", "zarez", "celih", "cela", "ceo"}
_TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[%×]|[^\W\d_]+", re.UNICODE)


# ---------------------------------------------------------------- normalization
def _join_number_words(words: list[str]) -> list[str]:
    """„dvadeset tri koma pet” -> „23,5”; brojevi zapisani ciframa ostaju."""
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        if w in NUMBER_WORDS:
            val, last = NUMBER_WORDS[w], NUMBER_WORDS[w]
            i += 1
            # trista dvadeset pet = 325: svaka sledeća reč manjeg reda se dodaje (stotine, desetice, jedinice)
            while i < len(words) and words[i] in NUMBER_WORDS:
                nxt = NUMBER_WORDS[words[i]]
                small = 100 if last >= 100 else 10 if last >= 20 and last % 10 == 0 else 0
                if not small or nxt >= small:
                    break
                val, last = val + nxt, nxt
                i += 1
            tok = str(val)
            if i + 1 < len(words) and words[i] in DECIMAL_WORDS and \
                    (words[i + 1] in NUMBER_WORDS or words[i + 1].isdigit()):
                frac = str(NUMBER_WORDS.get(words[i + 1], words[i + 1]))
                tok, i = f"{tok},{frac}", i + 2
            out.append(tok)
            continue
        if re.fullmatch(r"\d+", w) and i + 2 < len(words) and words[i + 1] in DECIMAL_WORDS and \
                (words[i + 2].isdigit() or words[i + 2] in NUMBER_WORDS):
            out.append(f"{w},{NUMBER_WORDS.get(words[i + 2], words[i + 2])}")
            i += 3
            continue
        out.append(w)
        i += 1
    return out


def _join_cassettes(words: list[str]) -> list[str]:
    out: list[str] = []
    for w in words:
        if out and re.fullmatch(r"\d{1,2}", w) and len(out[-1]) == 1 and out[-1] in CASSETTE_LETTERS:
            out[-1] += w
        else:
            out.append(w)
    return out


def normalize(text: str) -> list[str]:
    """Reči za poređenje: latinica (ćirilica se presloveljava), mala slova, bez interpunkcije, jedinice, brojevi i
    kasete u istom obliku. Ijekavski oblici se NE menjaju: patolog bi morao da ih ispravi, pa su greška."""
    t = dictation.transliterate(text).lower().replace("×", " × ")
    t = re.sub(r"(\d)\s*([x×])\s*(?=\d)", r"\1 x ", t)               # 3x2 -> 3 x 2
    t = re.sub(r"(\d)(cm|mm|g|kg|ml|%)\b", r"\1 \2", t)               # 3cm -> 3 cm
    words = [UNITS.get(w, w) for w in _TOKEN.findall(t)]
    words = [w.replace(".", ",") if re.fullmatch(r"\d+\.\d+", w) else w for w in words]
    return _join_cassettes(_join_number_words(words))


def important_words(extra: list[str] | None = None) -> set[str]:
    words: set[str] = set()
    for term in list(dictation.TERMS) + list(COLON_TERMS) + list(extra or []):
        words.update(w for w in normalize(term) if len(w) > 3)
    return words


def is_number(word: str) -> bool:
    return any(c.isdigit() for c in word) or word in set(UNITS.values())


def is_negation(word: str) -> bool:
    return word in NEGATIONS


def is_side(word: str) -> bool:
    return word.startswith(SIDE_STEMS)


def category(word: str, terms: set[str]) -> str:
    """broj | negacija | strana | stručna | mala | obična"""
    if is_number(word):
        return "broj"
    if is_negation(word):
        return "negacija"
    if is_side(word):
        return "strana"
    if word in terms:
        return "stručna"
    if word in FUNCTION_WORDS:
        return "mala"
    return "obična"


WEIGHTS = {"broj": CRITICAL_WEIGHT, "negacija": CRITICAL_WEIGHT, "strana": CRITICAL_WEIGHT,
           "stručna": IMPORTANT_WEIGHT, "obična": NORMAL_WEIGHT, "mala": FUNCTION_WEIGHT}


def weight(word: str, terms: set[str]) -> float:
    return WEIGHTS[category(word, terms)]


def critical_errors(ops: list["Op"]) -> list[str]:
    """Najopasnije greške: pogrešan/izgubljen/višak broja ili mere, izgubljena/dodata negacija, zamenjena strana."""
    out = []
    for op in ops:
        if op.kind == "ok":
            continue
        r, h = op.ref, op.hyp
        if (r and is_number(r)) or (h and is_number(h)):
            what = "broj/mera"
        elif (r and is_negation(r)) or (h and is_negation(h)):
            what = "negacija"
        elif (r and is_side(r)) or (h and is_side(h)):
            what = "strana/položaj"
        else:
            continue
        if op.kind == "sub":
            out.append(f"{what}: {h} umesto {r}")
        elif op.kind == "del":
            out.append(f"{what}: izostavljeno {r}")
        else:
            out.append(f"{what}: višak {h}")
    return out


def char_distance(a: str, b: str) -> int:
    """Levenštajn po slovima (dva reda, dovoljno brzo za opis od ~1000 slova)."""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# ---------------------------------------------------------------- alignment
@dataclass
class Op:
    kind: str            # "ok", "sub", "del" (reč iz tačnog teksta nedostaje), "ins" (višak reči)
    ref: str = ""
    hyp: str = ""


def align(ref: list[str], hyp: list[str]) -> list[Op]:
    """Levenštajn po rečima, sa povratkom (koje reči su zamenjene, izostavljene, viška)."""
    n, m = len(ref), len(hyp)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]), d[i - 1][j] + 1, d[i][j - 1] + 1)
    ops: list[Op] = []
    i, j = n, m
    while i or j:
        if i and j and d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            ops.append(Op("ok" if ref[i - 1] == hyp[j - 1] else "sub", ref[i - 1], hyp[j - 1]))
            i, j = i - 1, j - 1
        elif i and d[i][j] == d[i - 1][j] + 1:
            ops.append(Op("del", ref[i - 1]))
            i -= 1
        else:
            ops.append(Op("ins", hyp=hyp[j - 1]))
            j -= 1
    return ops[::-1]


@dataclass
class Score:
    words: int = 0
    errors: int = 0
    weighted_total: float = 0
    weighted_errors: float = 0
    numbers: int = 0
    number_errors: int = 0
    chars: int = 0
    char_errors: int = 0
    critical: int = 0

    def add(self, other: "Score") -> None:
        for k in vars(self):
            setattr(self, k, getattr(self, k) + getattr(other, k))

    @property
    def wer(self) -> float:
        return self.errors / self.words if self.words else 0.0

    @property
    def weighted(self) -> float:
        return self.weighted_errors / self.weighted_total if self.weighted_total else 0.0

    @property
    def cer(self) -> float:
        return self.char_errors / self.chars if self.chars else 0.0


def score(ops: list[Op], terms: set[str]) -> Score:
    s = Score()
    ref = " ".join(o.ref for o in ops if o.kind != "ins")
    hyp = " ".join(o.hyp for o in ops if o.kind != "del")
    s.chars, s.char_errors = len(ref), char_distance(ref, hyp)
    s.critical = len(critical_errors(ops))
    for op in ops:
        if op.kind != "ins":
            w = weight(op.ref, terms)
            s.words += 1
            s.weighted_total += w
            if is_number(op.ref):
                s.numbers += 1
            if op.kind != "ok":
                s.errors += 1
                s.weighted_errors += w
                s.number_errors += is_number(op.ref)
        else:
            s.errors += 1
            s.weighted_errors += weight(op.hyp, terms)
            s.number_errors += is_number(op.hyp)
    return s


def diff_html(ops: list[Op], t: dict | None = None) -> str:
    """Prepis sa označenim greškama: crveno zamenjeno (zeleno tačno), precrtano izostavljeno, narandžasto višak.
    t: the colour tokens of the look shown (sinoptik/ui/theme.py tokens()); without it the light ones."""
    if t is None:
        from .ui import theme
        t = theme.TOKENS[theme.LIGHT]
    wrong = f"background:{t['diff_wrong_bg']};color:{t['diff_wrong_text']}"
    parts = []
    for op in ops:
        if op.kind == "ok":
            parts.append(escape(op.hyp))
        elif op.kind == "sub":
            parts.append(f'<span style="{wrong}"><b>{escape(op.hyp)}</b></span>'
                         f'<span style="color:{t["diff_right_text"]}"> ({escape(op.ref)})</span>')
        elif op.kind == "del":
            parts.append(f'<span style="color:{t["diff_missing_text"]};text-decoration:line-through">'
                         f'{escape(op.ref)}</span>')
        else:
            parts.append(f'<span style="background:{t["diff_extra_bg"]};color:{t["diff_extra_text"]}">'
                         f'{escape(op.hyp)}</span>')
    return " ".join(parts)


# ---------------------------------------------------------------- samples
@dataclass
class Sample:
    name: str
    wav: Path
    reference: str
    seconds: float


def samples_dir() -> Path:
    from .storage import app_dir
    return app_dir() / SAMPLES_DIR


def save_wav(path: Path, audio) -> None:
    import numpy as np
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(dictation.SAMPLE_RATE)
        w.writeframes(pcm.tobytes())


def load_wav(path: Path):
    """float32, 16 kHz mono (stereo se spaja, druga frekvencija se preračunava)."""
    import numpy as np
    with wave.open(str(path), "rb") as w:
        ch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if width != 2:
        raise ValueError(f"{path.name}: podržan je samo 16-bitni WAV")
    a = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return dictation.resample(a, rate)


AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".wma", ".opus")


def load_audio(path: Path):
    """float32, 16 kHz mono. WAV direktno; mp3, m4a i ostalo preko faster_whisper.decode_audio (PyAV, offline)."""
    if path.suffix.lower() == ".wav":
        try:
            return load_wav(path)
        except (ValueError, wave.Error):
            pass                                             # npr. 24-bitni ili float WAV: dekodira PyAV
    from faster_whisper import decode_audio
    return decode_audio(str(path), sampling_rate=dictation.SAMPLE_RATE)


def wav_seconds(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (OSError, wave.Error, EOFError):
        return 0.0


def list_samples(folder: Path | None = None) -> list[Sample]:
    d = folder or samples_dir()
    out = []
    for wav in sorted(d.glob("*.wav")) if d.is_dir() else []:
        txt = wav.with_suffix(".txt")
        ref = txt.read_text(encoding="utf-8", errors="replace").strip() if txt.is_file() else ""
        out.append(Sample(wav.stem, wav, ref, wav_seconds(wav)))
    return out


def next_name(folder: Path | None = None) -> str:
    d = folder or samples_dir()
    nums = [int(p.stem) for p in d.glob("*.wav") if p.stem.isdigit()] if d.is_dir() else []
    return f"{(max(nums) + 1) if nums else 1:02d}"


def add_sample(audio, reference: str, folder: Path | None = None) -> Sample:
    d = folder or samples_dir()
    name = next_name(d)
    save_wav(d / f"{name}.wav", audio)
    (d / f"{name}.txt").write_text(reference.strip() + "\n", encoding="utf-8")
    return Sample(name, d / f"{name}.wav", reference.strip(), len(audio) / dictation.SAMPLE_RATE)


# ---------------------------------------------------------------- comparison
@dataclass
class SampleResult:
    sample: Sample
    text: str
    seconds: float
    ops: list[Op]
    score: Score


@dataclass
class EngineResult:
    name: str
    device: str = ""
    error: str = ""
    load_seconds: float = 0.0
    samples: list[SampleResult] = field(default_factory=list)

    @property
    def total(self) -> Score:
        s = Score()
        for r in self.samples:
            s.add(r.score)
        return s

    @property
    def speed(self) -> float:
        """Vreme prepisa / trajanje snimaka (manje je brže; 1,0 = koliko traje snimak)."""
        audio = sum(r.sample.seconds for r in self.samples)
        return sum(r.seconds for r in self.samples) / audio if audio else 0.0


def whisper_engine(name: str, root: Path | None = None):
    """Učitava jedan model za konačni prolaz; vraća (prepisivač(audio, prompt) -> tekst, uređaj)."""
    path = dictation.model_path(name, root)
    if not path:
        raise FileNotFoundError(f"model {name} nije u folderu modeli")
    model, device = dictation.load_whisper(path)
    state = {"model": model, "device": device}

    def run(audio, prompt):
        try:
            return dictation.run_whisper(state["model"], audio, True, prompt)
        except Exception:                                    # noqa: BLE001
            if state["device"] != "cuda":
                raise
            state["model"], state["device"] = dictation.load_whisper(path, "cpu")
            return dictation.run_whisper(state["model"], audio, True, prompt)
    return run, device


def prompt_terms(prompt: str) -> set[str]:
    return important_words(prompt.split("Pojmovi:", 1)[-1].split(",") if "Pojmovi:" in prompt else None)


def compare(names: list[str], samples: list[Sample], *, loader: Callable | None = None,
            progress: Callable[[str], None] | None = None, prompt: str | None = None,
            cancelled: Callable[[], bool] | None = None, cache: dict | None = None,
            on_transcript: Callable[[str, Sample, str, float], None] | None = None) -> list[EngineResult]:
    """Svaki model, jedan po jedan, prepiše sve uzorke. Model se oslobađa pre učitavanja sledećeg.

    cache: {(model, uzorak): (tekst, sekundi)} već urađenih prepisa (paketni test se nastavlja posle prekida);
    model se ne učitava ako su svi njegovi prepisi već tu. on_transcript se poziva posle svakog novog prepisa."""
    loader = loader or whisper_engine
    prompt = dictation.load_prompt() if prompt is None else prompt
    terms = prompt_terms(prompt)
    cache = cache if cache is not None else {}
    small = sum(s.seconds for s in samples) < 1800            # do 30 min zvuka čuva se u memoriji
    audio_cache: dict = {}

    def audio_of(s: Sample):
        if s.name in audio_cache:
            return audio_cache[s.name]
        a = load_audio(s.wav)
        s.seconds = len(a) / dictation.SAMPLE_RATE
        if small:
            audio_cache[s.name] = a
        return a
    results = []
    for k, name in enumerate(names, 1):
        if cancelled and cancelled():
            break
        res = EngineResult(name)
        results.append(res)
        say = progress or (lambda _m: None)
        run = None
        if any((name, s.name) not in cache for s in samples):
            say(f"Model {k}/{len(names)}: {name} – učitavanje…")
            t0 = time.monotonic()
            try:
                run, res.device = loader(name)
            except Exception as e:                           # noqa: BLE001
                res.error = f"nije učitan: {e}"
                continue
            res.load_seconds = time.monotonic() - t0
        for i, s in enumerate(samples, 1):
            if cancelled and cancelled():
                break
            if (name, s.name) in cache:
                text, secs = cache[(name, s.name)]
            else:
                say(f"Model {k}/{len(names)}: {name} – uzorak {i}/{len(samples)} ({s.name}, {s.seconds:.0f} s)…")
                try:
                    audio = audio_of(s)
                except Exception as e:                       # noqa: BLE001
                    res.error = f"snimak {s.name} nije pročitan: {e}"
                    continue
                t0 = time.monotonic()
                try:
                    text = run(audio, prompt)
                except Exception as e:                       # noqa: BLE001
                    res.error = f"greška pri prepisu ({s.name}): {e}"
                    break
                secs = time.monotonic() - t0
                cache[(name, s.name)] = (text, secs)
                if on_transcript:
                    on_transcript(name, s, text, secs)
            if not s.seconds:
                s.seconds = wav_seconds(s.wav) if s.wav.suffix.lower() == ".wav" else 0.0
            ops = align(normalize(s.reference), normalize(text))
            res.samples.append(SampleResult(s, text, secs, ops, score(ops, terms)))
        run = None                                           # noqa: F841 (oslobodi model pre sledećeg)
        dictation.free_memory()              # GC1: compare radi u pozadinskoj niti – skuplja nit prozora
    return results


def best(results: list[EngineResult]) -> EngineResult | None:
    ok = [r for r in results if not r.error and r.samples]
    return min(ok, key=lambda r: (r.total.weighted, r.total.wer, r.speed)) if ok else None


def num(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def pct(x: float) -> str:
    return num(x * 100) + " %"


def report(results: list[EngineResult]) -> str:
    """Tekstualni izveštaj (čuva se pored uzoraka)."""
    lines = [f"Poređenje modela za diktiranje – {datetime.now():%d.%m.%Y. %H:%M}", ""]
    win = best(results)
    for r in results:
        t = r.total
        mark = "  <- najbolji" if r is win else ""
        if r.error and not r.samples:
            lines.append(f"{r.name}: {r.error}")
            continue
        lines.append(f"{r.name} ({r.device or '?'}): greške {pct(t.wer)}, po slovu {pct(t.cer)}, "
                     f"ponderisane {pct(t.weighted)}, kritične {t.critical}, "
                     f"pogrešni brojevi/mere {t.number_errors}/{t.numbers}, vreme {num(r.speed)}× trajanja "
                     f"snimka, učitavanje {r.load_seconds:.0f} s{mark}")
        if r.error:
            lines.append(f"  {r.error}")
        for sr in r.samples:
            wrong = [f"{o.hyp or '–'} (tačno: {o.ref or '–'})" for o in sr.ops if o.kind != "ok"]
            lines.append(f"  {sr.sample.name}: {pct(sr.score.wer)}, {num(sr.seconds)} s"
                         + (f"; {', '.join(wrong)}" if wrong else ""))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def save_report(results: list[EngineResult], folder: Path | None = None) -> Path:
    d = folder or samples_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"rezultati_{datetime.now():%Y%m%d_%H%M}.txt"
    p.write_text(report(results), encoding="utf-8")
    return p
