"""BRPIS – proba vraćanja rezervne kopije (vežba oporavka, ne menja ništa u programu ni u bazi odeljenja).

Šta radi:
  1. proveri .zip rezervne kopije (da li je ceo, CRC svih delova);
  2. proveri kod za oporavak ključa (format i kontrolni znaci);
  3. vrati kopiju u POSEBAN probni folder, istim kodom koji program koristi za „Vrati bazu iz rezervne kopije”
     (serverdb.open_backup + serverdb.restore_fresh) – nikada preko prave baze;
  4. proveri vraćenu bazu: integritet SQLite-a i SQLCipher-a, otvaranje programom (uz nadogradnju starije kopije),
     broj slučajeva, potpisane izveštaje, trag izmena (audit), dodatke, i – ako je u .zip-u nedeljni izvoz – da su
     potpisani izveštaji isti kao u izvozu;
  5. ispiše PROŠLO ili NIJE PROŠLO i sačuva izveštaj (bez podataka pacijenata) pored probnog foldera;
  6. obriše vraćenu bazu iz probnog foldera (osim sa --zadrzi), jer sadrži sve slučajeve.

Pokretanje (prenosiva verzija BRPIS-a, ova datoteka u folderu programa, pored main.py):
    python\\python.exe proba_vracanja.py [kopija.zip] [--folder D:\\Proba] [--ocekivano 1234] [--zadrzi]
Najlakše: „Proba vracanja kopije.bat” (prevući .zip na njega).
Iz repozitorijuma (GitHub provere, R10 – v0.159.1): tools/ci/proba_vracanja.py ... --program <folder sa main.py>
(bez --program: folder ove datoteke, ili koren repozitorijuma kada je ona u tools/ci). Kod za oporavak se čita sa
standardnog ulaza, pa ga provera daje kroz cev (< kod.txt).

Izlazni kod: 0 = PROŠLO, 1 = NIJE PROŠLO, 2 = proba nije mogla da se izvede.
Ništa se ne upisuje u %PROGRAMDATA%\\Sinoptik, %APPDATA% ni u podešavanja ovog računara: pre učitavanja programa ti
folderi se za ovaj proces preusmere u probni folder.
"""
from __future__ import annotations

import argparse
import configparser
import io
import json
import os
import platform
import shutil
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not (HERE / "main.py").is_file() and (HERE.parents[1] / "main.py").is_file():
    HERE = HERE.parents[1]                                   # tools/ci/ u repozitorijumu: program je dva nivoa gore
OK, FAIL, WARN, INFO = "U REDU", "GREŠKA", "PAŽNJA", "  info"


class Report:
    def __init__(self):
        self.lines: list[str] = []
        self.failed = 0
        self.warned = 0

    def say(self, text: str = "") -> None:
        print(text, flush=True)
        self.lines.append(text)

    def step(self, level: str, text: str) -> None:
        if level == FAIL:
            self.failed += 1
        elif level == WARN:
            self.warned += 1
        self.say(f"[{level:^7}] {text}")


def _live_db_folders() -> list[Path]:
    """Folderi prave baze ovog računara (iz sinoptik.ini), da probni folder nikad ne bude tamo."""
    out = []
    for ini in (HERE / "sinoptik.ini", Path(os.environ.get("PROGRAMDATA", "")) / "Sinoptik" / "sinoptik.ini"):
        try:
            cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
            cp.read(ini, encoding="utf-8")
            p = cp.get("baza", "putanja", fallback="").strip()
            if p:
                out.append(Path(os.path.expandvars(p)).parent)
        except (OSError, configparser.Error):
            pass
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(Path(appdata) / "IOV" / "Sinoptik")
    return out


def _inside(a: Path, b: Path) -> bool:
    try:
        a, b = a.resolve(), b.resolve()
    except OSError:
        return False
    return a == b or b in a.parents


def _export_opens(zpath: Path, key: bytes) -> bool:
    from sinoptik.backup import BackupError, read_report_export
    try:
        read_report_export(zpath, key)
        return True
    except BackupError:
        return False


def _wrong_code_or_damage(zpath: Path, key: bytes, work: Path) -> str | None:
    """SQLCipher-ova provera svake stranice (HMAC): sa pogrešnim kodom ne prolazi NIJEDNA stranica, a kod oštećene
    datoteke prolazi većina. 'wrong', 'damaged' ili None (ne može da se utvrdi)."""
    try:
        import sqlcipher3.dbapi2 as sc
    except ImportError:
        return None
    work.mkdir(parents=True, exist_ok=True)
    raw = work / "dijagnoza.db"
    try:
        with zipfile.ZipFile(zpath) as z, z.open("sinoptik.db") as src, open(raw, "wb") as dst:
            shutil.copyfileobj(src, dst)
        pages = max(1, raw.stat().st_size // 4096)
        c = sc.connect(str(raw))
        try:
            c.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
            failed = len(c.execute("PRAGMA cipher_integrity_check").fetchall())
        finally:
            c.close()
    except Exception:                                            # noqa: BLE001
        return None
    finally:
        try:
            raw.unlink()
        except OSError:
            pass
    return "wrong" if failed >= pages else "damaged"


def _default_folder() -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    desk = home / "Desktop"
    return (desk if desk.is_dir() else home) / "BRPIS proba vracanja"


def _ask_zip() -> Path | None:
    print("Prevucite .zip rezervne kopije u ovaj prozor (ili upišite putanju) i pritisnite Enter:")
    s = input("> ").strip().strip('"')
    return Path(s) if s else None


def _ask_code(storage, rep: Report):
    for i in range(3):
        print("\nUpišite kod za oporavak ključa (14 grupa po 4 znaka, crtice i razmaci nisu bitni).")
        print("Ako je kopija nešifrovana, samo pritisnite Enter.")
        s = input("Kod: ").strip()
        if not s:
            return None, True
        try:
            return storage.parse_recovery_code(s), True
        except storage.StorageError as e:
            print(f"  {e}")
    rep.step(FAIL, "Kod za oporavak nije prihvaćen ni posle tri pokušaja (format ili kontrolni znaci).")
    return None, False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="BRPIS – proba vraćanja rezervne kopije")
    ap.add_argument("zip", nargs="?", help="rezervna kopija sinoptik_GGGG-MM-DD_HHMM.zip")
    ap.add_argument("--folder", help="probni folder (podrazumevano: Radna površina\\BRPIS proba vracanja)")
    ap.add_argument("--ocekivano", type=int, help="broj slučajeva koji kopija treba da ima (iz prozora Rezervne kopije)")
    ap.add_argument("--zadrzi", action="store_true", help="ne brisati vraćenu bazu posle probe")
    ap.add_argument("--program", help="folder programa BRPIS (sa main.py, sinoptik\\ i protocols\\); "
                                      "podrazumevano folder ove datoteke")
    a = ap.parse_args(argv)
    global HERE
    if a.program:
        HERE = Path(a.program).resolve()
    if hasattr(sys.stdout, "reconfigure"):                       # konzola bez UTF-8 (CI): š, ć… ne obaraju probu
        sys.stdout.reconfigure(errors="replace")
    rep = Report()
    started = time.time()
    rep.say("=" * 78)
    rep.say(f"BRPIS – PROBA VRAĆANJA REZERVNE KOPIJE   {datetime.now():%d.%m.%Y. %H:%M}   računar "
            f"{os.environ.get('COMPUTERNAME') or platform.node()}")
    rep.say("=" * 78)

    zpath = Path(a.zip.strip('"')) if a.zip else _ask_zip()
    if zpath is None or not zpath.is_file():
        rep.step(FAIL, f"Datoteka rezervne kopije nije pronađena: {zpath}")
        return _finish(rep, None, 2, started)

    base = Path(a.folder) if a.folder else _default_folder()
    for live in _live_db_folders():
        if _inside(base, live) or _inside(live, base):
            rep.step(FAIL, f"Probni folder {base} je u folderu prave baze ({live}). Izaberite drugi folder (--folder).")
            return _finish(rep, None, 2, started)
    run_dir = base / f"proba_{datetime.now():%Y-%m-%d_%H%M%S}"
    env_dir = run_dir / "okruzenje"
    for name in ("programdata", "appdata", "localappdata", "temp"):
        (env_dir / name).mkdir(parents=True, exist_ok=True)
    # od ovde ništa ne sme u prava podešavanja ovog računara: program vidi samo probne foldere
    os.environ.update(PROGRAMDATA=str(env_dir / "programdata"), APPDATA=str(env_dir / "appdata"),
                      LOCALAPPDATA=str(env_dir / "localappdata"), TEMP=str(env_dir / "temp"),
                      TMP=str(env_dir / "temp"))
    import tempfile
    tempfile.tempdir = str(env_dir / "temp")
    sys.path.insert(0, str(HERE))
    try:
        import sinoptik
        from sinoptik import audit_store, serverdb, storage
        from sinoptik.backup import REPORTS_MEMBER, BackupError, read_report_export
        from sinoptik.db import CaseDB
        from sinoptik.engine import load_all
    except Exception as e:                                       # noqa: BLE001
        rep.step(FAIL, f"Program BRPIS nije pronađen pored ove datoteke ({HERE}): {e}")
        return _finish(rep, run_dir, 2, started)
    rep.step(INFO, f"Program BRPIS {getattr(sinoptik, '__version__', '?')} iz {HERE}")
    rep.step(INFO, f"Kopija: {zpath.name}  ({zpath.stat().st_size / 2**20:.1f} MB, izmenjena "
                   f"{datetime.fromtimestamp(zpath.stat().st_mtime):%d.%m.%Y. %H:%M})")
    rep.step(INFO, f"Probni folder: {run_dir}")

    # 1. the zip itself --------------------------------------------------------------------------------------
    try:
        with zipfile.ZipFile(zpath) as z:
            bad = z.testzip()
            members = set(z.namelist())
        if bad is not None:
            rep.step(FAIL, f"Rezervna kopija je OŠTEĆENA (deo {bad} ne prolazi CRC proveru). Uzmite drugu kopiju.")
            return _finish(rep, run_dir, 1, started)
        if "sinoptik.db" not in members:
            rep.step(FAIL, "U .zip datoteci nema baze sinoptik.db – to nije rezervna kopija BRPIS-a.")
            return _finish(rep, run_dir, 1, started)
        rep.step(OK, "Datoteka kopije je cela (CRC provera svih delova prošla)."
                 + (" Sadrži i nedeljni šifrovani izvoz izveštaja." if REPORTS_MEMBER in members else ""))
    except (OSError, zipfile.BadZipFile) as e:
        rep.step(FAIL, f"Rezervna kopija je OŠTEĆENA ili nije .zip ({e}). Uzmite drugu kopiju.")
        return _finish(rep, run_dir, 1, started)

    # 2. the recovery code -----------------------------------------------------------------------------------
    key, ok = _ask_code(storage, rep)
    if not ok:
        return _finish(rep, run_dir, 1, started)
    if key is not None:
        rep.step(OK, "Kod za oporavak je ispravno upisan (kontrolni znaci se slažu).")

    # 3. open the copy exactly as „Vrati bazu iz rezervne kopije” does ------------------------------------------
    try:
        info, _raw, tmp = serverdb.open_backup(zpath, key)
        tmp.cleanup()
    except storage.StorageError as e:
        msg = str(e)
        if key is not None:                                      # pogrešan kod ili oštećena baza u kopiji?
            verdict = _wrong_code_or_damage(zpath, key, env_dir / "temp")
            if verdict == "damaged" or (verdict is None and REPORTS_MEMBER in members and _export_opens(zpath, key)):
                msg = ("Kod je ISPRAVAN, ali je baza u ovoj kopiji OŠTEĆENA (deo stranica ne prolazi proveru). "
                       "Uzmite drugu (stariju) kopiju.")
            elif verdict == "wrong":
                msg = ("Kod za oporavak NE ODGOVARA ovoj kopiji: nijedna stranica baze ne može da se dešifruje tim "
                       "kodom. Proverite da li je to kod baze ovog odeljenja i da li je dobro prepisan.")
        rep.step(FAIL, msg)
        return _finish(rep, run_dir, 1, started)
    except BackupError as e:
        rep.step(FAIL, str(e))
        return _finish(rep, run_dir, 1, started)
    rep.step(OK, f"Kopija se otvara {'kodom za oporavak (šifrovana baza)' if info.encrypted else '(nešifrovana baza)'}"
                 f"; provera integriteta prošla; {info.cases} slučajeva.")
    if info.encrypted and key is None:
        rep.step(FAIL, "Kopija je šifrovana, a kod nije upisan.")
        return _finish(rep, run_dir, 1, started)

    target = run_dir / "baza" / "sinoptik.db"
    t0 = time.time()
    try:
        n, _kept = serverdb.restore_fresh(zpath, key if info.encrypted else None, target)
    except Exception as e:                                       # noqa: BLE001
        rep.step(FAIL, f"Vraćanje u probni folder nije uspelo: {e}")
        return _finish(rep, run_dir, 1, started)
    rep.step(OK, f"Kopija vraćena u probni folder za {time.time() - t0:.1f} s ({n} slučajeva).")
    k = key if info.encrypted else None

    # 4. low-level checks of the restored file --------------------------------------------------------------
    c = None
    try:
        c = storage.connect(target, k, readonly=True)
        integ = c.execute("PRAGMA integrity_check").fetchone()[0]
        schema_before = c.execute("PRAGMA user_version").fetchone()[0]
        cipher = [r[0] for r in c.execute("PRAGMA cipher_integrity_check")] if k is not None else []
        c.close()
    except Exception as e:                                       # noqa: BLE001
        if c is not None:
            try:
                c.close()
            except Exception:                                    # noqa: BLE001
                pass
        rep.step(FAIL, f"Vraćena baza ne može da se pročita: {e}")
        return _finish(rep, run_dir, 1, started, target, a.zadrzi)
    rep.step(OK if integ == "ok" else FAIL, f"SQLite provera integriteta: {integ}")
    if k is not None:
        rep.step(OK if not cipher else FAIL,
                 "SQLCipher provera svake stranice (HMAC): " + ("ispravno" if not cipher else "; ".join(cipher[:5])))

    # 5. the program opens it (an older copy is brought to this version's layout) ---------------------------------
    try:
        protocols = load_all(HERE / "protocols")
        db = CaseDB(target, protocols, run_dir / "okruzenje" / "appdata", key=k, create=False)
    except Exception as e:                                       # noqa: BLE001
        rep.step(FAIL, f"Program ne može da otvori vraćenu bazu: {e}")
        return _finish(rep, run_dir, 1, started, target, a.zadrzi)
    schema_after = db.conn.execute("PRAGMA user_version").fetchone()[0]
    rep.step(OK, "Program otvara vraćenu bazu" + (f" (nadograđena sa šeme {schema_before} na {schema_after})"
                                                   if schema_after != schema_before else f" (šema {schema_after})."))

    # 6. contents ---------------------------------------------------------------------------------------------
    q = lambda sql, *p: db.conn.execute(sql, p).fetchone()[0]  # noqa: E731
    cases = q("SELECT count(*) FROM cases")
    final = q("SELECT count(*) FROM cases WHERE status='final'")
    audit_n = q("SELECT count(*) FROM audit")
    rep.step(INFO, f"Slučajeva: {cases}  (potpisanih {final}, u radu {cases - final});  redova traga izmena: {audit_n}")
    try:
        rep.step(INFO, f"Dodataka: {q('SELECT count(*) FROM addenda')};  arhiviranih verzija izveštaja: "
                       f"{q('SELECT count(*) FROM report_versions')};  korisnika: {q('SELECT count(*) FROM users')}")
    except Exception:                                            # noqa: BLE001
        pass
    newest = db.conn.execute("SELECT MAX(updated_at), MAX(finalized_at) FROM cases").fetchone()
    rep.step(INFO, f"Poslednja izmena slučaja u kopiji: {newest[0] or '-'};  poslednji potpis: {newest[1] or '-'}")
    if a.ocekivano is not None:
        rep.step(OK if cases == a.ocekivano else FAIL, f"Očekivano {a.ocekivano} slučajeva, u kopiji {cases}.")
    if cases == 0:
        rep.step(WARN, "Kopija nema nijedan slučaj.")

    bad_sign = db.conn.execute(
        "SELECT count(*) FROM cases WHERE status='final' AND (report_text IS NULL OR trim(report_text)='' OR "
        "finalized_at IS NULL)").fetchone()[0]
    rep.step(OK if not bad_sign else FAIL, "Potpisani izveštaji imaju tekst i vreme potpisa"
                                            + ("" if not bad_sign else f" – NEDOSTAJE kod {bad_sign}"))
    no_trail = db.conn.execute(
        "SELECT count(*) FROM cases c WHERE c.status='final' AND NOT EXISTS (SELECT 1 FROM audit a WHERE "
        "a.case_id=c.id AND a.action='finalize')").fetchone()[0]
    rep.step(OK if not no_trail else WARN, "Svaki potpisani slučaj ima potpis u tragu izmena"
             + ("" if not no_trail else f" – bez zapisa o potpisu: {no_trail} (moguće kod slučajeva iz vrlo starih "
                                        "verzija ili uvezenih)"))
    broken = 0
    for (snap,) in db.conn.execute("SELECT snapshot FROM audit"):
        try:
            audit_store.unpack(snap)
        except Exception:                                        # noqa: BLE001
            broken += 1
    rep.step(OK if not broken else FAIL, f"Trag izmena: svih {audit_n} zapisa može da se pročita"
             + ("" if not broken else f" – NEČITLJIVO {broken}"))
    rendered_bad = 0
    for (cid,) in db.conn.execute("SELECT id FROM cases WHERE status='final'").fetchall():
        try:
            db.full_report(cid)
        except Exception:                                        # noqa: BLE001
            rendered_bad += 1
    rep.step(OK if not rendered_bad else FAIL, "Svaki potpisani izveštaj (sa dodacima) program sastavlja"
             + ("" if not rendered_bad else f" – NE MOŽE kod {rendered_bad}"))

    # 7. the weekly export inside the zip: signed reports identical ---------------------------------------------
    if k is not None and REPORTS_MEMBER in members:
        try:
            data = read_report_export(zpath, k)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                js = [n for n in z.namelist() if n.endswith("svi_finalizovani.json")]
                rows = json.loads(z.read(js[0]).decode("utf-8")) if js else []
            same = diff = gone = 0
            for r in rows:
                got = db.conn.execute("SELECT status FROM cases WHERE id=?", (r["id"],)).fetchone()
                if got is None:
                    gone += 1
                elif (db.full_report(r["id"]) or "") == (r.get("report_text") or ""):
                    same += 1
                else:
                    diff += 1
            lvl = OK if not diff and not gone else FAIL
            rep.step(lvl, f"Nedeljni izvoz u kopiji: {len(rows)} potpisanih izveštaja; isti kao u bazi {same}"
                     + (f", RAZLIKUJE SE {diff}" if diff else "") + (f", NEDOSTAJE u bazi {gone}" if gone else ""))
        except Exception as e:                                   # noqa: BLE001
            rep.step(WARN, f"Nedeljni izvoz u kopiji nije mogao da se uporedi: {e}")
    else:
        rep.step(INFO, "U ovoj kopiji nema nedeljnog izvoza (pravi se jednom nedeljno) – poređenje sa izvozom preskočeno.")

    tables = [r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE "
                                             "'CREATE VIRTUAL%' ORDER BY name")]
    rep.say("")
    rep.say("Broj redova po tabelama (za poređenje sa sledećom probom):")
    counts = {t: db.conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}
    line = ""
    for t, n_ in counts.items():
        item = f"{t}={n_}"
        if len(line) + len(item) > 76:
            rep.say("  " + line)
            line = ""
        line += item + "  "
    if line:
        rep.say("  " + line)
    db.conn.close()
    return _finish(rep, run_dir, 0 if not rep.failed else 1, started, target, a.zadrzi)


def _finish(rep: Report, run_dir: Path | None, code: int, started: float, target: Path | None = None,
            keep: bool = False) -> int:
    rep.say("")
    if target is not None and target.parent.exists():
        if keep:
            rep.step(WARN, f"Vraćena baza je ZADRŽANA u {target.parent} – sadrži sve slučajeve; obrišite je posle "
                           "pregleda.")
        else:
            import gc
            gc.collect()                                         # Windows: no open handle may stay on the file
            for _ in range(5):
                shutil.rmtree(target.parent, ignore_errors=True)
                if not target.parent.exists():
                    break
                time.sleep(1)
            if target.parent.exists():
                rep.step(WARN, f"Vraćena baza NIJE mogla da se obriše iz {target.parent} – obrišite taj folder ručno "
                               "(sadrži sve slučajeve).")
            else:
                rep.step(INFO, "Vraćena baza je obrisana iz probnog foldera (sadrži sve slučajeve).")
    if run_dir is not None:
        shutil.rmtree(run_dir / "okruzenje", ignore_errors=True)
    rep.say("=" * 78)
    if code == 0:
        rep.say("REZULTAT: PROŠLO – rezervna kopija može da se vrati kodom za oporavak."
                + (f" (upozorenja: {rep.warned})" if rep.warned else ""))
    elif code == 1:
        rep.say(f"REZULTAT: NIJE PROŠLO – {rep.failed} provera nije prošla. Javite administratoru BRPIS-a "
                "i pošaljite mu izveštaj (u njemu nema podataka pacijenata).")
    else:
        rep.say("REZULTAT: PROBA NIJE MOGLA DA SE IZVEDE – pogledajte poruku iznad.")
    rep.say(f"Trajanje: {time.time() - started:.0f} s")
    rep.say("=" * 78)
    if run_dir is not None:
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            out = run_dir / "izvestaj_probe.txt"
            out.write_text("\n".join(rep.lines) + "\n", encoding="utf-8")
            print(f"Izveštaj je sačuvan: {out}")
        except OSError as e:
            print(f"Izveštaj nije sačuvan: {e}")
    return code


if __name__ == "__main__":
    sys.exit(main())
