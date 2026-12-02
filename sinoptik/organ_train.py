"""Scheduled retraining of the organ check (part 3 of 3), the same pattern as the dictation training (v0.51).

    Sinoptik.exe --obuka-organa [--ako-treba] [--suvo] [--config sinoptik.ini]

The task „Sinoptik\\Obuka provere organa” („Zakazi obuku provere organa.bat”, on the strong PC) starts this every
evening at 23:30 with --ako-treba; it trains only when it is due: the Administrator's interval passed since the last
training, or an Administrator asked for one („Zatraži obuku na Jakom računaru”). No window; every line goes to
%PROGRAMDATA%\\Sinoptik\\obuka_provere_organa.log.

A retraining can never make the check worse: every group passes the same gates as in the Administrator's window
(organ_check.evaluate: enough cases and photos, at most 2 % false alarms on the held-out cases). A group that no
longer passes is switched off in the new file, the log and the window name every group that changed state, and the
classifier before it stays as a one-step backup (organ_check.PREVIOUS_FILE). A run that fails or is stopped leaves
the classifier as it was. No schema change: shared settings only.
"""
from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from . import organ_check as OC
from . import storage

LOG_FILE = "obuka_provere_organa.log"
TASK_NAME = "Sinoptik\\Obuka provere organa"
SCHEDULE_BAT = "Zakazi obuku provere organa.bat"

# shared settings (department database), names from the plan of 29 Nov
S_INTERVAL = "organ_check_interval_days"
S_LAST = "organ_check_last"                  # when the last training finished (ISO time)
S_REQUEST = "organ_check_request"            # „Zatraži obuku na Jakom računaru”: 'time|username'
S_LOCK = "organ_check_lock"                  # a training in progress: 'host|time'

INTERVALS = {0: "samo ručno", 7: "jednom nedeljno", 14: "na 14 dana", 30: "jednom mesečno"}
DEFAULT_INTERVAL = 14
OVERDUE_GRACE_DAYS = 2
LOCK_STALE = timedelta(hours=12)


def _get(conn, key: str, default: str | None = None) -> str | None:
    try:
        r = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    except Exception:
        return default
    return r[0] if r and r[0] is not None else default


def _put(conn, key: str, value: str | None) -> None:
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _time(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def interval_days(conn) -> int:
    try:
        d = int(_get(conn, S_INTERVAL, str(DEFAULT_INTERVAL)))
    except (TypeError, ValueError):
        d = DEFAULT_INTERVAL
    return d if d in INTERVALS else DEFAULT_INTERVAL


def set_interval(conn, days: int) -> None:
    if days not in INTERVALS:
        raise ValueError(f"interval {days}")
    with conn:
        _put(conn, S_INTERVAL, str(days))


def last_training(conn) -> datetime | None:
    return _time(_get(conn, S_LAST))


def request(conn, username: str | None) -> None:
    with conn:
        _put(conn, S_REQUEST, f"{_now()}|{username or ''}")


def requested(conn) -> str | None:
    return _get(conn, S_REQUEST) or None


def due(conn, now: datetime | None = None) -> bool:
    """Whether the scheduled run should train now: asked for, or the interval passed (never with „samo ručno”)."""
    if requested(conn):
        return True
    days = interval_days(conn)
    if not days:
        return False
    last = last_training(conn)
    if last is None:
        return True
    return (now or datetime.now()) - last >= timedelta(days=days) - timedelta(hours=2)


def overdue_warning(conn, now: datetime | None = None) -> str | None:
    """For the Administrator: a scheduled training is late by more than OVERDUE_GRACE_DAYS (a classifier exists
    and the interval is not „samo ručno”)."""
    days = interval_days(conn)
    last = last_training(conn)
    if not days or last is None:
        return None
    if (now or datetime.now()) - last < timedelta(days=days + OVERDUE_GRACE_DAYS):
        return None
    return (f"Automatska obuka provere organa kasni (poslednja {last:%d.%m.%Y.}, na {days} dana). Proverite Jaki "
            f"računar (zadatak „{TASK_NAME}”) ili pokrenite obuku ručno.")


def acquire_lock(conn, host: str, now: datetime | None = None) -> str | None:
    """Takes S_LOCK; returns the holder's value when another run holds a fresh lock."""
    now = now or datetime.now()
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = _get(conn, S_LOCK)
        if cur:
            when = _time(cur.partition("|")[2])
            if when and now - when < LOCK_STALE:
                conn.rollback()
                return cur
        _put(conn, S_LOCK, f"{host}|{now.isoformat(timespec='seconds')}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return None


def release_lock(conn, host: str) -> None:
    with conn:
        cur = _get(conn, S_LOCK) or ""
        if cur.partition("|")[0] == host:
            _put(conn, S_LOCK, None)


def log_path() -> Path:
    return storage.machine_dir() / LOG_FILE


def _log(line: str) -> None:
    try:
        p = log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")
    except OSError:
        pass
    print(line, file=sys.stderr if line.startswith("GREŠKA") else sys.stdout, flush=True)


def run(db, *, if_due: bool = False, dry: bool = False, embedder=None, cache=None, trainer=None,
        host: str | None = None, now: datetime | None = None, log=_log) -> int:
    """One scheduled run on an open database: 0 = nothing to do or trained, 1 = the training failed (the old
    classifier stays). trainer: tests give their own organ_check.train."""
    from . import workplace
    conn = db.conn
    host = host or storage.hostname()
    workplace.load(conn, host)
    if not workplace.is_training_pc():
        log(f"Obuka provere organa radi samo na Jakom računaru; {host} nema tu ulogu (Radna mesta računara).")
        return 0
    if trainer is None:
        ok, why = OC.model_ready()
        if not ok:
            log(f"Obuka provere organa nije moguća: {why}")
            return 0
    if if_due and not due(conn, now):
        last = last_training(conn)
        log(f"Obuka provere organa nije na redu (poslednja {f'{last:%d.%m.%Y. %H:%M}' if last else '–'}, "
            f"{INTERVALS[interval_days(conn)]}).")
        return 0
    if dry:
        payload = OC.current(db)
        log(f"Suvo: interval {INTERVALS[interval_days(conn)]}; klasifikator "
            f"{'od ' + payload.get('created_at', '?') if payload else 'ne postoji'}; uključene grupe: "
            f"{', '.join(OC.load_groups().label(k) for k in (payload or {}).get('enabled', [])) or 'nijedna'}.")
        return 0
    held = acquire_lock(conn, host, now)
    if held:
        log(f"Obuka provere organa već radi ({held.replace('|', ' od ')}) – ovo pokretanje se preskače.")
        return 0
    try:
        asked = requested(conn)
        log(f"Obuka provere organa na {host}" + (f" (zatražio {asked.partition('|')[2] or '?'})" if asked else ""))
        try:
            out = (trainer or OC.train)(db, embedder=embedder, cache=cache, user=None,
                                        progress=lambda d, t, text: None)
        except OC.OrganCheckError as e:
            log(f"GREŠKA: {e} – klasifikator ostaje kakav je bio.")
            return 1
        with conn:
            _put(conn, S_REQUEST, None)
            _put(conn, S_LAST, (now or datetime.now()).isoformat(timespec="seconds"))
        if out.payload is None:
            log(f"Obuka je završena bez klasifikatora ({out.photos} fotografija, premalo za učenje); "
                "stari klasifikator ostaje.")
            return 0
        on = out.payload.get("enabled", [])
        log(f"Obuka je završena za {out.seconds / 60:.1f} min: {out.photos} fotografija ({out.embedded} novih), "
            f"uključeno grupa: {len(on)}. Promene: {OC.changes_text(out.changes)}. Prethodni klasifikator je "
            f"sačuvan ({OC.PREVIOUS_FILE}).")
        for r in out.results:
            if r.key != OC.OTHER:
                log(f"  {r.label}: slučajeva {r.cases}, fotografija {r.photos}, lažna upozorenja "
                    f"{OC.percent(r.false_alarm)}, {'uključena' if r.enabled else 'isključena'}"
                    f"{' – ' + r.why if r.why and not r.enabled else ''}")
        return 0
    finally:
        try:
            release_lock(conn, host)
        except Exception as e:                               # noqa: BLE001
            log(f"UPOZORENJE: zaključavanje obuke nije skinuto: {e}")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="organ_train", description="Obuka provere organa na fotografijama.")
    ap.add_argument("--ako-treba", action="store_true", help="samo ako je obuka na redu (interval ili zahtev)")
    ap.add_argument("--suvo", action="store_true", help="samo pregled, bez obuke")
    ap.add_argument("--config", help="sinoptik.ini sa [baza]")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    a = parse_args(argv)
    from .dictation_train import open_db
    try:
        db, _cfg = open_db(a.config)
    except Exception as e:                                   # noqa: BLE001
        _log(f"GREŠKA: baza nije otvorena – {e}")
        return 2
    try:
        return run(db, if_due=a.ako_treba, dry=a.suvo)
    except Exception as e:                                   # noqa: BLE001
        _log(f"GREŠKA (obuka provere organa): {e}")
        _log("  " + traceback.format_exc()[-3000:])
        return 1
    finally:
        try:
            db.conn.close()
        except Exception:                                    # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
