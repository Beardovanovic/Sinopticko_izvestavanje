"""Addendum and report-history dialogs (v0.20)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QSplitter, QVBoxLayout)

from .. import audit_store


def _date(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}. {iso[11:16]}" if iso and len(iso) >= 16 else (iso or "")


def _mono() -> QFont:
    f = QFont("Consolas")
    f.setStyleHint(QFont.Monospace)
    f.setPointSize(10)
    return f


class AddendumDialog(QDialog):
    """Free-text addendum or a structured CAP biomarker template (v0.21). text: what the free text starts
    with (v0.38: a result of the laboratory); the pathologist changes it as he likes before he signs."""

    def __init__(self, n: int, parent=None, protocols: dict | None = None, case_protocol: str = "",
                 text: str = ""):
        super().__init__(parent)
        from PySide6.QtWidgets import QComboBox, QHBoxLayout, QScrollArea, QStackedWidget
        from .. import biomarkers as B
        self.B = B
        self.protocols = protocols or {}
        self.answers: dict = {}
        self.form = None
        self.setWindowTitle(f"Dodatak {n}")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Vrsta dodatka:"))
        self.kind = QComboBox()
        self.kind.addItem("Tekst (slobodan unos)", None)
        sugg = B.suggested(case_protocol, self.protocols)
        for pid in sugg:
            self.kind.addItem(f"Biomarkeri: {self.protocols[pid].title}  ★", pid)
        for p in B.biomarker_protocols(self.protocols):
            if p.id not in sugg:
                self.kind.addItem(f"Biomarkeri: {p.title}", p.id)
        self.kind.setToolTip("★ = preporučeno za ovaj tumor")
        row.addWidget(self.kind, 1)
        lay.addLayout(row)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.stack = QStackedWidget()
        self.edit = QPlainTextEdit()
        self.edit.setFont(_mono())
        self.edit.setPlaceholderText("Tekst dodatka…")
        self.edit.setPlainText(text)
        from .spell import attach as spell_check
        spell_check(self.edit)                                        # P16: offline spell check
        self.stack.addWidget(self.edit)
        bm = QSplitter(Qt.Horizontal)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setFont(_mono())
        bm.addWidget(self.scroll)
        bm.addWidget(self.preview)
        bm.setSizes([620, 420])
        self.stack.addWidget(bm)
        lay.addWidget(self.stack, 1)
        self.missing = QLabel()
        lay.addWidget(self.missing)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Potpiši dodatak")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self._kind_changed()
        self.resize(1100, 720)

    @property
    def protocol_id(self) -> str | None:
        return self.kind.currentData()

    def _kind_changed(self):
        pid = self.protocol_id
        if pid is None:
            self.stack.setCurrentIndex(0)
            self.missing.clear()
            self.hint.setText(
                "Naknadni nalaz (npr. revizija dodatnih preseka, konsultacija). Potpisani izveštaj ostaje nepromenjen; "
                "dodatak se prikazuje ispod njega sa datumom i potpisom. <i>Ako se menja dijagnoza, stadijum ili drugi "
                "element izveštaja, koristite „Izmeni izveštaj”.</i>")
            return
        from .form import ProtocolForm
        p = self.protocols[pid]
        self.answers = {}
        self.form = ProtocolForm(p, self.answers)
        self.form.changed.connect(self._update)
        self.scroll.setWidget(self.form)
        self.stack.setCurrentIndex(1)
        self.hint.setText(f"Strukturisani dodatak po šablonu <b>{p.source}</b>. Vrednosti se čuvaju kao podaci "
                          "(pretraga po varijablama, izvoz), a tekst ide ispod izveštaja.")
        self._update()

    def _update(self):
        p = self.protocols[self.protocol_id]
        self.preview.setPlainText(self.B.addendum_text(p, self.answers))
        miss = p.missing_required(self.answers)
        self.missing.setText(f"Nedostaje obaveznih elemenata šablona: {len(miss)}" if miss else
                             "Svi obavezni elementi šablona su popunjeni.")

    def text(self) -> str:
        if self.protocol_id is None:
            return self.edit.toPlainText().strip()
        return self.B.addendum_text(self.protocols[self.protocol_id], self.answers).strip()

    def _ok(self):
        if self.protocol_id is None:
            if not self.text():
                QMessageBox.warning(self, "Dodatak", "Upišite tekst dodatka.")
                return
        else:
            p = self.protocols[self.protocol_id]
            if not any(not k.startswith("_") for k in self.answers):
                QMessageBox.warning(self, "Dodatak", "Šablon je prazan.")
                return
            miss = p.missing_required(self.answers)
            if miss and QMessageBox.question(
                    self, "Dodatak", f"Nije popunjeno {len(miss)} obaveznih elemenata šablona. Potpisati ipak?"
            ) != QMessageBox.Yes:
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
        # audit_store.rows reads old (plain) and new (compressed) snapshots alike; a row whose snapshot cannot be
        # read is still listed, with its date and user, marked unreadable (and logged), never left out
        lines = [f"{_date(r['at'])}  {r['action']:<14} {names.get(r['user'], r['user'] or '')}"
                 + (f"  – {r['reason']}" if r["reason"] else "")
                 + ("" if r["readable"] else f"  [{audit_store.UNREADABLE}]")
                 for r in audit_store.rows(db.conn, case_id)]
        add("Dnevnik promena (audit)", "\n".join(lines))
        self.list.currentItemChanged.connect(lambda li, _p=None: li and self.view.setPlainText(li.data(Qt.UserRole)))
        self.list.setCurrentRow(self.list.count() - 2 - len(db.addenda(case_id)) if self.list.count() > 1 else 0)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(1050, 640)
