"""Which documents the program stores and opens (no Qt here).

Code review v0.152.1, finding E1 (v0.155.0): the documents kept in the database – EQA round documents, safety data
sheets of chemicals, SOP versions – were opened with whatever program Windows has for their extension, and „Sve
datoteke (*)” let anyone store a „nalaz.pdf.exe” or a „.bat” that then ran on the PC of whoever opened it.

Now (the coordinator's design): a document may be PDF, DOCX, XLSX, PNG, JPG, TIFF or TXT only (TIFF because the
EQA window used to offer it). Anything else is refused when it is added, with a message in Serbian, and an older
stored document of another type is not opened from the program (it can still be saved to disk with „Sačuvaj…”).
The content must match the extension (a PDF starts with %PDF, a DOCX or XLSX is a zip, a PNG, JPG and TIFF have
their signatures, a TXT has no zero bytes and is not a program), so a renamed program is not opened either. DOCX and XLSX cannot hold macros (DOCM and XLSM are not on
the list). The copy that a viewer opens goes into one folder of the PC's temporary folder and is deleted when the
program closes (older copies that a viewer still held then are deleted the next time a document is opened).
SOP versions keep their stricter rule (PDF or DOCX, sop.check_document).
"""
from __future__ import annotations

import atexit
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF",),
    ".docx": (b"PK\x03\x04",),
    ".xlsx": (b"PK\x03\x04",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".tif": (b"II*\x00", b"MM\x00*"),              # the EQA window used to offer TIFF: old documents keep opening
    ".tiff": (b"II*\x00", b"MM\x00*"),
    ".txt": (),                                   # any text: checked by _is_text
}
KINDS_TEXT = "PDF, DOCX, XLSX, PNG, JPG, TIFF ili TXT"
FILTER = "Dokumenti (*.pdf *.docx *.xlsx *.png *.jpg *.jpeg *.tif *.tiff *.txt)"
TEMP_DIR = "BRPIS-dokumenti"
KEEP_SECONDS = 24 * 3600                          # an older copy left behind (a viewer held it) goes at the next open
_PROGRAMS = (b"MZ", b"#!", b"\x7fELF")            # a Windows or Linux program renamed to .txt


class DocumentError(ValueError):
    """A document the program does not store or open; the message is for the user."""


def kind(name: str) -> str | None:
    """The allowed extension of a file name (lower case), or None. Only the last extension counts:
    „nalaz.pdf.exe” is an .exe."""
    ext = Path(str(name or "")).suffix.lower()
    return ext if ext in SIGNATURES else None


def _is_text(data: bytes) -> bool:
    head = data[:65536]
    return b"\x00" not in head and not head.startswith(_PROGRAMS)


def check(name: str, data: bytes) -> str:
    """The extension when `name` and `data` are a document the program may store and open; DocumentError
    otherwise."""
    ext = kind(name)
    if ext is None:
        shown = Path(str(name or "")).suffix or "bez nastavka"
        raise DocumentError(f"Dokument mora biti {KINDS_TEXT} (izabrana datoteka: {shown}). Druge vrste datoteka se "
                            "ne čuvaju u programu, jer bi se mogle pokrenuti na računaru onoga ko ih otvori.")
    if not data:
        raise DocumentError("Dokument je prazan.")
    sig = SIGNATURES[ext]
    if (sig and not data.startswith(sig)) or (not sig and not _is_text(data)):
        raise DocumentError(f"Sadržaj datoteke ne odgovara vrsti {ext[1:].upper()} – datoteka se ne čuva i ne "
                            "otvara.")
    return ext


def safe_name(name: str) -> str:
    """The last part of a path, without characters Windows refuses in a file name."""
    base = re.split(r"[\\/]", str(name or ""))[-1]
    base = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base).strip(" .")
    return base or "dokument"


def temp_root() -> Path:
    """%TEMP%\\BRPIS-dokumenti (tests replace it)."""
    return Path(tempfile.gettempdir()) / TEMP_DIR


def open_copy(name: str, data: bytes) -> Path:
    """Checks the document and writes the copy a viewer opens; DocumentError when it must not be opened, OSError
    when it cannot be written."""
    check(name, data)
    root = temp_root()
    _sweep(root, KEEP_SECONDS)
    folder = root / uuid.uuid4().hex[:12]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / safe_name(name)
    path.write_bytes(data)
    _register_cleanup()
    return path


def _sweep(root: Path, older_than: float) -> None:
    """Deletes the copies older than `older_than` seconds (0: all); a copy still open in a viewer stays."""
    if not root.is_dir():
        return
    limit = time.time() - older_than
    for d in root.iterdir():
        try:
            if older_than <= 0 or d.stat().st_mtime < limit:
                shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink()
        except OSError:
            pass


def cleanup() -> None:
    """At the end of the program: every copy that is not open in a viewer."""
    _sweep(temp_root(), 0)


_registered = False


def _register_cleanup() -> None:
    global _registered
    if not _registered:
        atexit.register(cleanup)
        _registered = True
