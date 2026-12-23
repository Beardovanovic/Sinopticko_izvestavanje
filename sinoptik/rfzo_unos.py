"""RFZO 4a-2: „RFZO unos” – the codes of the sheet go into BIRPIS by copy and paste, one at a time. No Qt here.

The technician picks a workplace and a day (or a PH number); the panel lists the case's codes, and the top line is
the next thing to paste. BRPIS puts it on the Windows clipboard with delayed rendering (ui/rfzo_unos.py): the text
is produced only when a program asks for it, which is the moment something pastes it. At that moment BRPIS reads
which window is in front; the line counts as entered only when that window is BIRPIS (its title contains the
Administrator's text, „BIRPIS” unless changed, ignoring case; optionally the program file name too). Pasted
anywhere else (a clipboard history tool, another program) the line stays and the panel says so.

BIRPIS is a Windows program with a quantity field per code (Bojan, 2 Dec 2026), so each code is pasted once and
the quantity is the next paste; the Administrator can switch the quantity step off. After every confirmed paste
the next one is put on the clipboard by itself, so the technician only presses Ctrl+V in BIRPIS again and again.
When a case has nothing left it is marked „uneto u BIRPIS” (rfzo.mark_entered) and the panel moves to the next
case. A correction (the case changed after it was entered) pastes only what was added; what was taken away is shown
to remove by hand. Honest limit: BRPIS knows the text was pasted into the BIRPIS window, not that BIRPIS saved it;
„Vrati poslednju” puts a line back when BIRPIS refused it.
"""
from __future__ import annotations

import ntpath
import os
import sys
from dataclasses import dataclass, field

from . import rfzo as R

TITLE = "RFZO unos"
TITLE_KEY = "rfzo_birpis_title"       # settings: text the BIRPIS window title contains
EXE_KEY = "rfzo_birpis_exe"           # settings: optional program file name of BIRPIS (birpis.exe)
QTY_KEY = "rfzo_qty_step"             # settings: '1' = after a code its quantity is pasted, '0' = codes only
DEFAULT_TITLE = "BIRPIS"


# ---------------------------------------------------------------- settings
def _get(conn, key: str, default: str) -> str:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] is not None else default


def settings(conn) -> dict:
    return dict(title=_get(conn, TITLE_KEY, DEFAULT_TITLE), exe=_get(conn, EXE_KEY, ""),
                quantity=_get(conn, QTY_KEY, "1") == "1")


def save_settings(conn, user, title: str, exe: str, quantity: bool) -> None:
    R._require(user, "manage", "Podešavanja za unos u BIRPIS menja administrator.")
    title = " ".join((title or "").split())
    if not title:
        raise R.RfzoError("Upišite deo naslova prozora BIRPIS-a (na primer BIRPIS).")
    exe = ntpath.basename((exe or "").strip())          # C:\…\birpis.exe -> birpis.exe (also on Linux)
    with conn:
        conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                         [(TITLE_KEY, title), (EXE_KEY, exe), (QTY_KEY, "1" if quantity else "0")])


# ---------------------------------------------------------------- the window in front
def foreground() -> tuple[str, str]:
    """(title, program file name) of the window in front; ('', '') where it cannot be read (not Windows)."""
    if sys.platform != "win32":
        return "", ""
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    exe = ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        try:
            size = wintypes.DWORD(1024)
            path = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
                exe = os.path.basename(path.value)
        finally:
            kernel32.CloseHandle(h)
    return buf.value, exe


def is_birpis(title: str, exe: str, cfg: dict) -> bool:
    t = (cfg.get("title") or DEFAULT_TITLE).lower()
    if t and t in (title or "").lower():
        return True
    e = (cfg.get("exe") or "").lower()
    return bool(e) and e == (exe or "").lower()


# ---------------------------------------------------------------- one case
@dataclass
class Step:
    code: str
    name: str
    count: int
    part: str                          # code | qty: what this paste puts in
    pasted_at: str | None = None

    def text(self) -> str:
        return self.code if self.part == "code" else str(self.count)

    def label(self) -> str:
        return (f"{self.code} – {self.name}" if self.part == "code" else f"količina {self.count} ({self.code})")


@dataclass
class CaseQueue:
    """The pastes of one case at one workplace, in order; done ones move to `done`."""
    case_number: str
    patient_id: str
    todo: list[Step] = field(default_factory=list)
    done: list[Step] = field(default_factory=list)
    remove: list[tuple[str, str, int]] = field(default_factory=list)   # (code, name, how many) to take out by hand
    range: str = ""                   # 4c: a Pregled code for the whole range sits under its first number
    target: dict = field(default_factory=dict)   # RF1: the codes BIRPIS holds once every line is pasted (stored)

    @property
    def next(self) -> Step | None:
        return self.todo[0] if self.todo else None

    def finished(self) -> bool:
        return not self.todo

    def skip(self) -> None:
        """„Preskoči”: the next line goes to the end (a code with its quantity together)."""
        if len(self.todo) < 2:
            return
        first = [self.todo.pop(0)]
        if first[0].part == "code" and self.todo and self.todo[0].part == "qty" and self.todo[0].code == first[0].code:
            first.append(self.todo.pop(0))
        self.todo.extend(first)

    def taken(self, at: str) -> Step:
        """The next line was pasted into BIRPIS."""
        s = self.todo.pop(0)
        s.pasted_at = at
        self.done.append(s)
        return s

    def undo(self, index: int | None = None) -> Step | None:
        """„Vrati poslednju” (or the line `index` of `done`): back to the top of the list."""
        if not self.done:
            return None
        s = self.done.pop(len(self.done) - 1 if index is None else index)
        s.pasted_at = None
        self.todo.insert(0, s)
        return s


def queue_for(row: dict, quantity: bool, all_codes: dict | None = None, names: dict | None = None) -> CaseQueue:
    """The pastes of a sheet row (rfzo.sheet). A correction: only what was added since it was entered.
    all_codes: the case's totals at the workplace over every day (corrections compare with those)."""
    now = all_codes if all_codes is not None else {c["code"]: c["count"] for c in row["codes"]}
    names = dict(names or {}, **{c["code"]: c["name"] for c in row["codes"]})
    was = row["entered"]["codes"] if row.get("entered") else {}
    q = CaseQueue(row["case_number"], row.get("patient_id") or "", range=row.get("range") or "",
                  target={k: v for k, v in now.items() if v})
    for code in sorted(set(now) | set(was)):
        diff = now.get(code, 0) - was.get(code, 0)
        name = names.get(code, "")
        if diff > 0:
            q.todo.append(Step(code, name, diff, "code"))
            if quantity:
                q.todo.append(Step(code, name, diff, "qty"))
        elif diff < 0:
            q.remove.append((code, name, -diff))
    return q


def day_queues(conn, workplace: str, date_from: str, date_to: str, quantity: bool) -> list[CaseQueue]:
    """The cases of the sheet still to enter (new or changed), each with its pastes."""
    rows = [r for r in R.sheet(conn, workplace, date_from, date_to) if not r["entered"] or r["changed"]]
    totals = case_totals(conn, workplace, [r["case_number"] for r in rows if r["entered"]])
    names = R.code_names(conn)
    return [queue_for(r, quantity, totals.get(r["case_number"], {}) if r["entered"] else None, names) for r in rows]


def case_totals(conn, workplace: str, numbers) -> dict:
    wanted, out = set(numbers), {}
    if not wanted:
        return out
    for x in R.lines(conn, R.events(conn, wanted)):      # v0.156.0 (RF3): only these cases
        if x["workplace"] == workplace and x["case_number"] in wanted:
            t = out.setdefault(x["case_number"], {})
            t[x["code"]] = t.get(x["code"], 0) + x["count"]
    return out
