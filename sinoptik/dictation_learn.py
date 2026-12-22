"""Učenje diktata – the dictation learns each user's voice and wording from that user's own dictations (v0.51,
schema 14).

Bojan, 27 Nov 2026 (fixed rules): audio is kept as FLAC; learning is SEPARATE PER USER – a user's dictations are
used only for that user's model; a fixed test set keeps up to 20 hours of recordings with corrected text per user;
all other audio is kept until it has been used for training, then deleted; training runs every 14 days by default
on a second, strong computer, and what it learned goes back to the dictation PCs; the user can type the exact
dictation („Treniraj naš model (prekucaj tačan diktat)”). Everything beyond dictating is for the Administrator.

This module (no Qt, no torch) is the part every dictation PC runs:

  capture      every final dictation pass stores the audio (16 kHz mono FLAC, AES-GCM encrypted, random file name,
               in the server folder next to the database), the text Whisper produced (raw, before corrections), its
               segments with times and the text shown to the user. The link to the user and the case is only in
               the encrypted database (dictation_clips). The Administrator can switch recording off (dict_record).
  labels       when the case is signed, every clip of the case gets the signed text of its field; a user can later
               type the exact text of a clip (exact_text, the best training material).
  test set     each labelled clip is put once, for good, in the user's test set or in training (assign_role), so the
               test set stays stable between rounds; up to TEST_MAX_SECONDS per user, never trained on, never deleted.
  no training  learned from day one, from text alone: the words the user signs (terms → Whisper's prompt) and
               the words Whisper keeps getting wrong for that user in the same way (fixes → replaced after Whisper).
  passages     what training may use from a clip: the segments whose text matches the signed (or exact) text
               closely, with that text as the target (passages); the strong machine reads them (dictation_train.py).
  status       what is waiting per user and whether a round is overdue (waiting, overdue_warning).

v0.59 (schema 17), Bojan 29 Nov 2026: a shared department model („Model odeljenja”) is trained on the pooled
labelled audio of all users, so a new user (a new resident) dictates on it from the first day; each user's personal
model stays trained on that user's audio only. A train clip's audio now waits until BOTH the personal round
(round_id) and the department round (dept_round_id) used it, unless the Administrator switched the department model
off (dept_on); test-set audio is never trained on by either.

Encryption: the audio key is derived from the database key (SQLCipher) – whoever can open the database can play its
audio, nobody else. A database without encryption (single PC) gets a random audio key stored in the database itself.
"""
from __future__ import annotations

import difflib
import hashlib
import hmac
import io
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

SAMPLE_RATE = 16000
AUDIO_DIR = "diktati"                    # next to the database (server folder)
MODEL_DIR = "diktat_modeli"              # per-user models written by the strong machine (dictation_models.py)
PENDING_DIR = "diktati_na_cekanju"       # local folder for audio the server folder did not take (network down)
FILE_MAGIC = b"SNDA1"                    # Sinoptik encrypted audio, format 1: magic, nonce (12), AES-GCM(flac)
TEST_MAX_SECONDS = 20 * 3600             # Bojan: the fixed test set keeps up to 20 hours per user
TEST_START_SECONDS = 15 * 60             # the first 15 minutes of labelled audio go to the test set
TEST_SHARE_SIGNED = 0.2                  # then every fifth labelled minute (signed text)…
TEST_SHARE_EXACT = 0.5                   # …or every second minute of exactly typed text
TEST_MIN_SECONDS = 10 * 60               # a round adopts nothing for a user with less test audio than this
CLOSE_CLIP = 0.85                        # a signed clip goes to the test set only if it matches this well
CLOSE_PASSAGE = 0.35                     # a segment trains only if its words differ from the signed text by ≤35%
CLOSE_PASSAGE_EXACT = 0.6                # typed exact text: the segment is the truth, only alignment is checked
PASSAGE_MAX_SECONDS = 28.0               # Whisper sees at most 30 s at a time
FIX_MIN_COUNT = 3                        # a correction is learned after Whisper made it three times…
FIX_MIN_SHARE = 0.8                      # …and in at least 80% of the times it wrote that word
TERM_MIN_LEN = 6
UNUSED_DAYS = 30                         # DA1 (coordinator 22 Dec 2026): a recording not used for training is deleted
                                         # after 30 days (the test set excepted, as the notice says)
INTERVALS = {1: "svaki dan", 7: "jednom nedeljno", 14: "na 14 dana", 30: "jednom mesečno"}
DEFAULT_INTERVAL = 14                    # Bojan, 27 Nov 2026: „training on 14 day basis”
OVERDUE_GRACE_DAYS = 2

# settings (shared database)
S_RECORD = "dict_record"                 # '1' (default) | '0': the Administrator's switch for recording
S_INTERVAL = "dict_interval_days"
S_AUDIO_DIR = "dict_audio_dir"           # empty: <folder of the database>\diktati
S_MODEL_DIR = "dict_model_dir"           # empty: <folder of the database>\diktat_modeli
S_REQUEST = "dict_train_request"         # „Obuči model diktata” pressed: 'time|username'
S_LOCK = "dict_train_lock"               # a round in progress: 'host|time'
S_LAST = "dict_last_round"               # time the last round finished without error
S_PLAIN_KEY = "dict_audio_key"           # only for a database without encryption
S_PREV_KEYS = "dict_audio_keys_prev"     # JSON [hex]: earlier audio keys, read only (serverdb.py, a re-keyed database)
S_NOTICE = "dict_notice:"                # + username: the one-time notice was shown
S_DEPT_ON = "dict_dept_on"               # '1' (default) | '0': the department model is trained and used (v0.59)
S_DEPT_EVAL = "dict_dept_eval"           # JSON: the last per-user comparison stock / department / personal (v0.59)

SCHEMA = """
CREATE TABLE IF NOT EXISTS dictation_clips (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    token        TEXT NOT NULL UNIQUE,       -- random file name of the audio (no case, no patient in it)
    username     TEXT NOT NULL,              -- whose voice: the model of this user only
    case_id      INTEGER,
    item         TEXT NOT NULL,              -- field it was dictated into (gross_description)
    host         TEXT,
    created_at   TEXT NOT NULL,
    seconds      REAL NOT NULL,
    bytes        INTEGER,
    model        TEXT,                       -- model that made the raw text (base or the user's version)
    raw_text     TEXT NOT NULL,              -- Whisper's text, before the learned corrections
    shown_text   TEXT,                       -- what went into the field
    segments     TEXT,                       -- JSON [[start, end, text], ...]
    signed_text  TEXT,                       -- the field's text when the case was signed
    signed_at    TEXT,
    exact_text   TEXT,                       -- typed by the user: exactly what was said
    exact_at     TEXT,
    role         TEXT,                       -- NULL (no label yet) | test | train
    audio        TEXT NOT NULL DEFAULT 'ok', -- ok | local (waits on this PC) | deleted | missing
    counted      INTEGER NOT NULL DEFAULT 0, -- its words are in the per-user statistics
    round_id     INTEGER,                    -- the training round that used it
    deleted_at   TEXT,
    dept_round_id INTEGER                    -- v0.59: the department round that used it (or left it out: cap)
);
CREATE INDEX IF NOT EXISTS idx_dclips_user ON dictation_clips(username, role, audio);
CREATE INDEX IF NOT EXISTS idx_dclips_case ON dictation_clips(case_id);
CREATE TABLE IF NOT EXISTS dictation_words (     -- per user: how often Whisper wrote a word / a word was signed
    username  TEXT NOT NULL,
    word      TEXT NOT NULL,
    seen      INTEGER NOT NULL DEFAULT 0,        -- Whisper wrote it (aligned with a signed word)
    signed    INTEGER NOT NULL DEFAULT 0,        -- it is in the signed / exact text
    missed    INTEGER NOT NULL DEFAULT 0,        -- signed, but Whisper wrote something else
    PRIMARY KEY (username, word)
);
CREATE TABLE IF NOT EXISTS dictation_subs (      -- per user: Whisper wrote `wrong` where the signed text has `right`
    username  TEXT NOT NULL,
    wrong     TEXT NOT NULL,
    right     TEXT NOT NULL,
    n         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (username, wrong, right)
);
CREATE TABLE IF NOT EXISTS dictation_fix_off (   -- corrections the Administrator switched off
    username  TEXT NOT NULL,
    wrong     TEXT NOT NULL,
    PRIMARY KEY (username, wrong)
);
CREATE TABLE IF NOT EXISTS dictation_rounds (    -- the log of every training round, per user
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    host         TEXT,
    username     TEXT,
    status       TEXT NOT NULL,                  -- running | adopted | kept (old one stays) | skipped | failed
    train_seconds REAL,
    test_seconds REAL,
    wer_before   REAL,                           -- weighted error rate on the user's test set (dictation_compare)
    wer_after    REAL,
    plain_before REAL,
    plain_after  REAL,
    version      INTEGER,
    device       TEXT,
    message      TEXT
);
CREATE INDEX IF NOT EXISTS idx_drounds_user ON dictation_rounds(username, started_at);
CREATE TABLE IF NOT EXISTS dictation_models (    -- adopted per-user models (packages in the model folder)
    username     TEXT NOT NULL,
    version      INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    base         TEXT,
    wer          REAL,
    status       TEXT NOT NULL DEFAULT 'current', -- current | previous | retired
    sha256       TEXT,
    bytes        INTEGER,
    PRIMARY KEY (username, version)
);
"""

FUNCTION_WORDS = {"i", "u", "na", "sa", "s", "od", "do", "je", "se", "su", "a", "da", "za", "po", "iz", "pri", "o",
                  "ili", "kao", "koji", "koja", "koje", "što", "to", "ta", "taj", "ne", "nije", "bez", "sve", "svi"}
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _setting(conn, key: str, default: str | None = None) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] is not None else default


def _set(conn, key: str, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE key=?", (key,))
    else:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


def create(conn) -> None:
    from . import storage
    conn.executescript(SCHEMA)
    storage.add_column(conn, "dictation_clips", "dept_round_id", "INTEGER")   # v0.59 (schema 17); C3


# ---------------------------------------------------------------- settings
def recording_enabled(conn) -> bool:
    return _setting(conn, S_RECORD, "1") != "0"


def set_recording(conn, on: bool) -> None:
    with conn:
        _set(conn, S_RECORD, "1" if on else "0")


def interval_days(conn) -> int:
    try:
        d = int(_setting(conn, S_INTERVAL, str(DEFAULT_INTERVAL)))
    except (TypeError, ValueError):
        d = DEFAULT_INTERVAL
    return d if d in INTERVALS else DEFAULT_INTERVAL


def set_interval(conn, days: int) -> None:
    if days not in INTERVALS:
        raise ValueError(f"interval {days}")
    with conn:
        _set(conn, S_INTERVAL, str(days))


def department_enabled(conn) -> bool:
    """The Administrator's switch for the department model: on (default) it is trained and new users start on it;
    off it is neither trained nor used, and the audio is deleted after the personal round alone (as in v0.51)."""
    return _setting(conn, S_DEPT_ON, "1") != "0"


def set_department(conn, on: bool) -> None:
    with conn:
        _set(conn, S_DEPT_ON, "1" if on else "0")


def dept_eval(conn) -> dict:
    """The last comparison of the models on every user's test set (written by the strong machine)."""
    try:
        return json.loads(_setting(conn, S_DEPT_EVAL) or "{}") or {}
    except ValueError:
        return {}


def set_dept_eval(conn, data: dict) -> None:
    with conn:
        _set(conn, S_DEPT_EVAL, json.dumps(data, ensure_ascii=False))


def notice_needed(conn, username: str) -> bool:
    return recording_enabled(conn) and _setting(conn, S_NOTICE + username) is None


def acknowledge_notice(conn, username: str) -> None:
    with conn:
        _set(conn, S_NOTICE + username, _now())


NOTICE = ("Vaši diktati se čuvaju da bi program naučio vaš glas i vaše stručne reči.\n\n"
          "• Snimak (FLAC) i tekst se čuvaju šifrovano na serveru, bez broja slučaja i imena u nazivu fajla.\n"
          "• Snimci se koriste za VAŠ lični model diktata i, zajedno sa diktatima kolega, za zajednički model "
          "odeljenja, sa kojim novi korisnici počinju.\n"
          "• Posle obuke snimak se briše. Snimak koji se ne iskoristi za obuku briše se posle 30 dana. Do 20 sati "
          "snimaka sa tačnim tekstom ostaje kao vaš stalni test.\n"
          "• Tekst diktata uvek proveravate i ispravljate pre potpisivanja, kao i do sada.\n\n"
          "Snimanje uključuje i isključuje administrator.")


# ---------------------------------------------------------------- folders
def _db_folder(db) -> Path:
    return Path(db.path).resolve().parent


def audio_dir(db) -> Path:
    p = _setting(db.conn, S_AUDIO_DIR)
    return Path(os.path.expandvars(p)) if p else _db_folder(db) / AUDIO_DIR


def model_dir(db) -> Path:
    p = _setting(db.conn, S_MODEL_DIR)
    return Path(os.path.expandvars(p)) if p else _db_folder(db) / MODEL_DIR


def set_folders(db, audio: str | None, models: str | None) -> None:
    with db.conn:
        _set(db.conn, S_AUDIO_DIR, (audio or "").strip() or None)
        _set(db.conn, S_MODEL_DIR, (models or "").strip() or None)


def local_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) / "Sinoptik") if base else (Path.home() / ".sinoptik")


def _shard(token: str) -> str:
    return token[:2]


def clip_path(folder: Path, token: str) -> Path:
    return folder / _shard(token) / f"{token}.snd"


# ---------------------------------------------------------------- encryption
def audio_key(db) -> bytes:
    """32 bytes. From the SQLCipher key (HMAC, so the database key itself is never used twice); a plain database
    gets a random key kept in its settings."""
    if getattr(db, "key", None):
        return key_for(db.key)
    k = _setting(db.conn, S_PLAIN_KEY)
    if not k:
        k = secrets.token_hex(32)
        with db.conn:
            _set(db.conn, S_PLAIN_KEY, k)
    return bytes.fromhex(k)


def key_for(db_key: bytes | None) -> bytes | None:
    """The audio key an encrypted database with this SQLCipher key gives (None for a plain database)."""
    return hmac.new(db_key, b"sinoptik-diktati-v1", hashlib.sha256).digest() if db_key else None


def audio_keys(db) -> list[bytes]:
    """The key new audio is written with, then the keys older audio may still be under (server database step,
    serverdb.py): the plain database's key kept in its settings after the database was encrypted, and any earlier
    keys. Read only – nothing new is ever written with a fallback key."""
    keys = [audio_key(db)]
    extra = []
    if getattr(db, "key", None):
        k = _setting(db.conn, S_PLAIN_KEY)
        if k:
            extra.append(k)
    try:
        extra += json.loads(_setting(db.conn, S_PREV_KEYS) or "[]")
    except ValueError:
        pass
    for k in extra:
        try:
            b = bytes.fromhex(k)
        except (TypeError, ValueError):
            continue
        if b not in keys:
            keys.append(b)
    return keys


def decrypt_any(keys: list[bytes], blob: bytes, token: str) -> tuple[bytes, bytes]:
    """(plain data, the key that opened it) – tries the keys in order; ValueError when none does."""
    from cryptography.exceptions import InvalidTag
    for k in keys:
        try:
            return decrypt(k, blob, token), k
        except InvalidTag:
            continue
    raise ValueError("snimak nije moguće otvoriti nijednim ključem baze")


def encrypt(key: bytes, data: bytes, token: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = secrets.token_bytes(12)
    return FILE_MAGIC + nonce + AESGCM(key).encrypt(nonce, data, token.encode())


def decrypt(key: bytes, blob: bytes, token: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(FILE_MAGIC):
        raise ValueError("nije šifrovani snimak BRPIS-a")
    n = len(FILE_MAGIC)
    return AESGCM(key).decrypt(blob[n:n + 12], blob[n + 12:], token.encode())


# ---------------------------------------------------------------- FLAC
def encode_flac(audio) -> bytes:
    """float32 mono 16 kHz -> FLAC (16 bit) via PyAV (comes with faster-whisper)."""
    import av
    import numpy as np
    pcm = (np.clip(np.asarray(audio, dtype="float32"), -1.0, 1.0) * 32767).astype("int16")
    buf = io.BytesIO()
    out = av.open(buf, "w", format="flac")
    st = out.add_stream("flac", rate=SAMPLE_RATE)
    st.layout = "mono"
    step = SAMPLE_RATE * 10
    for i in range(0, max(len(pcm), 1), step):
        fr = av.AudioFrame.from_ndarray(pcm[i:i + step][None, :] if len(pcm) else np.zeros((1, 1), "int16"),
                                        format="s16", layout="mono")
        fr.sample_rate = SAMPLE_RATE
        fr.pts = i
        for p in st.encode(fr):
            out.mux(p)
    for p in st.encode(None):
        out.mux(p)
    out.close()
    return buf.getvalue()


def decode_flac(data: bytes):
    """FLAC bytes -> float32 mono 16 kHz."""
    import av
    import numpy as np
    parts = []
    with av.open(io.BytesIO(data), "r", format="flac") as f:
        rs = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in f.decode(audio=0):
            for fr in rs.resample(frame):
                parts.append(fr.to_ndarray().reshape(-1))
        for fr in rs.resample(None):
            parts.append(fr.to_ndarray().reshape(-1))
    pcm = np.concatenate(parts) if parts else np.zeros(0, "int16")
    return (pcm.astype("float32") / 32768.0)


# ---------------------------------------------------------------- capture
@dataclass
class Clip:
    id: int
    token: str
    username: str
    case_id: int | None
    item: str
    created_at: str
    seconds: float
    raw_text: str
    shown_text: str | None
    segments: list
    signed_text: str | None
    exact_text: str | None
    role: str | None
    audio: str
    round_id: int | None
    dept_round_id: int | None = None

    @classmethod
    def from_row(cls, r) -> "Clip":
        try:
            segs = json.loads(r["segments"] or "[]")
        except ValueError:
            segs = []
        return cls(r["id"], r["token"], r["username"], r["case_id"], r["item"], r["created_at"], r["seconds"] or 0.0,
                   r["raw_text"] or "", r["shown_text"], segs, r["signed_text"], r["exact_text"], r["role"],
                   r["audio"], r["round_id"], r.get("dept_round_id"))


def _rows(conn, sql: str, args=()) -> list:
    cur = conn.execute(sql, args)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def clip(conn, clip_id: int) -> Clip | None:
    rows = _rows(conn, "SELECT * FROM dictation_clips WHERE id=?", (clip_id,))
    return Clip.from_row(rows[0]) if rows else None


def store_audio(key: bytes, folder: Path, token: str, audio) -> tuple[str, int]:
    """Encodes (FLAC), encrypts and writes the audio – safe to run in a background thread (no database). Returns
    ('ok', bytes) in the server folder, or ('local', bytes) in this PC's waiting folder when the server folder
    cannot be written (flush_local moves it later)."""
    blob = encrypt(key, encode_flac(audio), token)
    for state, base in (("ok", Path(folder)), ("local", local_dir() / PENDING_DIR)):
        p = clip_path(base, token)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(blob)
            os.replace(tmp, p)
            return state, len(blob)
        except OSError:
            continue
    raise OSError("snimak nije moguće sačuvati ni na serveru ni na ovom računaru")


def new_token() -> str:
    return secrets.token_hex(16)


def worth_keeping(audio) -> bool:
    return audio is not None and len(audio) >= SAMPLE_RATE // 2


def insert_clip(conn, token: str, state: str, size: int, username: str, item: str, seconds: float, raw_text: str,
                shown_text: str | None = None, segments: list | None = None, model: str = "",
                case_id: int | None = None) -> int:
    from . import storage
    segs = [[round(float(a), 2), round(float(b), 2), str(t)] for a, b, t in (segments or [])]
    with conn:
        cur = conn.execute(
            "INSERT INTO dictation_clips (token, username, case_id, item, host, created_at, seconds, bytes, model,"
            " raw_text, shown_text, segments, audio) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (token, username, case_id, item, storage.hostname(), _now(), seconds, size, model,
             raw_text, shown_text, json.dumps(segs, ensure_ascii=False), state))
    return cur.lastrowid


def save_clip(db, username: str, item: str, audio, raw_text: str, shown_text: str | None = None,
              segments: list | None = None, model: str = "", case_id: int | None = None) -> int | None:
    """Stores one final dictation pass (all in one go). None when recording is off or there is nothing to keep."""
    if not recording_enabled(db.conn) or not username or not worth_keeping(audio):
        return None
    token = new_token()
    state, size = store_audio(audio_key(db), audio_dir(db), token, audio)
    return insert_clip(db.conn, token, state, size, username, item, len(audio) / SAMPLE_RATE, raw_text, shown_text,
                       segments, model, case_id)


def attach(conn, clip_ids, case_id: int) -> None:
    """Clips dictated before the case was saved the first time get its id."""
    ids = [int(i) for i in clip_ids if i]
    if ids:
        with conn:
            conn.executemany("UPDATE dictation_clips SET case_id=? WHERE id=? AND case_id IS NULL",
                             [(case_id, i) for i in ids])


def flush_local(db) -> int:
    """Moves audio that waited on this PC (server folder was unreachable) to the server folder."""
    src_dir = local_dir() / PENDING_DIR
    if not src_dir.is_dir():
        return 0
    moved = 0
    keys = audio_keys(db)
    gone = {r[0] for r in db.conn.execute("SELECT token FROM dictation_clips WHERE audio='deleted'")}
    for f in src_dir.glob("*/*.snd"):                    # DA1: deleted elsewhere (training, 30 days): gone here too
        if f.stem in gone:
            try:
                f.unlink()
            except OSError:
                pass
    for r in db.conn.execute("SELECT id, token FROM dictation_clips WHERE audio='local'").fetchall():
        src = clip_path(src_dir, r[1])
        if not src.is_file():
            continue
        dst = clip_path(audio_dir(db), r[1])
        try:
            data = src.read_bytes()
            try:
                plain, used = decrypt_any(keys, data, r[1])
                if used != keys[0]:                      # waited here while the database was encrypted: new key
                    data = encrypt(keys[0], plain, r[1])
            except ValueError:
                pass                                     # moved as it is; load_audio says so if it is unreadable
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, dst)
            src.unlink()
        except OSError:
            break
        with db.conn:
            db.conn.execute("UPDATE dictation_clips SET audio='ok' WHERE id=?", (r[0],))
        moved += 1
    return moved


def load_audio(db, c: Clip):
    """The clip's audio as float32 16 kHz (decrypted); FileNotFoundError when it is gone."""
    for folder in (audio_dir(db), local_dir() / PENDING_DIR):
        p = clip_path(folder, c.token)
        if p.is_file():
            return decode_flac(decrypt_any(audio_keys(db), p.read_bytes(), c.token)[0])
    raise FileNotFoundError(c.token)


def deletable(conn, clip_ids) -> list[int]:
    """Of the clips, the train clips whose audio is no longer needed: the personal round used them (round_id) and
    the department round did too (dept_round_id), or the department model is off. Test clips never."""
    ids = [int(i) for i in clip_ids]
    if not ids:
        return []
    dept = department_enabled(conn)
    out = []
    for k in range(0, len(ids), 500):
        part = ids[k:k + 500]
        out += [r[0] for r in conn.execute(
            f"SELECT id FROM dictation_clips WHERE id IN ({','.join('?' * len(part))}) AND role='train' AND"
            f" round_id IS NOT NULL{'' if not dept else ' AND dept_round_id IS NOT NULL'} AND audio IN ('ok','local')",
            part)]
    return sorted(out)


def all_deletable(conn) -> list[int]:
    """Every train clip whose audio waited only for the other round (deleted at the end of a training run)."""
    ids = [r[0] for r in conn.execute("SELECT id FROM dictation_clips WHERE role='train' AND round_id IS NOT NULL"
                                      " AND audio IN ('ok','local')")]
    return deletable(conn, ids)


def _remove_files(db, token: str) -> bool:
    """Removes the clip's audio from the server folder and this PC's waiting folder; True when no copy is left
    that this PC can see (a file that could not be deleted counts as left)."""
    gone = True
    for folder in (audio_dir(db), local_dir() / PENDING_DIR):
        try:
            clip_path(folder, token).unlink()
        except FileNotFoundError:
            pass
        except OSError:
            gone = False
    return gone


def delete_audio(db, clip_ids) -> int:
    """Deletes the audio files (after a successful round); the text pairs stay in the database. DA1: a clip is
    marked deleted only when its file is really gone; otherwise it stays as it is and is tried again later."""
    n = 0
    for cid in clip_ids:
        r = db.conn.execute("SELECT token, role FROM dictation_clips WHERE id=?", (cid,)).fetchone()
        if not r or r[1] == "test":                       # the test set is never deleted
            continue
        if not _remove_files(db, r[0]):
            continue
        with db.conn:
            db.conn.execute("UPDATE dictation_clips SET audio='deleted', deleted_at=? WHERE id=?", (_now(), cid))
        n += 1
    return n


def expire_unused(db, days: int = UNUSED_DAYS, limit: int = 500, now: datetime | None = None) -> int:
    """DA1: audio of a clip that was not used for training within `days` days is deleted (a case never signed or
    deleted, a text that matched no field, training not run): every clip that is not in the test set and still has
    audio, older than that. A clip waiting on another PC ('local') is left to that PC. Runs at every sign-in
    (a few hundred clips at most each time) and at the end of a training run."""
    cutoff = ((now or datetime.now()) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = db.conn.execute(
        "SELECT id, token, audio FROM dictation_clips WHERE created_at < ? AND audio IN ('ok','local') AND"
        " (role IS NULL OR role <> 'test') ORDER BY id LIMIT ?", (cutoff, int(limit))).fetchall()
    n = 0
    for cid, token, state in rows:
        if state == "local" and not clip_path(local_dir() / PENDING_DIR, token).is_file():
            continue                                     # it waits on another PC; that PC deletes it
        if not _remove_files(db, token):
            continue
        with db.conn:
            db.conn.execute("UPDATE dictation_clips SET audio='deleted', deleted_at=? WHERE id=?", (_now(), cid))
        n += 1
    return n


def discard(db, clip_ids) -> int:
    """Clips of a case that was never saved: audio and row are removed (they can never get a label)."""
    n = 0
    for cid in clip_ids:
        r = db.conn.execute("SELECT token FROM dictation_clips WHERE id=? AND case_id IS NULL", (cid,)).fetchone()
        if not r:
            continue
        for folder in (audio_dir(db), local_dir() / PENDING_DIR):
            try:
                clip_path(folder, r[0]).unlink()
            except OSError:
                pass
        with db.conn:
            db.conn.execute("DELETE FROM dictation_clips WHERE id=?", (cid,))
        n += 1
    return n


# ---------------------------------------------------------------- text alignment
def words(text: str) -> list[str]:
    """Whitespace tokens of a text (as written)."""
    return (text or "").split()


_SYMBOLS = {"×": "puta", "x": "puta", "%": "posto"}


def norm(token: str) -> str:
    """A word for comparing: Latin, lower case, letters and digits only ("×" is said "puta", "%" "posto")."""
    from .dictation import transliterate
    t = token.strip()
    if t in _SYMBOLS:
        return _SYMBOLS[t]
    return "".join(_WORD.findall(transliterate(t).lower()))


def _match(raw: list[str], ref: list[str]) -> difflib.SequenceMatcher:
    return difflib.SequenceMatcher(None, [norm(w) for w in raw], [norm(w) for w in ref], autojunk=False)


def _wer(a: list[str], b: list[str]) -> float:
    """Word error rate of a against b (normalised words); 1.0 for an empty b."""
    a, b = [x for x in (norm(w) for w in a) if x], [x for x in (norm(w) for w in b) if x]
    if not b:
        return 1.0 if a else 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    errors = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            errors += max(i2 - i1, j2 - j1)
    return errors / len(b)


def _index_map(sm: difflib.SequenceMatcher, n_raw: int) -> list[int]:
    """For every raw position 0..n_raw the corresponding position in ref (monotone)."""
    out = [0] * (n_raw + 1)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        for i in range(i1, i2 + 1):
            if i2 > i1:
                out[i] = j1 + round((i - i1) * (j2 - j1) / (i2 - i1))
            else:
                out[i] = j1
        if i2 == i1:                                    # insertion in ref: the next raw word starts after it
            out[i1] = j2
    return out


def region(raw_text: str, ref_text: str) -> tuple[str, float]:
    """The part of the reference that the dictation corresponds to, and how closely they match (1 - WER)."""
    raw, ref = words(raw_text), words(ref_text)
    if not raw or not ref:
        return "", 0.0
    sm = _match(raw, ref)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    if not blocks:
        return "", 0.0
    j1, j2 = blocks[0].b, blocks[-1].b + blocks[-1].size
    i1, i2 = blocks[0].a, blocks[-1].a + blocks[-1].size
    j1 = max(0, j1 - i1)                                 # unmatched words at the edges still belong to the passage
    j2 = min(len(ref), j2 + (len(raw) - i2))
    part = ref[j1:j2]
    return " ".join(part), max(0.0, 1.0 - _wer(raw, part))


def reference(c: Clip) -> tuple[str | None, str]:
    """(text, kind) the clip is measured and trained against: 'exact' typed text, else the matching part of the
    signed text ('signed'), else (None, '')."""
    if c.exact_text and c.exact_text.strip():
        return c.exact_text.strip(), "exact"
    if c.signed_text and c.signed_text.strip():
        part, close = region(c.raw_text, c.signed_text)
        if part and close > 0:
            return part, "signed"
    return None, ""


def closeness(c: Clip) -> float:
    if c.exact_text:
        return 1.0
    if not c.signed_text:
        return 0.0
    return region(c.raw_text, c.signed_text)[1]


@dataclass
class Passage:
    start: float
    end: float
    text: str


def passages(c: Clip) -> list[Passage]:
    """The parts of the clip training may use, with their target text: consecutive Whisper segments whose words
    match the reference closely, merged up to PASSAGE_MAX_SECONDS. No segments (old clip): the whole clip if it is
    short enough."""
    ref_text, kind = reference(c)
    if not ref_text:
        return []
    limit = CLOSE_PASSAGE_EXACT if kind == "exact" else CLOSE_PASSAGE
    segs = [(float(a), float(b), str(t)) for a, b, t in c.segments if float(b) > float(a)]
    if not segs:
        if c.seconds <= PASSAGE_MAX_SECONDS and _wer(words(c.raw_text), words(ref_text)) <= limit:
            return [Passage(0.0, c.seconds, ref_text)]
        return []
    raw, ref = [], words(ref_text)
    bounds = []
    for a, b, t in segs:
        w = words(t)
        bounds.append((len(raw), len(raw) + len(w), a, b))
        raw += w
    sm = _match(raw, ref)
    pos = _index_map(sm, len(raw))
    accepted: list[Passage] = []
    for k, (i1, i2, a, b) in enumerate(bounds):
        j1, j2 = pos[i1], pos[i2]
        if k == len(bounds) - 1:
            j2 = len(ref) if kind == "exact" else j2
        if k == 0 and kind == "exact":
            j1 = 0
        target = ref[j1:j2]
        if not target or _wer(raw[i1:i2], target) > limit:
            accepted.append(None)                        # type: ignore[arg-type]  (breaks a run)
            continue
        accepted.append(Passage(a, b, " ".join(target)))
    out: list[Passage] = []
    cur: Passage | None = None
    for p in accepted:
        if p is None:
            if cur:
                out.append(cur)
            cur = None
            continue
        if cur and p.end - cur.start <= PASSAGE_MAX_SECONDS:
            cur = Passage(cur.start, p.end, f"{cur.text} {p.text}")
        else:
            if cur:
                out.append(cur)
            cur = p if p.end - p.start <= PASSAGE_MAX_SECONDS else None
    if cur:
        out.append(cur)
    return out


def passage_seconds(c: Clip) -> float:
    return sum(p.end - p.start for p in passages(c))


# ---------------------------------------------------------------- labels
def on_signed(conn, case_id: int, answers: dict) -> int:
    """Called by CaseDB.save when a case is signed: every clip of the case gets the signed text of its field
    (a re-signed case: the newest text). A clip of a further number's box of a range case has the item
    "gross_description#3" and gets that box's text (v0.82). Returns how many clips were labelled.

    DA2: it runs inside the sign-out transaction, so it works in a savepoint and never raises: an error in the
    learning is rolled back alone and the signature goes on (the clips simply stay unlabelled)."""
    try:
        conn.execute("SAVEPOINT dictation_learn")
    except Exception:                                    # noqa: BLE001 (never block signing)
        return 0
    try:
        n = _on_signed(conn, case_id, answers)
        conn.execute("RELEASE SAVEPOINT dictation_learn")
        return n
    except Exception:                                    # noqa: BLE001 (never block signing)
        try:
            conn.execute("ROLLBACK TO SAVEPOINT dictation_learn")
            conn.execute("RELEASE SAVEPOINT dictation_learn")
        except Exception:                                # noqa: BLE001
            pass
        return 0


def _on_signed(conn, case_id: int, answers: dict) -> int:
    from . import gross
    rows = conn.execute("SELECT id, item FROM dictation_clips WHERE case_id=?", (case_id,)).fetchall()
    now = _now()
    for cid, item in rows:
        text = gross.box_value(answers, item)
        if isinstance(text, str) and text.strip():
            conn.execute("UPDATE dictation_clips SET signed_text=?, signed_at=? WHERE id=?", (text, now, cid))
            _labelled(conn, cid)
    return len(rows)


def save_exact(conn, clip_id: int, text: str, username: str) -> None:
    """„Treniraj naš model”: the user typed exactly what was said in the clip (only the user's own clip)."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Tekst je prazan.")
    r = conn.execute("SELECT username FROM dictation_clips WHERE id=?", (clip_id,)).fetchone()
    if not r or r[0] != username:
        raise PermissionError("Ovo nije vaš snimak.")
    with conn:
        conn.execute("UPDATE dictation_clips SET exact_text=?, exact_at=? WHERE id=?", (text, _now(), clip_id))
        _labelled(conn, clip_id)


def _labelled(conn, clip_id: int) -> None:
    c = clip(conn, clip_id)
    if c is None:
        return
    if c.role is None:
        assign_role(conn, c)
    if not conn.execute("SELECT counted FROM dictation_clips WHERE id=?", (clip_id,)).fetchone()[0]:
        count_words(conn, c)


def seconds_by_role(conn, username: str) -> dict:
    out = {"test": 0.0, "train": 0.0, "labelled": 0.0, "exact": 0.0}
    for role, ex, sec in conn.execute(
            "SELECT role, exact_text IS NOT NULL, SUM(seconds) FROM dictation_clips WHERE username=? AND role IS NOT"
            " NULL GROUP BY role, exact_text IS NOT NULL", (username,)):
        out[role] = out.get(role, 0.0) + (sec or 0.0)
        out["labelled"] += sec or 0.0
        if ex:
            out["exact"] += sec or 0.0
    return out


def assign_role(conn, c: Clip) -> str | None:
    """Once per clip, for good: test (stable test set of the user) or train. A clip with only signed text goes to the
    test set only if it matches it well (CLOSE_CLIP), so that the test measures the voice, not the editing."""
    ref, kind = reference(c)
    if not ref:
        return None
    s = seconds_by_role(conn, c.username)
    test, labelled = s["test"], s["labelled"] + c.seconds
    fits = test + c.seconds <= TEST_MAX_SECONDS and c.seconds <= 600
    good = kind == "exact" or closeness(c) >= CLOSE_CLIP
    share = TEST_SHARE_EXACT if kind == "exact" else TEST_SHARE_SIGNED
    role = "test" if fits and good and (test < TEST_START_SECONDS or test < share * labelled) else "train"
    conn.execute("UPDATE dictation_clips SET role=? WHERE id=? AND role IS NULL", (role, c.id))
    c.role = role
    return role


# ---------------------------------------------------------------- learning without training: words, corrections
def _pairs(raw_text: str, ref_text: str):
    """Aligned word pairs (whisper, signed) of a clip; ('', w) or (w, '') for missing / extra words."""
    raw = [w for w in (norm(x) for x in words(raw_text)) if w]
    ref = [w for w in (norm(x) for x in words(ref_text)) if w]
    sm = difflib.SequenceMatcher(None, raw, ref, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                yield raw[i1 + k], ref[j1 + k]
        elif tag == "replace" and i2 - i1 == j2 - j1:
            for k in range(i2 - i1):
                yield raw[i1 + k], ref[j1 + k]
        else:
            for w in raw[i1:i2]:
                yield w, ""
            for w in ref[j1:j2]:
                yield "", w


# C59 (code review 22 Dec 2026, coordinator's design): a learned correction never touches a side or position word,
# a negation or affirmation, a number, a unit or a grade or stage. Such pairs are never learned, and pairs of that
# kind learned before this rule are ignored. Forms are matched by stem; words are compared as norm() gives them,
# with and without the Serbian diacritics (Whisper sometimes writes „cetiri” for „četiri”).
PROTECTED_SIDE_STEMS = ("lev", "desn", "gornj", "donj", "predn", "zadnj", "proksimal", "distal", "medijal",
                        "lateral", "bilateral", "obostr", "ipsilateral", "kontralateral", "cirkumferent", "radijal",
                        "kranijal", "kaudal", "centraln", "periferi", "unutras", "spolj", "sredn", "povrsn",
                        "dubok", "dublj", "vis", "niz", "anterior", "posterior", "superior", "inferior")
PROTECTED_WORDS = {
    # negations and affirmations
    "ne", "nije", "nisu", "nisam", "nismo", "niste", "nisi", "nema", "nemaju", "nemamo", "bez", "neće", "nece", "ni",
    "niti", "nikad", "nikada", "da", "jeste", "jesu", "jesam", "jesmo", "je", "ima", "imaju", "sa", "s", "uz",
    "postoji", "postoje", "nepostoji",
    # number words
    "nula", "jedan", "jedna", "jedno", "jednog", "jednom", "jedne", "dva", "dve", "dvije", "dvoje", "tri", "troje",
    "četiri", "cetiri", "pet", "šest", "sest", "sedam", "osam", "devet", "deset", "jedanaest", "dvanaest",
    "trinaest", "četrnaest", "cetrnaest", "petnaest", "šesnaest", "sesnaest", "sedamnaest", "osamnaest",
    "devetnaest", "dvadeset", "trideset", "četrdeset", "cetrdeset", "pedeset", "šezdeset", "sezdeset",
    "sedamdeset", "osamdeset", "devedeset", "sto", "stotinu", "dvesta", "dvjesta", "trista", "četiristo",
    "cetiristo", "petsto", "šeststo", "seststo", "sedamsto", "osamsto", "devetsto", "hiljadu", "hiljada", "pola",
    "polovina", "koma", "zarez", "celih", "cela", "ceo", "puta", "iks", "posto", "procenat", "procenta", "procenata",
    "promil", "promila",
    # units
    "cm", "mm", "m", "g", "gr", "kg", "mg", "ml", "l", "dl", "µm", "um", "cm2", "mm2", "cm3", "mm3", "x",
    "centimetar", "centimetra", "centimetara", "centimetre", "santimetara", "milimetar", "milimetra",
    "milimetara", "milimetre", "mikrometar", "mikrometra", "mikrometara", "mikron", "mikrona", "metar", "metra",
    "gram", "grama", "grami", "kilogram", "kilograma", "miligram", "miligrama", "mililitar", "mililitra",
    "mililitara", "litar", "litra", "litara", "stepen", "stepena", "stepeni",
    # grades and stages
    "g", "gx", "pt", "pn", "pm", "ypt", "ypn", "rpt", "ct", "cn", "cm", "tis", "ptis", "is", "mi", "figo", "isup",
    "who", "gleason", "nottingham", "fuhrman", "bloom", "richardson", "tnm", "ajcc",
}
PROTECTED_STEMS = ("negativ", "pozitiv", "prisut", "odsut", "nijed", "nikak", "nijedn",       # negation / affirmation
                   "grad", "stadij", "stepen", "skor", "score", "gleason", "figo")              # grade and stage
_ORDINAL = re.compile(r"(prv|drug|tre[cć]|[cč]etvrt|pet|[sš]est|sedm|osm|devet|deset|stot)(i|a|o|e|og|oga|oj|om|"
                      r"ome|im|ih|u|ima)$")
_ROMAN = re.compile(r"(?=[ivxlc])(c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$")
_STAGE = re.compile(r"(y|r|a|m)?(p|c|yp|yc)?[tnm](x|is|mi|[0-4].*)?$")
_FOLD = str.maketrans("čćšžđ", "ccszd")


def protected(word: str) -> bool:
    """True for a word a learned correction must never replace or produce (C59): side and position words,
    negations and affirmations, numbers (digits, number words, ordinals, Roman numerals), units, grades and
    stages. `word` as norm() gives it; anything with a digit counts as a number."""
    w = norm(word) if word else ""
    if not w:
        return False
    for v in {w, w.translate(_FOLD)}:
        if any(ch.isdigit() for ch in v) or v in PROTECTED_WORDS or v.startswith(PROTECTED_SIDE_STEMS) \
                or v.startswith(PROTECTED_STEMS) or _ORDINAL.match(v) or _ROMAN.match(v) or _STAGE.match(v):
            return True
    return False


def learnable(wrong: str, right: str) -> bool:
    """Whether Whisper's `wrong` may ever be replaced by the signed `right` (neither word is protected)."""
    return bool(wrong) and bool(right) and wrong != right and not protected(wrong) and not protected(right)


def count_words(conn, c: Clip) -> None:
    """Adds the clip's aligned words to the user's statistics (once per clip)."""
    ref, _kind = reference(c)
    if not ref:
        return
    up_w = ("INSERT INTO dictation_words (username, word, seen, signed, missed) VALUES (?,?,?,?,?)"
            " ON CONFLICT(username, word) DO UPDATE SET seen=seen+excluded.seen, signed=signed+excluded.signed,"
            " missed=missed+excluded.missed")
    up_s = ("INSERT INTO dictation_subs (username, wrong, right, n) VALUES (?,?,?,1)"
            " ON CONFLICT(username, wrong, right) DO UPDATE SET n=n+1")
    u = c.username
    for hyp, gold in _pairs(c.raw_text, ref):
        if hyp and gold:
            conn.execute(up_w, (u, hyp, 1, 0, 0))
            conn.execute(up_w, (u, gold, 0, 1, int(hyp != gold)))
            if learnable(hyp, gold):                     # C59: never a side word, negation, number, unit, grade
                conn.execute(up_s, (u, hyp, gold))
        elif gold:
            conn.execute(up_w, (u, gold, 0, 1, 1))
    conn.execute("UPDATE dictation_clips SET counted=1 WHERE id=?", (c.id,))


def fixes(conn, username: str, include_off: bool = False) -> list[dict]:
    """Corrections learned for the user: Whisper wrote `wrong` at least FIX_MIN_COUNT times, and in at least
    FIX_MIN_SHARE of the times it wrote it the user signed `right` there."""
    rows = conn.execute(
        "SELECT s.wrong, s.right, s.n, w.seen, EXISTS (SELECT 1 FROM dictation_fix_off o WHERE o.username=s.username"
        " AND o.wrong=s.wrong) FROM dictation_subs s JOIN dictation_words w ON w.username=s.username AND"
        " w.word=s.wrong WHERE s.username=? AND s.n>=? ORDER BY s.n DESC", (username, FIX_MIN_COUNT)).fetchall()
    out, seen = [], set()
    for wrong, right, n, total, off in rows:
        if not learnable(wrong, right):                  # C59: pairs learned before the rule are ignored
            continue
        if wrong in seen or not total or n / total < FIX_MIN_SHARE:
            continue
        seen.add(wrong)
        if off and not include_off:
            continue
        out.append({"wrong": wrong, "right": right, "n": n, "seen": total, "enabled": not off})
    return out


def set_fix_enabled(conn, username: str, wrong: str, enabled: bool) -> None:
    with conn:
        if enabled:
            conn.execute("DELETE FROM dictation_fix_off WHERE username=? AND wrong=?", (username, wrong))
        else:
            conn.execute("INSERT OR IGNORE INTO dictation_fix_off (username, wrong) VALUES (?,?)", (username, wrong))


def apply_fixes(text: str, fix_list: list[dict]) -> str:
    """Replaces whole words (any case; the replacement takes the capital letter of the original)."""
    return apply_fixes_detailed(text, fix_list)[0]


def apply_fixes_detailed(text: str, fix_list: list[dict]) -> tuple[str, list[dict]]:
    """(text with the corrections, the corrections applied): each applied one as {"start", "end" (in the new text),
    "original" (as Whisper wrote it), "replacement", "wrong", "right"}, so the user can see and undo it (C59).
    A pair with a protected word is never applied, whatever the list says."""
    if not text or not fix_list:
        return text, []
    table = {f["wrong"]: f["right"] for f in fix_list if learnable(f.get("wrong", ""), f.get("right", ""))}
    if not table:
        return text, []
    from .dictation import transliterate
    out, applied, pos = [], [], 0
    for m in re.finditer(r"[^\W\d_]+", text):
        w = m.group(0)
        key = "".join(_WORD.findall(transliterate(w).lower()))
        new = table.get(key)
        if new is None:
            continue
        if w[:1].isupper():
            new = new[:1].upper() + new[1:]
        out.append(text[pos:m.start()])
        start = sum(len(p) for p in out)
        out.append(new)
        applied.append({"start": start, "end": start + len(new), "original": w, "replacement": new,
                        "wrong": key, "right": table[key]})
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), applied


def terms(conn, username: str | None, limit: int = 40) -> list[str]:
    """Words for Whisper's prompt: first the user's signed words Whisper missed most, then the user's most signed
    words, then the department's; long content words only (TERM_MIN_LEN), terms of the MKB-10 glossary first."""
    glossary = set()
    try:
        for (t,) in conn.execute("SELECT term FROM wording_terms"):
            glossary.update(norm(w) for w in str(t).split())
    except Exception:                                    # noqa: BLE001 (no wording tables)
        pass
    out: list[str] = []

    def add(rows):
        for (w,) in rows:
            if len(out) >= limit:
                return
            if len(w) >= TERM_MIN_LEN and not w.isdigit() and w not in FUNCTION_WORDS and w not in out:
                out.append(w)
    if username:
        add(conn.execute("SELECT word FROM dictation_words WHERE username=? AND missed>0 ORDER BY missed DESC,"
                         " signed DESC LIMIT 200", (username,)))
        add(conn.execute("SELECT word FROM dictation_words WHERE username=? AND signed>=3 ORDER BY signed DESC"
                         " LIMIT 400", (username,)))
    rows = conn.execute("SELECT word, SUM(missed), SUM(signed) FROM dictation_words GROUP BY word HAVING SUM(signed)>=3"
                        " ORDER BY SUM(missed) DESC, SUM(signed) DESC LIMIT 400").fetchall()
    add([(w,) for w, _m, _s in sorted(rows, key=lambda r: (r[0] not in glossary, -r[1], -r[2]))])
    return out


@dataclass
class UserContext:
    """What a dictation PC uses for the signed-in user: words for the prompt and the corrections."""
    username: str | None = None
    terms: tuple = ()
    fixes: tuple = ()


def user_context(conn, username: str | None) -> UserContext:
    if not username:
        return UserContext()
    try:
        return UserContext(username, tuple(terms(conn, username)), tuple(fixes(conn, username)))
    except Exception:                                    # noqa: BLE001 (older database, locked share: plain dictation)
        return UserContext(username)


# ---------------------------------------------------------------- „Treniraj naš model”
def clips_to_type(conn, username: str, limit: int = 200) -> list[Clip]:
    """The user's clips with audio and without exact text: first the test set, then the newest."""
    rows = _rows(conn, "SELECT * FROM dictation_clips WHERE username=? AND exact_text IS NULL AND audio IN ('ok',"
                       " 'local') ORDER BY (role='test') DESC, created_at DESC LIMIT ?", (username, limit))
    return [Clip.from_row(r) for r in rows]


def proposal(c: Clip) -> str:
    """Starting text for typing the exact dictation: the matching part of the signed text, else Whisper's."""
    if c.signed_text:
        part, close = region(c.raw_text, c.signed_text)
        if part and close >= 0.5:
            return part
    return c.shown_text or c.raw_text


# ---------------------------------------------------------------- status for the Administrator
def waiting(conn) -> list[dict]:
    """Per user: audio waiting for training (h), of it labelled (h), test set (h), exact (h), last round, model."""
    out = []
    users = [r[0] for r in conn.execute("SELECT DISTINCT username FROM dictation_clips ORDER BY username")]
    for u in users:
        def sec(where, args=()):
            v = conn.execute(f"SELECT COALESCE(SUM(seconds),0) FROM dictation_clips WHERE username=? AND {where}",
                             (u, *args)).fetchone()[0]
            return float(v or 0.0)
        last = conn.execute("SELECT finished_at, status FROM dictation_rounds WHERE username=? AND status<>'running'"
                            " ORDER BY id DESC LIMIT 1", (u,)).fetchone()
        model = conn.execute("SELECT version, wer FROM dictation_models WHERE username=? AND status='current'",
                             (u,)).fetchone()
        out.append({
            "username": u,
            "waiting_h": sec("audio IN ('ok','local') AND (role IS NULL OR role='train')") / 3600,
            "ready_h": sec("audio IN ('ok','local') AND role='train'") / 3600,
            "unsigned_h": sec("audio IN ('ok','local') AND role IS NULL") / 3600,
            "test_h": sec("role='test'") / 3600,
            "exact_h": sec("exact_text IS NOT NULL") / 3600,
            "stored_mb": (conn.execute("SELECT COALESCE(SUM(bytes),0) FROM dictation_clips WHERE username=? AND"
                                       " audio IN ('ok','local')", (u,)).fetchone()[0] or 0) / 1e6,
            "last_round": last[0] if last else None,
            "last_status": last[1] if last else None,
            "version": model[0] if model else None,
            "wer": model[1] if model else None,
        })
    return out


def due(conn, now: datetime | None = None) -> bool:
    """Whether a round should run now: requested by hand, or the interval passed since the last round."""
    if _setting(conn, S_REQUEST):
        return True
    last = _setting(conn, S_LAST)
    if not last:
        return conn.execute("SELECT 1 FROM dictation_clips WHERE role='train' AND audio IN ('ok','local') LIMIT 1"
                            ).fetchone() is not None
    try:
        t = datetime.fromisoformat(last)
    except ValueError:
        return True
    return (now or datetime.now()) - t >= timedelta(days=interval_days(conn)) - timedelta(hours=2)


def overdue_warning(conn, now: datetime | None = None) -> str | None:
    """For the Administrator: a round has not run for longer than the interval (+2 days) and audio waits."""
    now = now or datetime.now()
    hours, mb = conn.execute("SELECT COALESCE(SUM(seconds),0)/3600.0, COALESCE(SUM(bytes),0)/1e6 FROM dictation_clips"
                             " WHERE audio IN ('ok','local') AND (role IS NULL OR role='train')").fetchone()
    if not hours:
        return None
    last = _setting(conn, S_LAST)
    first = conn.execute("SELECT MIN(created_at) FROM dictation_clips WHERE audio IN ('ok','local') AND"
                         " (role IS NULL OR role='train')").fetchone()[0]
    since = last or first
    try:
        t = datetime.fromisoformat(since) if since else now
    except ValueError:
        t = now
    limit = timedelta(days=interval_days(conn) + OVERDUE_GRACE_DAYS)
    if now - t < limit:
        return None
    when = f"poslednja obuka {t:%d.%m.%Y.}" if last else "obuka još nije pokrenuta"
    return (f"Obuka modela diktata kasni ({when}). Čeka {hours:.1f} h snimaka ({mb:,.0f} MB). Proverite računar za "
            "obuku (zadatak „Obuka diktata”) ili pokrenite obuku ručno: Podešavanja → Učenje diktata.")


def request_round(conn, username: str) -> None:
    with conn:
        _set(conn, S_REQUEST, f"{_now()}|{username}")


def requested(conn) -> str | None:
    return _setting(conn, S_REQUEST)
