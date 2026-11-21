"""Serbian (Latin) labels for Qt's standard buttons – Qt ships no Serbian translation."""
from PySide6.QtCore import QTranslator

_SR = {
    "OK": "U redu", "&OK": "&U redu", "Cancel": "Otkaži", "&Cancel": "&Otkaži", "Close": "Zatvori",
    "&Close": "&Zatvori", "Yes": "Da", "&Yes": "&Da", "No": "Ne", "&No": "&Ne", "Save": "Sačuvaj",
    "&Save": "&Sačuvaj", "Discard": "Odbaci", "Don't Save": "Ne čuvaj", "Close without Saving": "Zatvori bez čuvanja",
    "Apply": "Primeni", "Reset": "Poništi", "Retry": "Pokušaj ponovo", "Abort": "Prekini", "Ignore": "Zanemari",
    "Open": "Otvori", "Help": "Pomoć", "Save All": "Sačuvaj sve", "Yes to &All": "Da za &sve",
    "N&o to All": "N&e za sve", "Restore Defaults": "Vrati podrazumevano", "Show Details...": "Prikaži detalje…",
    "Hide Details...": "Sakrij detalje…",
}
_CONTEXTS = {"QPlatformTheme", "QDialogButtonBox", "QMessageBox", "QGnomeTheme", "QShortcut"}


class SerbianButtons(QTranslator):
    def translate(self, context, source, disambiguation=None, n=-1):  # noqa: ARG002
        if context in _CONTEXTS:
            return _SR.get(source, "")
        return ""

    def isEmpty(self):
        return False


def install(app) -> SerbianButtons:
    t = SerbianButtons(app)
    app.installTranslator(t)
    return t
