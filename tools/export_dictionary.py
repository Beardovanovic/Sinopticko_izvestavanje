"""Write the variable dictionary (which protocol question goes into which shared variable) as a CSV
for review by a pathologist:  python tools/export_dictionary.py [out.csv]

Corrections go into variable_overrides.json in the Sinoptik data folder, e.g.
{"breast_dcis:tumor_size": "dcis_size"}; the database applies them at the next start (then use
"rebuild index" = python tools/export_dictionary.py --reindex <path to sinoptik.db>)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sinoptik import variables as V          # noqa: E402
from sinoptik.db import CaseDB               # noqa: E402
from sinoptik.engine import load_all         # noqa: E402
from sinoptik import storage                 # noqa: E402

if __name__ == "__main__":
    protocols = load_all(ROOT / "protocols")
    if len(sys.argv) > 2 and sys.argv[1] == "--reindex":
        db_path = Path(sys.argv[2])
        try:                                     # C20S: a wrong path is an error, never a new empty database
            db = CaseDB(db_path, protocols, db_path.parent, create=False)
        except storage.MissingDatabase:
            sys.exit(f"Baza nije pronađena: {db_path}")
        print(f"Reindexed {db.reindex_all()} cases")
    else:
        out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "recnik_varijabli.csv"
        variables, _ = V.build(protocols)
        V.export_csv(variables, out)
        print(f"{len(variables)} variables -> {out}")
