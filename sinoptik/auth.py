"""Users, passwords and permissions (no Qt here, so it can be tested on its own).

Passwords are stored only as salted scrypt hashes (Python standard library). At least 10 characters;
5 wrong attempts lock the account for 5 minutes; new users and reset passwords must be changed at
the first sign-in. Windows sign-in: a user linked to a Windows account is signed in without the
Sinoptik password, but finalizing (signing) a report always asks for the Sinoptik password.
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

MIN_PASSWORD = 10
MAX_ATTEMPTS = 5
LOCK_MINUTES = 5
AUTO_LOCK_MINUTES = 15

ROLES = {"admin": "Administrator", "pathologist": "Patolog", "resident": "Specijalizant",
         "readonly": "Samo čitanje"}

# action -> roles allowed; "reopen_own" = pathologist may reopen cases they finalized
PERMISSIONS = {
    "read": {"admin", "pathologist", "resident", "readonly"},
    "edit": {"admin", "pathologist", "resident"},
    "finalize": {"admin", "pathologist"},
    "reopen": {"admin"},
    "reopen_own": {"pathologist"},
    "delete": {"admin"},
    "manage": {"admin"},
    "search": {"admin"},          # Pretraga (variables, report text, export): administrator only (v0.32)
}

USERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name       TEXT NOT NULL,
    title           TEXT,                 -- dr, prof. dr ...
    role            TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    windows_account TEXT COLLATE NOCASE,
    active          INTEGER NOT NULL DEFAULT 1,
    must_change     INTEGER NOT NULL DEFAULT 1,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    last_signin     TEXT,
    created_at      TEXT NOT NULL
);
"""


@dataclass
class User:
    id: int
    username: str
    full_name: str
    title: str
    role: str
    windows_account: str
    active: bool
    must_change: bool

    @property
    def display(self) -> str:
        return f"{self.title} {self.full_name}".strip()

    @property
    def role_label(self) -> str:
        return ROLES.get(self.role, self.role)

    def can(self, action: str) -> bool:
        return self.role in PERMISSIONS.get(action, set())


class AuthError(Exception):
    pass


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 2 ** 14, 8, 1
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, dk = stored.split("$")
        test = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r),
                              p=int(p), dklen=len(base64.b64decode(dk)))
        return hmac.compare_digest(test, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Lozinka mora imati najmanje {MIN_PASSWORD} znakova.")


def windows_account() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return ""


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


# ---------------------------------------------------------------- user store
class Users:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        conn.executescript(USERS_SCHEMA)

    def _row(self, r) -> User | None:
        if r is None:
            return None
        return User(r["id"], r["username"], r["full_name"], r["title"] or "", r["role"],
                    r["windows_account"] or "", bool(r["active"]), bool(r["must_change"]))

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def all(self) -> list[User]:
        return [self._row(r) for r in self.conn.execute("SELECT * FROM users ORDER BY active DESC, full_name")]

    def get(self, username: str) -> User | None:
        return self._row(self.conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone())

    def by_id(self, uid: int) -> User | None:
        return self._row(self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())

    def by_windows(self, account: str) -> User | None:
        if not account:
            return None
        return self._row(self.conn.execute(
            "SELECT * FROM users WHERE windows_account=? AND active=1", (account,)).fetchone())

    def create(self, username: str, full_name: str, role: str, password: str, title: str = "",
               windows_account: str = "", must_change: bool = True) -> User:
        username = username.strip()
        if not username or not full_name.strip():
            raise AuthError("Korisničko ime i ime i prezime su obavezni.")
        if role not in ROLES:
            raise AuthError(f"Nepoznata uloga: {role}")
        check_password_rules(password)
        if self.get(username):
            raise AuthError(f"Korisnik „{username}” već postoji.")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO users (username, full_name, title, role, password_hash, windows_account, must_change,"
                " created_at) VALUES (?,?,?,?,?,?,?,?)",
                (username, full_name.strip(), title.strip(), role, hash_password(password),
                 windows_account.strip() or None, int(must_change), _now().isoformat()))
        return self.by_id(cur.lastrowid)

    def update(self, user_id: int, **fields) -> None:
        allowed = {"full_name", "title", "role", "windows_account", "active"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if "role" in sets and sets["role"] not in ROLES:
            raise AuthError(f"Nepoznata uloga: {sets['role']}")
        if ("role" in sets and sets["role"] != "admin") or sets.get("active") in (0, False):
            others = self.conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id!=?",
                                       (user_id,)).fetchone()[0]
            me = self.by_id(user_id)
            if me and me.role == "admin" and me.active and others == 0:
                raise AuthError("Mora postojati bar jedan aktivan administrator.")
        if not sets:
            return
        with self.conn:
            self.conn.execute(f"UPDATE users SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                              (*sets.values(), user_id))

    def set_password(self, user_id: int, password: str, must_change: bool = False) -> None:
        check_password_rules(password)
        with self.conn:
            self.conn.execute("UPDATE users SET password_hash=?, must_change=?, failed_attempts=0, locked_until=NULL"
                              " WHERE id=?", (hash_password(password), int(must_change), user_id))

    def authenticate(self, username: str, password: str) -> User:
        """Raises AuthError with a message for the user; counts failed attempts and locks."""
        r = self.conn.execute("SELECT * FROM users WHERE username=?", (username.strip(),)).fetchone()
        if r is None or not r["active"]:
            raise AuthError("Pogrešno korisničko ime ili lozinka.")
        if r["locked_until"] and datetime.fromisoformat(r["locked_until"]) > _now():
            mins = max(1, int((datetime.fromisoformat(r["locked_until"]) - _now()).total_seconds() // 60) + 1)
            raise AuthError(f"Nalog je privremeno zaključan zbog pogrešnih pokušaja. Pokušajte za {mins} min.")
        if not verify_password(password, r["password_hash"]):
            fails = r["failed_attempts"] + 1
            locked = (_now() + timedelta(minutes=LOCK_MINUTES)).isoformat() if fails >= MAX_ATTEMPTS else None
            with self.conn:
                self.conn.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                                  (0 if locked else fails, locked, r["id"]))
            if locked:
                raise AuthError(f"Previše pogrešnih pokušaja – nalog je zaključan {LOCK_MINUTES} minuta.")
            raise AuthError("Pogrešno korisničko ime ili lozinka.")
        with self.conn:
            self.conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL, last_signin=? WHERE id=?",
                              (_now().isoformat(), r["id"]))
        return self._row(r)

    def windows_signin(self, account: str | None = None) -> User | None:
        u = self.by_windows(account if account is not None else windows_account())
        if u and not u.must_change:
            with self.conn:
                self.conn.execute("UPDATE users SET last_signin=? WHERE id=?", (_now().isoformat(), u.id))
            return u
        return None


def signature_line(user: User, at: datetime | None = None) -> str:
    at = at or _now()
    return f"Elektronski potpisao: {user.display}, {at:%d.%m.%Y. %H:%M}"


def prepared_line(user: User) -> str:
    return f"Pripremio: {user.display} ({user.role_label.lower()})"
