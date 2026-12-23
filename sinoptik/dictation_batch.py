"""Paketni test diktiranja (v0.38.3): više čitača, mnogo opisa, jedan Excel sa rezultatima.

Folder testa:

    Test diktiranja/
        Description1.txt ... DescriptionN.txt      tačan tekst opisa (UTF-8)
        Reader1/Audio1.wav ... AudioN.m4a          snimci prvog čitača (wav, mp3, m4a, ...)
        Reader2/Audio1.mp3 ...                     isti opisi, drugi glas (podfolder = jedan čitač)
        Audio1.wav ...                             (može i bez podfoldera, ako je čitač jedan)

Opis i snimak se spajaju po broju (Description7 = Audio7). Velika/mala slova u imenima nisu bitna; prihvata
se i Opis7.txt / Snimak7.wav. Svaki izabrani model, jedan po jedan (nikad dva u memoriji), prepiše sve snimke.

Rezultat: ``rezultati_diktiranja_<datum>.xlsx`` u folderu testa, sa listovima Sažetak (po modelu), Po čitaču,
Po opisu, Snimci (svaki snimak i model: prepis, WER, CER, ponderisano, kritične greške, vreme),
Kritične greške i Težine. Gotovi prepisi se čuvaju u ``prepisi.jsonl``; ako se test prekine ili se doda
novi model, sledeće pokretanje nastavlja i ne prepisuje ponovo ono što je već urađeno.

Pokretanje bez programa (komandna linija, prenosiva verzija):

    python\\python.exe -m sinoptik.dictation_batch "D:\\Test diktiranja"
    python\\python.exe -m sinoptik.dictation_batch "D:\\Test diktiranja" --modeli whisper-large-v3,whisper-large-v3-sr
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import dictation
from . import dictation_compare as dc
from . import xlsx_out

CACHE_FILE = "prepisi.jsonl"
_TEXT = re.compile(r"(?:description|opis)\s*[_-]?\s*(\d+)$", re.I)
_AUDIO = re.compile(r"(?:audio|snimak)\s*[_-]?\s*(\d+)$", re.I)
ROOT_READER = "Čitač"                  # snimci direktno u folderu testa (bez podfoldera)


@dataclass
class Clip(dc.Sample):
    reader: str = ""
    number: int = 0
    size: int = 0                      # bajtova; promenjen snimak se ponovo prepisuje


@dataclass
class Scan:
    clips: list[Clip]
    readers: list[str]
    descriptions: dict[int, str]
    warnings: list[str]
    folder: Path | None = None


def _number(path: Path, pattern: re.Pattern) -> int | None:
    m = pattern.fullmatch(path.stem.strip())
    return int(m.group(1)) if m else None


def _reader_key(name: str):
    m = re.search(r"(\d+)$", name)
    return (0, int(m.group(1)), name) if m else (1, 0, name.lower())


def scan(folder: Path) -> Scan:
    folder = Path(folder)
    texts: dict[int, str] = {}
    warnings: list[str] = []
    for p in sorted(folder.iterdir()):
        if not p.is_file() or p.suffix.lower() != ".txt":
            continue
        n = _number(p, _TEXT)
        if n is not None:
            texts[n] = p.read_text(encoding="utf-8-sig", errors="replace").strip()
            if not texts[n]:
                warnings.append(f"{p.name} je prazan")
    dirs = [(ROOT_READER, folder)] + [(d.name, d) for d in sorted(folder.iterdir(), key=lambda d: _reader_key(d.name))
                                      if d.is_dir() and not d.name.startswith((".", "_"))]
    clips: list[Clip] = []
    readers: list[str] = []
    for reader, d in dirs:
        found: dict[int, Path] = {}
        for p in sorted(d.iterdir()):
            if not p.is_file() or p.suffix.lower() not in dc.AUDIO_EXTS:
                continue
            n = _number(p, _AUDIO)
            if n is None:
                continue
            if n in found:
                warnings.append(f"{reader}: dva snimka za opis {n} ({found[n].name}, {p.name}); koristi se prvi")
                continue
            found[n] = p
        if not found:
            continue
        readers.append(reader)
        for n in sorted(found):
            p = found[n]
            if not texts.get(n):
                warnings.append(f"{reader}/{p.name}: nema teksta Description{n}.txt, preskočeno")
                continue
            secs = dc.wav_seconds(p) if p.suffix.lower() == ".wav" else 0.0
            clips.append(Clip(f"{reader}/{p.stem}", p, texts[n], secs, reader=reader, number=n,
                              size=p.stat().st_size))
        missing = sorted(set(texts) - set(found))
        if missing:
            warnings.append(f"{reader}: nema snimka za opise {', '.join(map(str, missing))}")
    if not texts:
        warnings.append("nema fajlova Description1.txt, Description2.txt, ...")
    return Scan(clips, readers, texts, warnings, folder)


# ---------------------------------------------------------------- nastavak posle prekida
def load_cache(folder: Path, clips: list[Clip]) -> dict:
    """{(model, snimak): (tekst, s)} iz prepisi.jsonl, samo za snimke koji se nisu promenili."""
    sizes = {c.name: c.size for c in clips}
    out: dict = {}
    p = Path(folder) / CACHE_FILE
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if sizes.get(r.get("snimak")) == r.get("velicina") and r.get("model"):
            out[(r["model"], r["snimak"])] = (r.get("tekst", ""), float(r.get("sekundi", 0)))
    return out


def cache_writer(folder: Path) -> Callable:
    p = Path(folder) / CACHE_FILE

    def write(model: str, clip: Clip, text: str, secs: float) -> None:
        rec = {"model": model, "snimak": clip.name, "velicina": getattr(clip, "size", 0), "tekst": text,
               "sekundi": round(secs, 2), "vreme": f"{datetime.now():%Y-%m-%d %H:%M}"}
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return write


def run(folder: Path, names: list[str], *, loader: Callable | None = None, progress: Callable | None = None,
        cancelled: Callable | None = None, prompt: str | None = None, resume: bool = True):
    """Skenira folder, prepiše sve snimke svim modelima (nastavlja gde je stao) i vraća (scan, rezultati)."""
    sc = scan(folder)
    cache = load_cache(folder, sc.clips) if resume else {}
    res = dc.compare(names, sc.clips, loader=loader, progress=progress, cancelled=cancelled, prompt=prompt,
                     cache=cache, on_transcript=cache_writer(folder))
    return sc, res


# ---------------------------------------------------------------- zbirovi
def _sum(results) -> tuple[dc.Score, float, float]:
    s, t, a = dc.Score(), 0.0, 0.0
    for r in results:
        s.add(r.score)
        t += r.seconds
        a += r.sample.seconds
    return s, t, a


def group(res: dc.EngineResult, key: Callable) -> dict:
    out: dict = {}
    for r in res.samples:
        out.setdefault(key(r.sample), []).append(r)
    return out


def summary_rows(results: list[dc.EngineResult]) -> list[list]:
    rows = []
    win = dc.best(results)
    for r in results:
        s, t, a = _sum(r.samples)
        rows.append([r.name + (" ★" if r is win else ""), len(r.samples), _p(s.wer), _p(s.cer), _p(s.weighted),
                     s.critical, f"{s.number_errors}/{s.numbers}", round(t / 60, 1),
                     round(t / a, 2) if a else None, round(r.load_seconds), r.device, r.error])
    return rows


def _p(x: float) -> float:
    return round(x * 100, 1)


# ---------------------------------------------------------------- Excel
def save_excel(sc: Scan, results: list[dc.EngineResult], path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDEBF7")

    def sheet(ws, header, rows, widths=None, wrap=()):
        xlsx_out.append(ws, header)
        for c in ws[1]:
            c.font, c.fill = bold, head_fill
        for row in rows:
            xlsx_out.append(ws, row)
        ws.freeze_panes = "A2"
        for i, w in enumerate(widths or [], 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for col in wrap:
            for c in ws[get_column_letter(col)][1:]:
                c.alignment = Alignment(wrap_text=True, vertical="top")

    ws = wb.active
    ws.title = "Sažetak"
    sheet(ws, ["Model", "Snimaka", "WER %", "CER %", "Ponderisano %", "Kritične greške", "Pogrešni brojevi/mere",
               "Vreme prepisa (min)", "Vreme / trajanje", "Učitavanje (s)", "Uređaj", "Greška"],
          summary_rows(results), [34, 9, 8, 8, 13, 14, 18, 16, 14, 13, 8, 40])
    xlsx_out.append(ws)
    xlsx_out.append(ws, [f"Folder: {sc.folder or ''}",
                         f"Čitača: {len(sc.readers)}", f"Opisa: {len(sc.descriptions)}",
                         f"{datetime.now():%d.%m.%Y. %H:%M}"])
    xlsx_out.append(ws, ["Manje je bolje u svim kolonama. ★ = najmanja ponderisana greška. "
                         "Vreme / trajanje 1,0 = prepis traje koliko i snimak."])

    by_reader = []
    for r in results:
        for reader, rs in sorted(group(r, lambda s: s.reader).items(), key=lambda kv: _reader_key(kv[0])):
            s, t, a = _sum(rs)
            by_reader.append([r.name, reader, len(rs), _p(s.wer), _p(s.cer), _p(s.weighted), s.critical,
                              round(t / a, 2) if a else None])
    sheet(wb.create_sheet("Po čitaču"), ["Model", "Čitač", "Snimaka", "WER %", "CER %", "Ponderisano %",
                                         "Kritične greške", "Vreme / trajanje"], by_reader, [34, 14, 9, 8, 8, 13, 14, 14])

    by_text = []
    for r in results:
        for n, rs in sorted(group(r, lambda s: s.number).items()):
            s, _t, _a = _sum(rs)
            by_text.append([r.name, f"Description{n}", len(rs), _p(s.wer), _p(s.cer), _p(s.weighted), s.critical])
    sheet(wb.create_sheet("Po opisu"), ["Model", "Opis", "Čitača", "WER %", "CER %", "Ponderisano %",
                                        "Kritične greške"], by_text, [34, 16, 8, 8, 8, 13, 14])

    clips, crit = [], []
    for r in results:
        for sr in r.samples:
            c = dc.critical_errors(sr.ops)
            wrong = "; ".join(f"{o.hyp or '–'} (tačno: {o.ref or '–'})" for o in sr.ops if o.kind != "ok")
            clips.append([r.name, sr.sample.reader, sr.sample.number, _p(sr.score.wer), _p(sr.score.cer),
                          _p(sr.score.weighted), len(c), round(sr.sample.seconds, 1), round(sr.seconds, 1),
                          sr.text, wrong, sr.sample.reference])
            crit += [[r.name, sr.sample.reader, sr.sample.number, e] for e in c]
    sheet(wb.create_sheet("Snimci"), ["Model", "Čitač", "Opis", "WER %", "CER %", "Ponderisano %", "Kritične",
                                      "Snimak (s)", "Prepis (s)", "Prepis", "Greške", "Tačan tekst"],
          clips, [30, 12, 6, 8, 8, 13, 9, 10, 10, 70, 50, 70], wrap=(10, 11, 12))
    sheet(wb.create_sheet("Kritične greške"), ["Model", "Čitač", "Opis", "Greška"], crit, [34, 14, 6, 60])

    w = [["broj/mera", dc.CRITICAL_WEIGHT, "brojevi, mere (cm, mm, g, kg, ml, %, x), oznake kaseta (A1, B12)"],
         ["negacija", dc.CRITICAL_WEIGHT, ", ".join(sorted(dc.NEGATIONS))],
         ["strana/položaj", dc.CRITICAL_WEIGHT, "reči koje počinju sa: " + ", ".join(dc.SIDE_STEMS)],
         ["stručna reč", dc.IMPORTANT_WEIGHT, "reči iz rečnika za diktiranje i: " + ", ".join(dc.COLON_TERMS)],
         ["obična reč", dc.NORMAL_WEIGHT, "sve ostale reči"],
         ["mala reč", dc.FUNCTION_WEIGHT, ", ".join(sorted(dc.FUNCTION_WORDS))],
         [], ["WER", "", "(zamenjene + izostavljene + višak reči) / broj reči tačnog teksta"],
         ["CER", "", "isto, ali po slovima"],
         ["Ponderisano", "", "zbir težina pogrešnih reči / zbir težina svih reči tačnog teksta "
          "(višak reč se računa po svojoj težini)"],
         ["Kritične", "", "pogrešan, izostavljen ili višak broj/mera; izgubljena ili dodata negacija; "
          "pogrešna strana/položaj"],
         ["Pre poređenja", "", "oba teksta: latinica (ćirilica se presloveljava), mala slova, bez interpunkcije, "
          "„tri koma pet” = 3,5, „centimetara” = cm, „A jedan” = A1; ijekavski oblici (lijevo) su greška"]]
    sheet(wb.create_sheet("Težine"), ["Vrsta reči", "Težina", "Koje reči"], w, [16, 8, 110], wrap=(3,))
    if sc.warnings:
        sheet(wb.create_sheet("Upozorenja"), ["Upozorenje"], [[x] for x in sc.warnings], [100])
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    xlsx_out.save(wb, path)
    return path


def default_output(folder: Path) -> Path:
    return Path(folder) / f"rezultati_diktiranja_{datetime.now():%Y%m%d_%H%M}.xlsx"


# ---------------------------------------------------------------- komandna linija
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sinoptik.dictation_batch",
                                 description="Paketni test modela za diktiranje (Description/Audio, ReaderN).")
    ap.add_argument("folder", type=Path)
    ap.add_argument("--modeli", help="zarezom odvojeni modeli iz foldera modeli (podrazumevano: svi preuzeti)")
    ap.add_argument("--modeli-folder", type=Path, help="folder sa modelima (podrazumevano: modeli/ pored programa)")
    ap.add_argument("--izlaz", type=Path, help="Excel fajl (podrazumevano u folderu testa)")
    ap.add_argument("--iz-pocetka", action="store_true", help="ne koristi već urađene prepise (prepisi.jsonl)")
    ap.add_argument("--samo-provera", action="store_true", help="samo proveri folder i imena fajlova")
    a = ap.parse_args(argv)
    if not a.folder.is_dir():
        print(f"Folder ne postoji: {a.folder}")
        return 2
    sc = scan(a.folder)
    print(f"Opisa: {len(sc.descriptions)}, čitača: {len(sc.readers)} ({', '.join(sc.readers) or '–'}), "
          f"snimaka: {len(sc.clips)}")
    for w in sc.warnings:
        print("  upozorenje:", w)
    if a.samo_provera or not sc.clips:
        return 0 if sc.clips else 1
    names = [n.strip() for n in a.modeli.split(",") if n.strip()] if a.modeli else dictation.installed(a.modeli_folder)
    if not names:
        print("Nema preuzetih modela (Preuzmi modele za poredjenje.bat).")
        return 1
    print("Modeli:", ", ".join(names))
    _sc, res = run(a.folder, names, loader=lambda n: dc.whisper_engine(n, a.modeli_folder),
                   progress=lambda m: print(m, flush=True), resume=not a.iz_pocetka)
    out = save_excel(sc, res, a.izlaz or default_output(a.folder))
    print()
    for row in summary_rows(res):
        print(f"{row[0]}: WER {row[2]} %, CER {row[3]} %, ponderisano {row[4]} %, kritične {row[5]}"
              + (f"  ({row[11]})" if row[11] else ""))
    print(f"\nRezultati: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
