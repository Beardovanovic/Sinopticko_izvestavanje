"""Organ check of grossing photos (v0.67.0, part 1 of 3: training and the results table).

The question it answers: does a photo filed to a case look like the organ of that case? A breast case with a
photo that clearly looks like colon gets the warning „ne liči na dojku, proveriti” (part 2). It only ever warns:
nothing here files, moves or un-files a photo, and nothing here touches the photo folder.

How it works
1. Embedding. DINOv2-small (Apache-2.0) as an ONNX file, run on the onnxruntime the zip already has (dictation and
   RapidOCR use it). 256 px shorter side, 224 px centre crop, the 384 numbers of the CLS token, L2-normalised.
   The file is not in the zip: tools/portable/preuzmi_model_organa.py puts it in modeli\\organi\\ (88 MB, checked by
   sha256). No file = the feature is off, silently.
2. Free labels. A photo counts when its case is known by its name, a printed code, the active case at the
   Grossing PC (stable clock) or a person's confirmation; its label is the coarse group of the case's protocol
   (data/organ_groups.json). Ex tempore cases count only through their regular case. Biopsy, biomarker,
   autopsy and haematology protocols are left out.
3. Classifier. Multinomial logistic regression on the embeddings, plain numpy (no sklearn, no torch). It is
   trained on 80 % of the CASES and checked on the other 20 % (whole cases, fixed by a seed), and the exported
   classifier is the one that was checked, so the numbers in the table are the numbers of the file.
4. Honesty rules. A group is switched on only with at least MIN_CASES cases and MIN_PHOTOS photos, and only when
   on the held-out cases at most MAX_FALSE_ALARM of its own photos would be warned about and at least MIN_CATCH
   of the other groups' photos, filed to it by mistake, would be caught. A photo is warned about only when its own
   group gets WARN_OWN_MAX or less AND another group WARN_OTHER_MIN or more. „ostalo” is learnt, never checked.
5. Where. Training runs on the strong PC (workplace STRONG), Administrator only; embeddings are cached there in
   %LOCALAPPDATA%\\Sinoptik\\indeks\\organi.db. The classifier goes to <folder of the database>\\modeli\\organi\\
   organi.json, a self-checking file (sha256 of its content inside), so a copy brought on a USB stick can be
   checked as well („Uvezi klasifikator…”).

Photos never leave the hospital network: there is no upload anywhere and training is fully local.
No schema change: everything is in files (the index files are only read).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

GROUPS_FILE = Path(__file__).resolve().parent / "data" / "organ_groups.json"
OTHER = "ostalo"

# ---------------------------------------------------------------- the image model (modeli\organi\ on this PC)
MODEL_DIR = "organi"
MODEL_FILE = "dinov2-small.onnx"
MODEL_REPO = "onnx-community/dinov2-small"            # ONNX export of facebook/dinov2-small (Apache-2.0)
MODEL_REVISION = "8b1f705a3a7f6f062f6bdd21986c1583d3ef105d"
MODEL_REMOTE = "onnx/model.onnx"                      # fp32
MODEL_SHA256 = "f22797eabf810a75e41de68d378541ebea372122b25c4ce3ef25ff618250c20a"
MODEL_BYTES = 88532934
MODEL_TAG = "dinov2s-" + MODEL_SHA256[:12]           # cached embeddings are of this model
EMBED_DIM = 384
RESIZE, CROP = 256, 224
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)
BATCH = 8

# ---------------------------------------------------------------- the classifier (shared, next to the database)
CLASSIFIER_DIR = ("modeli", "organi")
CLASSIFIER_FILE = "organi.json"
KIND = "sinoptik-provera-organa"
FORMAT = 1
CACHE_FILE = "organi.db"

# ---------------------------------------------------------------- honesty rules (plan of 29 Nov, approved 2 Dec)
MIN_CASES, MIN_PHOTOS = 50, 150
HOLDOUT_SHARE, SEED = 0.20, 2026
WARN_OWN_MAX, WARN_OTHER_MIN = 0.02, 0.90
MAX_FALSE_ALARM = 0.02
MIN_CATCH = 0.60

# sources of photo_assign whose case counts as known (not „ocr”, not a suggestion, not „kod u nizu”)
TRUSTED_SOURCES = frozenset({"ime", "kod", "aktivan", "potvrda"})
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".wmv", ".m4v", ".3gp"}
UNREADABLE_EXT = {".heic", ".heif"}                   # Pillow cannot open them without a plug-in

# reasons a group is off, shown in the table (Serbian, the app's language)
WHY_FEW = "premalo podataka"
WHY_ALARMS = "previše lažnih upozorenja"
WHY_CATCH = "ne prepoznaje dovoljno pogrešnih"
WHY_NO_TEST = "nema slučajeva za proveru"
WHY_OTHER = "ne proverava se"


class OrganCheckError(Exception):
    """A message for the Administrator (Serbian)."""


# ================================================================ the groups
@dataclass(frozen=True)
class Groups:
    order: tuple[str, ...]                 # the checked groups, in the table's order (OTHER not included)
    labels: dict                           # key -> label (and OTHER)
    genitive: dict                         # key -> „ne liči na …” form (part 2)
    by_protocol: dict                      # protocol id -> group key or OTHER
    left_out: frozenset                    # protocol ids never used

    def of(self, protocol_id: str | None) -> str | None:
        """The group of a protocol: a group key, OTHER, or None (left out, or not in the file: a new template is
        left out until the file names it)."""
        if not protocol_id or protocol_id in self.left_out:
            return None
        return self.by_protocol.get(protocol_id)

    def label(self, key: str) -> str:
        return self.labels.get(key, key)


def load_groups(path: Path | None = None) -> Groups:
    d = json.loads(Path(path or GROUPS_FILE).read_text(encoding="utf-8"))
    order, labels, gen, by = [], {}, {}, {}
    for g in d["groups"]:
        order.append(g["key"])
        labels[g["key"]], gen[g["key"]] = g["label"], g.get("genitive", g["label"])
        for p in g["protocols"]:
            by[p] = g["key"]
    other = d.get("other", {})
    labels[OTHER] = other.get("label", OTHER)
    for p in other.get("protocols", ()):
        by[p] = OTHER
    return Groups(tuple(order), labels, gen, by, frozenset(d.get("left_out", ())))


# ================================================================ the image model
def model_path(root: Path | None = None) -> Path:
    if root is None:
        from .dictation import model_root
        root = model_root()
    return Path(root) / MODEL_DIR / MODEL_FILE


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def model_ready(root: Path | None = None, check_sum: bool = False) -> tuple[bool, str]:
    """(ready, why) for this PC: the ONNX file is there (with the right size, or checksum) and onnxruntime loads."""
    p = model_path(root)
    if not p.is_file():
        return False, f"Nema modela za proveru organa ({p}). Pokrenite „Preuzmi model za proveru organa.bat”."
    if p.stat().st_size != MODEL_BYTES or (check_sum and file_sha256(p) != MODEL_SHA256):
        return False, f"Model {p} nije ispravan (veličina ili kontrolni zbir). Preuzmite ga ponovo."
    try:
        import onnxruntime  # noqa: F401
    except Exception as e:  # pragma: no cover - the zip has it
        return False, f"onnxruntime nije dostupan: {e}"
    return True, f"DINOv2-small ({p})"


def preprocess(img):
    """PIL image -> float32 array (3, 224, 224): RGB, shorter side 256 (bicubic), centre crop 224, ImageNet mean/std
    (the model's own preprocessor_config.json)."""
    import numpy as np
    from PIL import Image
    img = img.convert("RGB")
    w, h = img.size
    s = RESIZE / min(w, h)
    nw, nh = max(CROP, round(w * s)), max(CROP, round(h * s))
    img = img.resize((nw, nh), Image.BICUBIC)
    left, top = (nw - CROP) // 2, (nh - CROP) // 2
    img = img.crop((left, top, left + CROP, top + CROP))
    a = np.asarray(img, dtype=np.float32) / 255.0
    a = (a - np.array(MEAN, dtype=np.float32)) / np.array(STD, dtype=np.float32)
    return np.ascontiguousarray(a.transpose(2, 0, 1))


def open_image(path: str | Path):
    """The photo as a PIL image, upright (EXIF), decoded at a reduced size when it is a large JPEG. None when it
    cannot be read."""
    if Path(path).suffix.lower() in UNREADABLE_EXT | VIDEO_EXT:
        return None
    try:
        from PIL import Image, ImageOps
        img = Image.open(path)
        try:
            img.draft("RGB", (RESIZE * 2, RESIZE * 2))      # JPEG: decode at 1/2 – 1/8 (much faster)
        except Exception:
            pass
        img = ImageOps.exif_transpose(img)
        img.load()
        return img
    except Exception:
        return None


def l2norm(x):
    import numpy as np
    x = np.asarray(x, dtype=np.float32)
    n = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.maximum(n, 1e-12)


class Embedder:
    """DINOv2-small on onnxruntime (CPU, or whatever onnxruntime offers first). embed_files() gives one L2-normalised
    384-number vector per photo (None for a photo that cannot be read)."""

    def __init__(self, path: Path | None = None, threads: int | None = None):
        import onnxruntime as ort
        self.path = Path(path) if path else model_path()
        opts = ort.SessionOptions()
        if threads:
            opts.intra_op_num_threads = int(threads)
        self.session = ort.InferenceSession(str(self.path), opts, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name

    def embed_arrays(self, arrays: list):
        import numpy as np
        out = self.session.run(None, {self.input: np.stack(arrays).astype(np.float32)})[0]
        cls = out[:, 0, :] if out.ndim == 3 else out             # last_hidden_state -> the CLS token
        return l2norm(cls)

    def embed_files(self, paths: list) -> list:
        arrays, where = [], []
        for i, p in enumerate(paths):
            img = open_image(p)
            if img is None:
                continue
            try:
                arrays.append(preprocess(img))
                where.append(i)
            except Exception:
                continue
        out = [None] * len(paths)
        if arrays:
            vecs = self.embed_arrays(arrays)
            for i, v in zip(where, vecs):
                out[i] = v
        return out


# ================================================================ the embedding cache (strong PC only)
class EmbeddingCache:
    """%LOCALAPPDATA%\\Sinoptik\\indeks\\organi.db: one vector per photo (1.5 KB), valid while the photo's size and
    time and the model stay the same. Only on the PC that trains."""

    def __init__(self, path: Path | None = None):
        if path is None:
            from .localindex import index_path
            path = index_path(CACHE_FILE)
        self.path = Path(path)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.execute("CREATE TABLE IF NOT EXISTS emb (key TEXT PRIMARY KEY, size INTEGER, mtime REAL, "
                          "model TEXT, vec BLOB)")

    def get(self, key: str, size: int, mtime: float):
        import numpy as np
        r = self.conn.execute("SELECT size, mtime, model, vec FROM emb WHERE key=?", (key,)).fetchone()
        if not r or r[0] != size or abs((r[1] or 0) - (mtime or 0)) > 1e-3 or r[2] != MODEL_TAG:
            return None
        v = np.frombuffer(r[3], dtype=np.float32)
        return v if v.size == EMBED_DIM else None

    def put_many(self, rows: list[tuple]) -> None:
        """rows: (key, size, mtime, vector)."""
        import numpy as np
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO emb (key, size, mtime, model, vec) VALUES (?,?,?,?,?)",
                [(k, s, m, MODEL_TAG, np.asarray(v, dtype=np.float32).tobytes()) for k, s, m, v in rows])

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM emb").fetchone()[0]

    def close(self) -> None:
        self.conn.close()


# ================================================================ the training data
@dataclass(frozen=True)
class Sample:
    key: str            # '<folder id>:<path under the folder>' (sources.gkey)
    path: str           # full path as this PC reads it
    size: int
    mtime: float
    case: str           # the case (an ex tempore photo counts as its regular case's), for the split
    group: str          # group key or OTHER


@dataclass
class Collected:
    samples: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)     # reason -> photos
    folders: int = 0                                  # photo folders read
    missing_index: list = field(default_factory=list)  # folders without an index file

    def skip(self, why: str, n: int = 1) -> None:
        self.skipped[why] = self.skipped.get(why, 0) + n


def case_groups(conn, groups: Groups) -> dict:
    """{(year, number): (case id, group)} from the department database. An ex tempore case takes its regular
    case's protocol and id; an ex tempore case without a regular case, and every left-out protocol, maps to
    (id, None)."""
    regular_of = {et: (rid, pid) for rid, pid, et in conn.execute(
        "SELECT id, protocol_id, et_case FROM cases WHERE et_case IS NOT NULL")}
    info = {}
    for cid, pid, stage in conn.execute("SELECT id, protocol_id, et_stage FROM cases"):
        if cid in regular_of:
            rid, rpid = regular_of[cid]
            info[cid] = (rid, groups.of(rpid))
        elif stage:
            info[cid] = (cid, None)                        # ex tempore without its regular case (yet)
        else:
            info[cid] = (cid, groups.of(pid))
    out, clash = {}, set()
    for cid, year, num in conn.execute("SELECT case_id, year, num FROM case_nums"):
        if cid not in info:
            continue
        k = (int(year), int(num))
        if k in out and out[k][0] != info[cid][0]:
            clash.add(k)
        out[k] = info[cid]
    for k in clash:                                         # one number, two cases: never a label
        out[k] = (out[k][0], None)
    return out


def _photo_rows(index_file: Path) -> list[tuple]:
    """(rel, size, mtime, keys, guess, state, status, source, filed) of an index file, read only."""
    uri = Path(index_file).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        have = {r[1] for r in conn.execute("PRAGMA table_info(photo_file)")}
        if not have:
            return []
        cols = ["rel", "size", "mtime", "keys", "guess", "state"] + \
               [c if c in have else f"NULL AS {c}" for c in ("status", "source", "filed")]
        return conn.execute(f"SELECT {', '.join(cols)} FROM photo_file").fetchall()
    finally:
        conn.close()


def _keys(text: str | None) -> list[tuple[int, int]]:
    out = []
    for part in (text or "").split(","):
        if "/" in part:
            n, y = part.split("/")
            try:
                out.append((int(y), int(n)))
            except ValueError:
                continue
    return out


def collect(conn, folders: list[tuple], groups: Groups, decisions: dict | None = None) -> Collected:
    """The labelled photos. folders: (folder id or None, folder path as this PC reads it, index file or None).
    decisions: photo_store.decisions() of the department database (a person's word wins)."""
    from .sources import gkey
    cases = case_groups(conn, groups)
    decisions = decisions or {}
    res = Collected()
    seen = set()
    for src, root, index_file in folders:
        if index_file is None or not Path(index_file).is_file():
            res.missing_index.append(root)
            continue
        res.folders += 1
        try:
            rows = _photo_rows(Path(index_file))
        except sqlite3.Error:
            res.missing_index.append(root)
            continue
        for rel, size, mtime, keys, guess, state, status, source, filed in rows:
            if state == "missing":
                continue
            if os.path.splitext(rel)[1].lower() in VIDEO_EXT:
                continue
            key = gkey(src, rel)
            dec = decisions.get(key)
            if dec is not None:
                action, dkeys = dec
                if action == "rejected":
                    res.skip("odbačena")
                    continue
                nums = [(k.year, k.number) for k in dkeys]
            elif status is None:                             # an index file made before v0.63: the name only
                if not keys or guess:
                    res.skip("bez slučaja" if not keys else "godina iz datuma")
                    continue
                nums = _keys(keys)
            elif status == "filed" and source in TRUSTED_SOURCES:
                if source == "ime" and guess:
                    res.skip("godina iz datuma")
                    continue
                nums = _keys(filed or keys)
            else:
                res.skip("bez sigurnog slučaja")
                continue
            hits = {cases.get(k) for k in nums}
            if not nums or None in hits:
                res.skip("slučaj nije u bazi")
                continue
            if len({h[0] for h in hits}) != 1:
                res.skip("više slučajeva")
                continue
            case_id, group = next(iter(hits))
            if group is None:
                res.skip("izostavljen protokol")
                continue
            path = os.path.join(root, *rel.split("/"))
            if os.path.normcase(path) in seen:                  # the same file reached through two folders
                continue
            seen.add(os.path.normcase(path))
            res.samples.append(Sample(key, path, int(size or 0), float(mtime or 0.0), f"c{case_id}", group))
    return res


def photo_folders(db) -> list[tuple]:
    """(id, path here, index file) of every photo source folder: the copy published next to the database when it
    is there (the indexing PC writes it after every pass), else this PC's own index file."""
    from . import indexshare, localindex, sources
    items = sources.current(sources.PHOTOS) or sources.folders(db.conn, sources.PHOTOS)
    pub = indexshare.publish_dir(db)
    out = []
    for f in items:
        name = localindex.file_name("photos", f.id)
        cands = [p for p in ((pub / name) if pub else None, localindex.index_path(name)) if p and p.is_file()]
        best = max(cands, key=lambda p: p.stat().st_mtime) if cands else None
        out.append((f.id, f.where, best))
    return out


# ================================================================ the split and the classifier
def held_out(case: str, share: float = HOLDOUT_SHARE, seed: int = SEED) -> bool:
    """Whether a case is in the check set. Decided by the case alone (hash with the seed), so a case keeps its side
    from one training to the next and photos of one case are never on both sides."""
    h = hashlib.sha256(f"{seed}:{case}".encode()).digest()
    return int.from_bytes(h[:8], "big") / 2.0 ** 64 < share


def softmax(z):
    import numpy as np
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


@dataclass
class Model:
    classes: tuple                # class keys; OTHER among them when there were such photos
    mean: object                  # np arrays
    scale: object
    W: object                     # (dim, classes)
    b: object

    def proba(self, X):
        import numpy as np
        Z = ((np.asarray(X, dtype=np.float64) - self.mean) / self.scale) @ self.W + self.b
        return softmax(Z)


def fit(X, y: list[str], l2: float = 1e-3, steps: int = 400, lr: float = 0.05) -> Model:
    """Multinomial logistic regression, standardised inputs, class-balanced weights, L2 penalty, full-batch Adam.
    Deterministic (zero start)."""
    import numpy as np
    X = np.asarray(X, dtype=np.float64)
    classes = tuple(sorted(set(y)))
    idx = {c: i for i, c in enumerate(classes)}
    t = np.array([idx[c] for c in y])
    n, d = X.shape
    k = len(classes)
    mean = X.mean(axis=0)
    scale = X.std(axis=0) + 1e-6
    Xs = (X - mean) / scale
    Y = np.zeros((n, k))
    Y[np.arange(n), t] = 1.0
    counts = Y.sum(axis=0)
    w = (n / (k * counts))[t]                                  # every class weighs the same in total
    w = w / w.sum()
    W, b = np.zeros((d, k)), np.zeros(k)
    mW, vW, mb, vb = np.zeros_like(W), np.zeros_like(W), np.zeros_like(b), np.zeros_like(b)
    b1, b2, eps = 0.9, 0.999, 1e-8
    for step in range(1, steps + 1):
        P = softmax(Xs @ W + b)
        G = (P - Y) * w[:, None]
        gW = Xs.T @ G + l2 * W
        gb = G.sum(axis=0)
        mW, vW = b1 * mW + (1 - b1) * gW, b2 * vW + (1 - b2) * gW * gW
        mb, vb = b1 * mb + (1 - b1) * gb, b2 * vb + (1 - b2) * gb * gb
        c1, c2 = 1 - b1 ** step, 1 - b2 ** step
        W -= lr * (mW / c1) / (np.sqrt(vW / c2) + eps)
        b -= lr * (mb / c1) / (np.sqrt(vb / c2) + eps)
    return Model(classes, mean, scale, W, b)


def warns(probs: dict, own: str) -> tuple[bool, str | None]:
    """The warning rule for one photo: (warn, the group it looks like). probs: class -> probability. A group the
    classifier does not know is never warned about."""
    if own not in probs or own == OTHER:
        return False, None
    best = max((c for c in probs if c != own), key=lambda c: probs[c], default=None)
    if best is not None and probs[own] <= WARN_OWN_MAX and probs[best] >= WARN_OTHER_MIN:
        return True, best
    return False, best


def warn_mask(P, gi: int):
    """warns() for every row of P (photos x classes) as if each photo were filed to class gi."""
    import numpy as np
    if P.shape[1] < 2:
        return np.zeros(len(P), dtype=bool)
    others = np.delete(P, gi, axis=1).max(axis=1)
    return (P[:, gi] <= WARN_OWN_MAX) & (others >= WARN_OTHER_MIN)


@dataclass
class GroupResult:
    key: str
    label: str
    cases: int = 0
    photos: int = 0
    test_cases: int = 0
    test_photos: int = 0
    accuracy: float | None = None          # held-out own photos recognised as the group (argmax)
    false_alarm: float | None = None       # held-out own photos that would be warned about
    catch: float | None = None             # held-out photos of other groups, filed to it by mistake, caught
    enabled: bool = False
    why: str = ""

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("key", "label", "cases", "photos", "test_cases", "test_photos",
                                              "accuracy", "false_alarm", "catch", "enabled", "why")}


def _rate(hit: int, n: int) -> float | None:
    return hit / n if n else None


def evaluate(X, y: list[str], cases: list[str], groups: Groups, **fit_kw) -> tuple[Model | None, list]:
    """Trains on the training cases, checks on the held-out cases, decides per group. Returns (model or None when
    there is nothing to learn, [GroupResult] for every group of the table and OTHER last)."""
    import numpy as np
    X = np.asarray(X, dtype=np.float64)
    test = np.array([held_out(c) for c in cases], dtype=bool)
    keys = list(groups.order) + [OTHER]
    res = {g: GroupResult(g, groups.label(g)) for g in keys}
    yv = np.array(y, dtype=object)
    cv = np.array(cases, dtype=object)
    for g in keys:
        m = yv == g
        r = res[g]
        r.photos, r.cases = int(m.sum()), len(set(cv[m]))
        r.test_photos, r.test_cases = int((m & test).sum()), len(set(cv[m & test]))
    train = ~test
    if len(set(yv[train])) < 2:
        for r in res.values():
            r.why = WHY_OTHER if r.key == OTHER else WHY_FEW
        return None, [res[g] for g in keys]
    model = fit(X[train], list(yv[train]), **fit_kw)
    P = model.proba(X[test]) if test.any() else np.zeros((0, len(model.classes)))
    yt = yv[test]
    ci = {c: i for i, c in enumerate(model.classes)}
    pred = np.array([model.classes[i] for i in P.argmax(axis=1)], dtype=object) if len(P) else np.array([])
    for g in keys:
        r = res[g]
        if g == OTHER:
            r.why = WHY_OTHER
            own = yt == g
            r.accuracy = _rate(int((pred[own] == g).sum()), int(own.sum())) if len(P) else None
            continue
        own = yt == g
        if g in ci and own.any():
            r.accuracy = _rate(int((pred[own] == g).sum()), int(own.sum()))
            w = warn_mask(P, ci[g])
            r.false_alarm = _rate(int(w[own].sum()), int(own.sum()))
            r.catch = _rate(int(w[~own].sum()), int((~own).sum()))
        if r.cases < MIN_CASES or r.photos < MIN_PHOTOS:
            r.why = WHY_FEW
        elif g not in ci or not own.any() or r.catch is None:
            r.why = WHY_NO_TEST
        elif r.false_alarm > MAX_FALSE_ALARM:
            r.why = WHY_ALARMS
        elif r.catch < MIN_CATCH:
            r.why = WHY_CATCH
        else:
            r.enabled, r.why = True, "uključena"
    return model, [res[g] for g in keys]


# ================================================================ the classifier file
def classifier_dir(db_or_folder) -> Path:
    """<folder of the database>\\modeli\\organi (shared by every PC)."""
    base = Path(getattr(db_or_folder, "path", db_or_folder))
    if base.suffix:                                   # the database file itself
        base = base.resolve().parent
    return base.joinpath(*CLASSIFIER_DIR)


def classifier_path(db_or_folder) -> Path:
    return classifier_dir(db_or_folder) / CLASSIFIER_FILE


def _canonical(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _round(a, digits: int = 6) -> list:
    import numpy as np
    return np.round(np.asarray(a, dtype=np.float64), digits).tolist()


def payload_of(model: Model, results: list, info: dict | None = None) -> dict:
    return {"kind": KIND, "format": FORMAT,
            "model": {"name": "DINOv2-small", "repo": MODEL_REPO, "revision": MODEL_REVISION,
                      "sha256": MODEL_SHA256, "dim": EMBED_DIM},
            "classes": list(model.classes), "mean": _round(model.mean), "scale": _round(model.scale),
            "W": _round(model.W), "b": _round(model.b),
            "enabled": [r.key for r in results if r.enabled],
            "results": [r.as_dict() for r in results],
            "rules": {"min_cases": MIN_CASES, "min_photos": MIN_PHOTOS, "holdout": HOLDOUT_SHARE, "seed": SEED,
                      "warn_own_max": WARN_OWN_MAX, "warn_other_min": WARN_OTHER_MIN,
                      "max_false_alarm": MAX_FALSE_ALARM, "min_catch": MIN_CATCH},
            **(info or {})}


def write_classifier(target: Path, payload: dict) -> dict:
    """Writes the self-checking file atomically: {"payload": …, "sha256": sha256 of the canonical payload}."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = {"payload": payload, "sha256": hashlib.sha256(_canonical(payload)).hexdigest()}
    tmp = target.with_name(target.name + ".pisanje")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, target)
    return doc


def read_classifier(path: Path) -> dict:
    """The checked payload of a classifier file; OrganCheckError (Serbian) when it is not one or is damaged."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise OrganCheckError(f"Datoteka {path} se ne može pročitati: {e}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("payload"), dict):
        raise OrganCheckError(f"{Path(path).name} nije klasifikator provere organa.")
    payload = doc["payload"]
    if hashlib.sha256(_canonical(payload)).hexdigest() != doc.get("sha256"):
        raise OrganCheckError(f"{Path(path).name} je oštećen (kontrolni zbir se ne slaže).")
    if payload.get("kind") != KIND or payload.get("format") != FORMAT:
        raise OrganCheckError(f"{Path(path).name} nije klasifikator provere organa ove verzije.")
    if payload.get("model", {}).get("sha256") != MODEL_SHA256:
        raise OrganCheckError("Klasifikator je napravljen sa drugim modelom slike; pokrenite obuku ponovo.")
    return payload


def load_model(payload: dict) -> Model:
    import numpy as np
    return Model(tuple(payload["classes"]), np.array(payload["mean"]), np.array(payload["scale"]),
                 np.array(payload["W"]), np.array(payload["b"]))


def current(db) -> dict | None:
    """The checked classifier next to the database, or None (no file, or a damaged one: the check is then off)."""
    p = classifier_path(db)
    if not p.is_file():
        return None
    try:
        return read_classifier(p)
    except OrganCheckError:
        return None


def import_classifier(db, source: Path) -> dict:
    """„Uvezi klasifikator…” (USB): checks the file and puts it in place of the shared one."""
    payload = read_classifier(Path(source))
    write_classifier(classifier_path(db), payload)
    return payload


def export_copy(db, target: Path) -> Path:
    """„Sačuvaj kopiju…”: the shared file as it is, after checking it."""
    src = classifier_path(db)
    payload = read_classifier(src)
    write_classifier(Path(target), payload)
    return Path(target)


# ================================================================ one training
@dataclass
class Training:
    results: list
    payload: dict | None
    photos: int
    embedded: int                  # newly embedded this time (the rest came from the cache)
    unreadable: int
    seconds: float
    collected: Collected
    exported: Path | None = None


def train(db, embedder=None, cache: EmbeddingCache | None = None, progress=None, stop=None, user=None,
          folders: list | None = None, groups: Groups | None = None, now: datetime | None = None) -> Training:
    """Collect, embed (cached), fit on the training cases, check on the held-out cases, export the checked
    classifier next to the database. progress(done, total, text); stop() true ends early (OrganCheckError)."""
    import numpy as np
    from . import __version__, photo_store, storage
    t0 = time.time()
    groups = groups or load_groups()
    progress = progress or (lambda *a: None)
    stop = stop or (lambda: False)
    progress(0, 0, "Čitam slučajeve i indeks fotografija…")
    folders = photo_folders(db) if folders is None else folders
    col = collect(db.conn, folders, groups, photo_store.decisions(db.conn))
    own_cache = cache is None
    cache = cache or EmbeddingCache()
    try:
        vecs, todo = {}, []
        for s in col.samples:
            v = cache.get(s.key, s.size, s.mtime)
            if v is None:
                todo.append(s)
            else:
                vecs[s.key] = v
        total, done, unreadable, new = len(col.samples), len(vecs), 0, 0
        if todo and embedder is None:
            embedder = Embedder()
        for i in range(0, len(todo), BATCH):
            if stop():
                raise OrganCheckError("Obuka je prekinuta.")
            chunk = todo[i:i + BATCH]
            got = embedder.embed_files([s.path for s in chunk])
            rows = []
            for s, v in zip(chunk, got):
                if v is None:
                    unreadable += 1
                    continue
                vecs[s.key] = v
                rows.append((s.key, s.size, s.mtime, v))
            cache.put_many(rows)
            new += len(rows)
            done += len(chunk)
            progress(done, total, f"Fotografije: {done} od {total}")
    finally:
        if own_cache:
            cache.close()
    used = [s for s in col.samples if s.key in vecs]
    if unreadable:
        col.skip("ne može se pročitati", unreadable)
    progress(total, total, "Učim i proveravam…")
    X = np.array([vecs[s.key] for s in used]) if used else np.zeros((0, EMBED_DIM))
    model, results = evaluate(X, [s.group for s in used], [s.case for s in used], groups)
    payload, exported = None, None
    if model is not None:
        when = (now or datetime.now()).isoformat(timespec="seconds")
        payload = payload_of(model, results, {
            "created_at": when, "by": getattr(user, "username", None), "host": storage.hostname(),
            "version": __version__, "photos": len(used), "skipped": col.skipped,
            "seconds": round(time.time() - t0, 1)})
        exported = classifier_path(db)
        write_classifier(exported, payload)
    return Training(results, payload, len(used), new, unreadable, time.time() - t0, col, exported)


def results_of(payload: dict | None) -> list:
    """The table rows (GroupResult) of a classifier file."""
    out = []
    for d in (payload or {}).get("results", ()):
        r = GroupResult(d["key"], d["label"])
        for k, v in d.items():
            if hasattr(r, k):
                setattr(r, k, v)
        out.append(r)
    return out


def percent(x: float | None) -> str:
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:.1f} %".replace(".", ",")
