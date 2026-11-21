"""Addendum and report-history dialogs (v0.20)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QSplitter, QVBoxLayout)


def _date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}" if iso and len(iso) >= 16 else (iso or "")


def _mono() -> QFont:
    f = QFont("Consolas")
    f.setStyleHint(QFont.Monospace)
    f.setPointSize(10)
    return f


class AddendumDialog(QDialog):
    def __init__(self, n: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Dodatak {n}")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "Naknadni nalaz (npr. rezultat imunohistohemije, molekularne analize, revizija dodatnih preseka).<br>"
            "Potpisani izveštaj ostaje nepromenjen; dodatak se prikazuje ispod njega sa datumom i potpisom.<br>"
            "<i>Ako se menja dijagnoza, stadijum ili drugi element izveštaja, koristite „Izmeni izveštaj”.</i>"))
        self.edit = QPlainTextEdit()
        self.edit.setFont(_mono())
        self.edit.setPlaceholderText("Tekst dodatka…")
        lay.addWidget(self.edit, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Potpiši dodatak")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(680, 420)

    def text(self) -> str:
        return self.edit.toPlainText().strip()

    def _ok(self):
        if not self.text():
            QMessageBox.warning(self, "Dodatak", "Upišite tekst dodatka.")
            return
        self.accept()


class HistoryDialog(QDialog):
    """Every signed version (also the replaced ones), the addenda and the audit trail of one case."""

    def __init__(self, db, case_id: int, current_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Istorija izveštaja")
        names = {u.username: u.display for u in db.users.all()}
        c = db.get(case_id) or {}
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        self.list = QListWidget()
        self.view = QPlainTextEdit(readOnly=True)
        self.view.setFont(_mono())
        split.addWidget(self.list)
        split.addWidget(self.view)
        split.setSizes([330, 650])
        lay.addWidget(split, 1)

        def add(label, text):
            li = QListWidgetItem(label)
            li.setData(Qt.UserRole, text)
            self.list.addItem(li)

        for v in db.versions(case_id):
            add(f"Verzija {v['version']} – zamenjena\n  potpisao {names.get(v['signed_by'], v['signed_by'] or '?')}, "
                f"{_date(v['signed_at'])}\n  razlog izmene: {v['reason']}",
                f"[VERZIJA {v['version']} – ZAMENJENA {_date(v['replaced_at'])}, "
                f"{names.get(v['replaced_by'], v['replaced_by'] or '')}]\nRazlog: {v['reason']}\n\n{v['report_text']}")
        status = "finalizovana" if c.get("status") == "final" else "u izradi"
        add(f"Verzija {c.get('version', 1)} – aktuelna ({status})", current_text)
        for a in db.addenda(case_id):
            add(f"Dodatak {a['n']} – {_date(a['created_at'])}\n  {names.get(a['signed_by'], a['signed_by'])}",
                f"{a['text']}\n\n{a['signature']}")
        audit = db.conn.execute("SELECT at, action, user, reason FROM audit WHERE case_id=? ORDER BY id", (case_id,))
        lines = [f"{_date(r['at'])}  {r['action']:<14} {names.get(r['user'], r['user'] or '')}"
                 + (f"  – {r['reason']}" if r["reason"] else "") for r in audit]
        add("Dnevnik promena (audit)", "\n".join(lines))
        self.list.currentItemChanged.connect(lambda li, _p=None: li and self.view.setPlainText(li.data(Qt.UserRole)))
        self.list.setCurrentRow(self.list.count() - 2 - len(db.addenda(case_id)) if self.list.count() > 1 else 0)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(1050, 640)
