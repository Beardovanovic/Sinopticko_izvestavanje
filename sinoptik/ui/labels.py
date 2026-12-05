"""'Štampa nalepnica' window: labels for cassettes and slides of one case, with a preview (v0.37).

Opened from the main window for the open case, and meant to be opened by other windows too (the laboratory,
when cassettes are prepared or extra sections are cut):

    open_label_dialog(parent, "10926/26", cassettes=["1-3", "EXT1"])                       # cassette labels
    open_label_dialog(parent, "10926/26", slides=[SlideSpec("000002", "Ki-67", 1)])      # slide labels

Only the laboratory technician and the administrator print labels (v0.44, auth.may_print_labels): the window
refuses to open for anyone else, and printing or saving the PDF is refused too.

The printer settings belong to the computer (QSettings), one set for cassettes and one for slides, because the
two are usually different printers.
"""
from __future__ import annotations

from PySide6.QtCore import QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListView,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .. import lab as LAB
from .. import labels as L
from ..auth import LABEL_PRINT_REFUSED, may_print_labels

KINDS = (L.CASSETTE, L.SLIDE)
PREVIEW_MAX = 200                    # more labels are printed but not all drawn in the preview


def _settings() -> QSettings:
    return QSettings("IOV", "Sinoptik")


class LabelDialog(QDialog):
    def __init__(self, parent=None, case_number: str = "", cassettes=None, slides=None, kind: str | None = None,
                 settings: QSettings | None = None, stains=None, user=None, num: str = ""):
        super().__init__(parent)
        self.user = user
        self.setWindowTitle("Štampa nalepnica")
        self.resize(980, 640)
        self.settings = settings or _settings()
        self.outputs = {k: L.load_output(self.settings, k) for k in KINDS}
        self._loading = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)

        stains = list(stains or L.DEFAULT_STAINS)

        self.case = QLineEdit(case_number or "")
        self.case.setPlaceholderText("npr. 10926/26")
        self.case.setMaximumWidth(160)
        # schema 22: a range case (11123-11128/26) – the labels carry the one number the blocks belong to
        self.num_label = QLabel("Broj:", self)
        self.num = QComboBox(self)
        self.num.setToolTip("Broj iz raspona kome kalupi pripadaju – on se štampa na nalepnici")
        self._fill_numbers(num)

        # what to print
        self.tabs = QTabWidget()
        ct = QWidget()
        cf = QFormLayout(ct)
        self.cassettes = QLineEdit(", ".join(cassettes) if cassettes else "1")
        self.cassettes.setPlaceholderText("1-5, 8, EXT1")
        cf.addRow("Kalupi:", self.cassettes)
        cf.addRow(QLabel("Brojevi kalupa i opsezi, odvojeni zarezom. EXT1, EXT2 … su ex tempore kalupi."))
        self.tabs.addTab(ct, L.KIND_TITLES[L.CASSETTE])

        st = QWidget()
        sv = QVBoxLayout(st)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Kalup", "Bojenje / antitelo", "Broj pločica", "Napomena"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._stains = stains
        sv.addWidget(self.table)
        row = QHBoxLayout()
        add = QPushButton("+ Red")
        add.clicked.connect(lambda: self.add_slide_row())
        rem = QPushButton("Ukloni red")
        rem.clicked.connect(self._remove_row)
        self.fill = QPushButton("Po jedna HE za sve kalupe")
        self.fill.setToolTip("Popunjava tabelu kalupima sa kartice Kasetice")
        self.fill.clicked.connect(self._fill_from_cassettes)
        for b in (add, rem, self.fill):
            row.addWidget(b)
        row.addStretch(1)
        sv.addLayout(row)
        self.tabs.addTab(st, L.KIND_TITLES[L.SLIDE])

        for spec in slides or []:
            self.add_slide_row(spec)
        if not slides:
            self.add_slide_row(L.SlideSpec("1"))

        # preview
        self.preview = QListWidget()
        self.preview.setViewMode(QListView.IconMode)
        self.preview.setResizeMode(QListView.Adjust)
        self.preview.setMovement(QListView.Static)
        self.preview.setSpacing(6)
        self.preview.setIconSize(QSize(190, 190))
        self.count = QLabel()

        # printer of the current kind
        self.out_box = QGroupBox()
        of = QFormLayout(self.out_box)
        self.driver = QComboBox()
        for key, title in L.DRIVERS.items():
            self.driver.addItem(title, key)
        self.printer = QComboBox()
        self.printer.setEditable(True)
        self.host = QLineEdit()
        self.host.setPlaceholderText("npr. 10.0.0.25")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.path = QLineEdit()
        self.browse = QPushButton("…")
        self.browse.setFixedWidth(30)
        self.browse.clicked.connect(self._browse)
        prow = QHBoxLayout()
        prow.addWidget(self.path, 1)
        prow.addWidget(self.browse)
        self.width_mm = QDoubleSpinBox()
        self.height_mm = QDoubleSpinBox()
        for s in (self.width_mm, self.height_mm):
            s.setRange(5, 200)
            s.setDecimals(1)
            s.setSuffix(" mm")
        size_row = QHBoxLayout()
        size_row.addWidget(self.width_mm)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.height_mm)
        self.dpi = QComboBox()
        for d in (203, 300, 600):
            self.dpi.addItem(f"{d} dpi", d)
        self.barcode = QCheckBox("DataMatrix kod")
        self.rotate = QCheckBox("Okreni za 180°")
        flags = QHBoxLayout()
        flags.addWidget(self.barcode)
        flags.addWidget(self.rotate)
        of.addRow("Način:", self.driver)
        self.l_printer = QLabel("Štampač:")
        of.addRow(self.l_printer, self.printer)
        self.l_host = QLabel("Adresa:")
        hrow = QHBoxLayout()
        hrow.addWidget(self.host, 1)
        hrow.addWidget(QLabel("port"))
        hrow.addWidget(self.port)
        of.addRow(self.l_host, hrow)
        self.l_path = QLabel("Datoteka:")
        of.addRow(self.l_path, prow)
        of.addRow("Veličina:", size_row)
        self.l_dpi = QLabel("Rezolucija:")
        of.addRow(self.l_dpi, self.dpi)
        of.addRow("", flags)
        self._fill_printers()

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.b_print = QPushButton("Štampaj")
        self.b_print.setDefault(True)
        self.b_print.clicked.connect(self.print_labels)
        self.b_pdf = QPushButton("Sačuvaj kao PDF…")
        self.b_pdf.clicked.connect(self.save_pdf)
        close = QPushButton("Zatvori")
        close.clicked.connect(self.reject)

        top = QHBoxLayout()
        top.addWidget(QLabel("Broj slučaja:"))
        top.addWidget(self.case)
        top.addWidget(self.num_label)
        top.addWidget(self.num)
        top.addStretch(1)
        left = QVBoxLayout()
        left.addWidget(self.tabs, 1)
        left.addWidget(self.out_box)
        right = QVBoxLayout()
        right.addWidget(QLabel("Pregled"))
        right.addWidget(self.preview, 1)
        right.addWidget(self.count)
        body = QHBoxLayout()
        body.addLayout(left, 5)
        body.addLayout(right, 6)
        buttons = QHBoxLayout()
        buttons.addWidget(self.status, 1)
        buttons.addWidget(self.b_pdf)
        buttons.addWidget(self.b_print)
        buttons.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(body, 1)
        lay.addLayout(buttons)

        self.tabs.setCurrentIndex(KINDS.index(kind) if kind in KINDS else (1 if slides and not cassettes else 0))
        self._show_output()
        self.tabs.currentChanged.connect(lambda _: self._show_output())
        self.case.textChanged.connect(lambda *_: self._fill_numbers())
        self.case.textChanged.connect(self._later)
        self.num.currentIndexChanged.connect(self._later)
        self.cassettes.textChanged.connect(self._later)
        self.table.itemChanged.connect(self._later)
        for w in (self.driver, self.dpi, self.printer):
            w.currentIndexChanged.connect(self._output_changed)
        self.printer.editTextChanged.connect(self._output_changed)
        for w in (self.host, self.path):
            w.textChanged.connect(self._output_changed)
        for w in (self.port, self.width_mm, self.height_mm):
            w.valueChanged.connect(self._output_changed)
        for w in (self.barcode, self.rotate):
            w.toggled.connect(self._output_changed)
        self.refresh()

    # ---------------------------------------------------------------- slide table

    def add_slide_row(self, spec: L.SlideSpec | None = None):
        spec = spec or L.SlideSpec(self._last_code_plus_one())
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(L.describe(L.cassette_code(spec.code)).replace("Kalup ", "")))
        combo = QComboBox()
        combo.setEditable(True)
        combo.addItems(self._stains)
        combo.setCurrentText(spec.stain)
        combo.currentTextChanged.connect(self._later)
        self.table.setCellWidget(r, 1, combo)
        n = QSpinBox()
        n.setRange(0, 99)
        n.setValue(spec.count)
        n.valueChanged.connect(self._later)
        self.table.setCellWidget(r, 2, n)
        self.table.setItem(r, 3, QTableWidgetItem(spec.note))
        self._later()

    def _last_code_plus_one(self) -> str:
        r = self.table.rowCount() - 1
        if r < 0:
            return "1"
        t = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
        return str(int(t) + 1) if t.isdigit() else "1"

    def _remove_row(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True) or [self.table.rowCount() - 1]
        for r in rows:
            if r >= 0:
                self.table.removeRow(r)
        self._later()

    def _fill_from_cassettes(self):
        try:
            codes = L.parse_cassettes(self.cassettes.text())
        except ValueError as e:
            self.status.setText(str(e))
            return
        self.table.setRowCount(0)
        for c in codes:
            self.add_slide_row(L.SlideSpec(c, "HE", 1))

    def slide_specs(self) -> list[L.SlideSpec]:
        out = []
        for r in range(self.table.rowCount()):
            code = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
            if not code:
                continue
            stain = self.table.cellWidget(r, 1).currentText()
            count = self.table.cellWidget(r, 2).value()
            note = self.table.item(r, 3).text() if self.table.item(r, 3) else ""
            try:
                out.append(L.SlideSpec(L.cassette_code(code), stain, count, note))
            except ValueError:
                raise ValueError(f"Red {r + 1}: nepoznat kalup „{code}” (primer: 3 ili EXT1)") from None
        return out

    # ---------------------------------------------------------------- labels and preview

    def kind(self) -> str:
        return KINDS[self.tabs.currentIndex()]

    def _fill_numbers(self, keep: str = "") -> None:
        """„Broj” lists the numbers of a range case and is hidden for a case of one number."""
        numbers = LAB.range_numbers(self.case.text())
        keep = keep or self.num.currentData() or ""
        self.num.blockSignals(True)
        self.num.clear()
        if numbers:
            self.num.addItem("izaberite broj…", "")
            for n in numbers:
                self.num.addItem(n, n)
            self.num.setCurrentIndex(max(0, self.num.findData(keep)) if keep else 0)
        self.num.blockSignals(False)
        for w in (self.num_label, self.num):
            w.setVisible(bool(numbers))

    def label_case(self) -> str:
        """The number printed on the labels: the case's, or for a range the number picked in „Broj”."""
        text = self.case.text()
        if not LAB.range_numbers(text):
            return text
        num = self.num.currentData() or ""
        if not num:
            raise ValueError(f"Slučaj {text.strip()} ima više brojeva: izaberite broj iz raspona kome kalupi "
                             "pripadaju.")
        return num

    def labels(self) -> list[L.Label]:
        if self.kind() == L.CASSETTE:
            return L.cassette_labels(self.label_case(), L.parse_cassettes(self.cassettes.text()))
        return L.slide_labels(self.label_case(), self.slide_specs())

    def _later(self, *_):
        self._timer.start()

    def refresh(self):
        self._timer.stop()
        self.preview.clear()
        try:
            labels = self.labels()
        except ValueError as e:
            self.count.setText("")
            self.status.setText(str(e))
            self.b_print.setEnabled(False)
            self.b_pdf.setEnabled(False)
            return
        tpl = self.current_output().template
        k = 190 / max(tpl.width_mm, tpl.height_mm)
        for lab in labels[:PREVIEW_MAX]:
            item = QListWidgetItem(QIcon(QPixmap.fromImage(L.render_image(lab, tpl, k * 2))), lab.title())
            item.setToolTip(f"{lab.title()}\nKod: {lab.payload()}")
            self.preview.addItem(item)
        more = f" (u pregledu prvih {PREVIEW_MAX})" if len(labels) > PREVIEW_MAX else ""
        self.count.setText(f"{len(labels)} nalepnica{more}")
        self.status.setText("" if labels else "Nema nalepnica za štampu")
        self.b_print.setEnabled(bool(labels))
        self.b_pdf.setEnabled(bool(labels))

    # ---------------------------------------------------------------- printer settings

    def _fill_printers(self):
        try:
            from PySide6.QtPrintSupport import QPrinterInfo
            names = QPrinterInfo.availablePrinterNames()
        except Exception:
            names = []
        self.printer.addItems(names)

    def current_output(self) -> L.Output:
        return self.outputs[self.kind()]

    def _show_output(self):
        self._loading = True
        out = self.current_output()
        self.out_box.setTitle(f"Štampač – {L.KIND_TITLES[self.kind()].lower()} (ovaj računar)")
        self.driver.setCurrentIndex(max(0, self.driver.findData(out.driver)))
        self.printer.setCurrentText(out.printer)
        self.host.setText(out.host)
        self.port.setValue(out.port)
        self.path.setText(out.path)
        t = out.template
        self.width_mm.setValue(t.width_mm)
        self.height_mm.setValue(t.height_mm)
        self.dpi.setCurrentIndex(max(0, self.dpi.findData(t.dpi)))
        self.barcode.setChecked(t.barcode)
        self.rotate.setChecked(t.rotate == 180)
        self._loading = False
        self._enable_fields()
        self.refresh()

    def _enable_fields(self):
        d = self.driver.currentData()
        show = {
            "printer": d in ("windows", "zpl_raw"),
            "host": d == "zpl_net",
            "path": d in ("pdf", "zpl_file", "folder"),
            "dpi": d.startswith("zpl"),
        }
        for key, widgets in (("printer", (self.l_printer, self.printer)),
                             ("host", (self.l_host, self.host, self.port)),
                             ("path", (self.l_path, self.path, self.browse)),
                             ("dpi", (self.l_dpi, self.dpi))):
            for w in widgets:
                w.setVisible(show[key])
        self.l_path.setText("Folder:" if d == "folder" else "Datoteka:")

    def _output_changed(self, *_):
        if self._loading:
            return
        out = self.current_output()
        out.driver = self.driver.currentData()
        out.printer = self.printer.currentText().strip()
        out.host = self.host.text().strip()
        out.port = self.port.value()
        out.path = self.path.text().strip()
        t = out.template
        t.width_mm, t.height_mm = self.width_mm.value(), self.height_mm.value()
        t.dpi = self.dpi.currentData()
        t.barcode = self.barcode.isChecked()
        t.rotate = 180 if self.rotate.isChecked() else 0
        self._enable_fields()
        self._later()

    def _browse(self):
        d = self.driver.currentData()
        if d == "folder":
            p = QFileDialog.getExistingDirectory(self, "Folder programa štampača", self.path.text())
        else:
            flt = "PDF (*.pdf)" if d == "pdf" else "ZPL (*.zpl *.txt)"
            p, _ = QFileDialog.getSaveFileName(self, "Datoteka", self.path.text(), flt)
        if p:
            self.path.setText(p)

    # ---------------------------------------------------------------- actions

    def _refused(self) -> bool:
        if may_print_labels(self.user):
            return False
        self.status.setText(LABEL_PRINT_REFUSED)
        QMessageBox.warning(self, "Štampa nalepnica", LABEL_PRINT_REFUSED)
        return True

    def print_labels(self):
        if self._refused():
            return
        try:
            labels = self.labels()
            out = self.current_output()
            msg = L.send(labels, out)
        except (ValueError, L.PrintError, OSError) as e:
            self.status.setText(str(e))
            QMessageBox.warning(self, "Štampa nalepnica", str(e))
            return
        L.save_output(self.settings, self.kind(), out)
        _book_supplies(self, labels)                 # L7: stock of linked consumables (Admin switch, off by default)
        self.status.setText(msg + self._record(labels))

    def _record(self, labels) -> str:
        """RFZO 4b: the printed labels are the count of blocks and slides (a reprint counts once)."""
        db = getattr(self.parent(), "db", None)
        if db is None:
            return ""
        from .. import rfzo, storage
        try:
            rfzo.record_labels(db.conn, self.user, labels)
        except storage.Errors:
            return " Baza nije bila dostupna: ove nalepnice nisu upisane u RFZO usluge."
        return ""

    def save_pdf(self):
        if self._refused():
            return
        try:
            labels = self.labels()
        except ValueError as e:
            self.status.setText(str(e))
            return
        name = f"nalepnice_{labels[0].case_number.replace('/', '-')}_{self.kind()}.pdf" if labels else "nalepnice.pdf"
        p, _ = QFileDialog.getSaveFileName(self, "Sačuvaj nalepnice kao PDF", name, "PDF (*.pdf)")
        if not p:
            return
        try:
            L.write_pdf(labels, self.current_output().template, p)
        except (L.PrintError, OSError) as e:
            QMessageBox.warning(self, "Štampa nalepnica", str(e))
            return
        self.status.setText(f"Sačuvano {len(labels)} nalepnica u {p}")


def _book_supplies(dialog, labels) -> None:
    """L7 (supplies.book_labels): labels that went to a printer take the items the Administrator linked to them
    off the stock, when the automatic deduction is on. Never stops a print: a busy database only skips it."""
    db = getattr(dialog.parent(), "db", None)
    if db is None:
        return
    from .. import storage, supplies
    try:
        supplies.book_labels(db.conn, dialog.user, labels)
    except storage.Errors:
        pass


def open_label_dialog(parent=None, case_number: str = "", cassettes=None, slides=None, kind: str | None = None,
                      stains=None, user=None, num: str = "") -> LabelDialog | None:
    """Opens the window (modeless) and returns it; None, with a warning, for a user who may not print labels
    (`user` defaults to the parent window's user). `cassettes`: list of '1', '1-5', 'EXT1' …; `slides`: list of
    labels.SlideSpec; `stains`: extra names for the stain list (for example the laboratory's antibodies); `num`: for a
    range case, the number the blocks belong to (schema 22)."""
    if user is None:
        user = getattr(parent, "user", None)
    if not may_print_labels(user):
        QMessageBox.warning(parent, "Štampa nalepnica", LABEL_PRINT_REFUSED)
        return None
    names = list(L.DEFAULT_STAINS) + [s for s in (stains or []) if s not in L.DEFAULT_STAINS]
    dlg = LabelDialog(parent, case_number, cassettes, slides, kind, stains=names, user=user, num=num)
    dlg.setAttribute(Qt.WA_DeleteOnClose)
    dlg.show()
    return dlg
