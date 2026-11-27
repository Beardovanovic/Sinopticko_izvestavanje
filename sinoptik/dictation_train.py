"""Obuka diktata – training round of the per-user dictation models on the strong machine (v0.51).

Bojan, 27 Nov 2026 (fixed rules): learning is SEPARATE PER USER – a user's audio trains only that user's model; a
fixed test set of up to 20 hours per user (role 'test') is never trained on and never deleted; all other audio is
deleted only after the round that used it finished; a round runs every 14 days by default (dictation_learn.due),
or when the Administrator asks for one (S_REQUEST); it runs unattended (night / weekend) on a second, strong PC,
without internet and without any outside service. The GPU of that PC is not known in advance: the device plan is
measured at run time (plan_device) and the CPU is allowed as a slow fallback.

    python -m sinoptik.dictation_train [--ako-treba] [--korisnik USER] [--uredjaj auto|cuda|cpu]
                                       [--osnova FOLDER] [--suvo] [--config sinoptik.ini]
    Sinoptik: main.py --obuka-diktata ...    („Obuka diktata.bat”, task „Sinoptik\\Obuka diktata”)

A round, for every user with new labelled audio (dictation_learn.passages of role 'train' clips):

  1. the test passages of the user (role 'test'); less than TEST_MIN_SECONDS: the round is 'skipped' with a
     message for the Administrator, nothing is trained or deleted;
  2. the adopted state (base + the user's previous LoRA adapter, or the base) transcribes the test set;
  3. LoRA training continues the previous adapter (or starts a new one) on the train passages;
  4. the new adapter transcribes the same test set; both are scored with dictation_compare (weighted errors);
  5. only a lower weighted error is adopted: LoRA merged into the base, converted to CTranslate2 (int8_float16)
     and written as the user's next package (dictation_models), which the dictation PCs then copy;
  6. the round finished (adopted or kept): the used train clips get the round's id and their audio is deleted
     (the text pairs stay). A failed round deletes nothing.

Heavy packages (torch, transformers, peft, accelerate, optional bitsandbytes) are only on the strong machine
(„Pripremi racunar za obuku diktata.bat”); this module imports them lazily (HFTrainer), so the round logic is
tested with a fake trainer. Exit codes: 0 done / nothing to do / not due / another run holds the lock,
1 a user's round failed, 2 the database cannot be opened or the machine is not prepared (packages, base model).
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import math
import os
import random
import shutil
import sys
import tempfile
import time
import traceback
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from . import dictation, storage
from . import dictation_compare as dc
from . import dictation_learn as dl
from . import dictation_models as dm

LOG_FILE = "obuka_diktata.log"
INI_SECTION = "obuka"
BASE_NAME = "whisper-large-v3"
BASE_REPO = "openai/whisper-large-v3"
LOCK_STALE = timedelta(hours=12)         # a lock older than this belongs to a run that died
HEARTBEAT_SECONDS = 600                  # a running round refreshes its lock this often
MIN_PASSAGE = 0.3                        # s; shorter slices are not worth a Whisper window
LORA_TARGETS = ("q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2")
MAX_LABEL_TOKENS = 444                   # Whisper's decoder sees 448 positions, 4 go to the prefix tokens
MAX_NEW_TOKENS = 440
EFFECTIVE_BATCH = 8                      # batch × gradient accumulation
GB = 1024 ** 3
TRAIN_PACKAGES = ("torch", "transformers", "peft", "accelerate")
PREPARE_BAT = "Pripremi racunar za obuku diktata.bat"


class SetupError(Exception):
    """The strong machine is not ready (packages, base model, GPU asked for but missing): exit code 2."""


class MissingPackages(SetupError):
    def __init__(self, names):
        self.names = list(names)
        super().__init__(f"nedostaju paketi za obuku: {', '.join(self.names)} – pokrenite '{PREPARE_BAT}'")


# ---------------------------------------------------------------- log
def log_path() -> Path:
    return storage.machine_dir() / LOG_FILE


def _log(line: str) -> None:
    """Like main._log: the scheduled task has no window, every line goes to %PROGRAMDATA%\\Sinoptik\\
    obuka_diktata.log as well."""
    try:
        p = log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")
    except OSError:
        pass
    print(line, file=sys.stderr if line.startswith("GREŠKA") else sys.stdout, flush=True)


def _hours(seconds: float) -> str:
    return f"{dc.num(seconds / 3600)} h"


def _minutes(seconds: float) -> str:
    return f"{seconds / 60:.0f} min"


# ---------------------------------------------------------------- settings ([obuka] in sinoptik.ini)
@dataclass
class Settings:
    base: Path | None = None             # [obuka] osnova: HF-format base model folder
    lora_r: int = 32                     # [obuka] lora_r
    epochs: int = 2                      # [obuka] epohe
    lr: float = 1e-4                     # [obuka] lr – conservative: the model keeps learning round after round
    batch: int | None = None             # [obuka] batch – None: from the device plan
    beams: int = 1                       # [obuka] beam – decoding of the test set (same for old and new)
    test_max_hours: float = 0.0          # [obuka] test_sati – 0: the whole test set (up to 20 h)
    workdir: Path | None = None          # [obuka] rad – folder for the round's temporary files (merged model ~3 GB)


def _ini(source: Path | None, key: str) -> str | None:
    """[obuka] key: first from the ini given with --config, then sinoptik.ini next to the program / %PROGRAMDATA%."""
    if source and Path(source).is_file():
        import configparser
        cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
        try:
            cp.read(source, encoding="utf-8")
            if cp.has_option(INI_SECTION, key):
                return cp.get(INI_SECTION, key)
        except (OSError, configparser.Error):
            pass
    try:
        return storage.ini_value(INI_SECTION, key)
    except Exception:                                        # noqa: BLE001 (unreadable ini: defaults)
        return None


def load_settings(source: Path | None = None) -> Settings:
    s = Settings()

    def get(key, conv, default):
        v = (_ini(source, key) or "").strip()
        if not v:
            return default
        try:
            return conv(v.replace(",", ".") if conv is float else v)
        except ValueError:
            _log(f"UPOZORENJE: [obuka] {key} = {v} nije ispravno – koristi se {default}")
            return default

    def folder(v):
        p = Path(os.path.expandvars(v))
        return p if p.is_absolute() else storage.app_dir() / p
    s.base = get("osnova", folder, None)
    s.lora_r = max(1, get("lora_r", int, s.lora_r))
    s.epochs = max(1, get("epohe", int, s.epochs))
    s.lr = get("lr", float, s.lr)
    b = get("batch", int, 0)
    s.batch = b if b > 0 else None
    s.beams = max(1, get("beam", int, s.beams))
    s.test_max_hours = max(0.0, get("test_sati", float, 0.0))
    s.workdir = get("rad", folder, None)
    return s


def default_base() -> Path:
    return dictation.model_root() / "_obuka" / BASE_NAME


# ---------------------------------------------------------------- device plan (measured at run time)
@dataclass
class DevicePlan:
    device: str                          # cuda | cpu
    level: int                           # 0 roomy GPU … 2 small GPU, 3 CPU (step_down goes one level lower)
    index: int = 0                       # CUDA device
    gpu: str = ""
    free_gb: float | None = None
    fp16: bool = False
    load_8bit: bool = False
    checkpointing: bool = False
    train_encoder: bool = True
    batch: int = 1
    accum: int = EFFECTIVE_BATCH
    note: str = ""

    def describe(self) -> str:
        if self.device == "cpu":
            head = "procesor (CPU), fp32"
        else:
            free = f", {dc.num(self.free_gb)} GB slobodno" if self.free_gb is not None else ""
            head = f"CUDA {self.gpu or self.index}{free}: " + ("8-bit osnova" if self.load_8bit else "fp16")
        parts = [head, f"batch {self.batch}×{self.accum}"]
        if self.checkpointing:
            parts.append("gradient checkpointing")
        if not self.train_encoder:
            parts.append("enkoder zamrznut")
        return ", ".join(parts) + (f" – {self.note}" if self.note else "")


def cuda_probe() -> list[tuple[str, int, int]]:
    """(name, free bytes, total bytes) of every CUDA device torch sees; [] without torch or CUDA."""
    try:
        import torch
        if not torch.cuda.is_available():
            return []
        out = []
        for i in range(torch.cuda.device_count()):
            free, total = torch.cuda.mem_get_info(i)
            out.append((torch.cuda.get_device_name(i), int(free), int(total)))
        return out
    except Exception:                                        # noqa: BLE001 (no torch, broken driver: CPU)
        return []


def has_bitsandbytes() -> bool:
    try:
        return importlib.util.find_spec("bitsandbytes") is not None
    except (ImportError, ValueError):
        return False


def _with_batch(plan: DevicePlan, batch: int | None) -> DevicePlan:
    if batch:
        plan.batch = batch
        plan.accum = max(1, EFFECTIVE_BATCH // batch)
    return plan


def cpu_plan(note: str = "obuka na procesoru je vrlo spora (može trajati danima)") -> DevicePlan:
    return DevicePlan("cpu", 3, batch=1, accum=EFFECTIVE_BATCH, note=note)


def gpu_plan(level: int, index: int = 0, gpu: str = "", free_gb: float | None = None,
             eight_bit: bool | None = None) -> DevicePlan:
    """Level 0 (≥12 GB free): fp16, batch 4; 1 (7–12 GB): fp16 + gradient checkpointing, batch 1 × 8;
    2 (<7 GB): 8-bit base (bitsandbytes) or, without it, fp16 + checkpointing with the encoder frozen."""
    p = DevicePlan("cuda", level, index, gpu, free_gb, fp16=True)
    if level == 0:
        p.batch, p.accum = 4, EFFECTIVE_BATCH // 4
    elif level == 1:
        p.checkpointing = True
    else:
        p.checkpointing = True
        if has_bitsandbytes() if eight_bit is None else eight_bit:
            p.load_8bit = True
        else:
            p.train_encoder = False
    return p


def plan_device(choice: str = "auto", probe: Callable[[], list] | None = None, batch: int | None = None,
                eight_bit: bool | None = None) -> DevicePlan:
    """What the machine can do now: the CUDA device with the most free memory (torch.cuda.mem_get_info), else the
    CPU. probe() -> [(name, free bytes, total bytes), ...] is injectable for tests."""
    if choice == "cpu":
        return _with_batch(cpu_plan("zadato --uredjaj cpu; obuka na procesoru je vrlo spora"), batch)
    devices = (probe or cuda_probe)()
    if not devices:
        if choice == "cuda":
            raise SetupError("grafička kartica (CUDA) nije dostupna – proverite drajver ili pokrenite sa "
                             "--uredjaj cpu")
        return _with_batch(cpu_plan("nema CUDA grafičke kartice; obuka na procesoru je vrlo spora"), batch)
    index, (name, free, _total) = max(enumerate(devices), key=lambda d: d[1][1])
    gb = free / GB
    level = 0 if gb >= 12 else 1 if gb >= 7 else 2
    return _with_batch(gpu_plan(level, index, name, round(gb, 1), eight_bit), batch)


def step_down(plan: DevicePlan, eight_bit: bool | None = None) -> DevicePlan | None:
    """One level lower after CUDA ran out of memory; None below the CPU."""
    if plan.device == "cpu":
        return None
    if plan.level >= 2:
        return cpu_plan("grafička kartica nema dovoljno memorije; obuka na procesoru je vrlo spora")
    p = gpu_plan(plan.level + 1, plan.index, plan.gpu, plan.free_gb, eight_bit)
    p.note = "spušteno posle nedostatka memorije"
    return p


def missing_packages() -> list[str]:
    out = []
    for name in TRAIN_PACKAGES:
        try:
            if importlib.util.find_spec(name) is None:
                out.append(name)
        except (ImportError, ValueError):
            out.append(name)
    return out


def check_base(base: Path) -> None:
    base = Path(base)
    weights = any(base.glob("*.safetensors")) or any(base.glob("pytorch_model*.bin")) if base.is_dir() else False
    if not (base / "config.json").is_file() or not (base / "preprocessor_config.json").is_file() or not weights:
        raise SetupError(f"nema osnovnog modela za obuku u {base} – pokrenite '{PREPARE_BAT}'")


def gpu_report() -> list[str]:
    """What torch sees (for „Pripremi racunar za obuku diktata”); nothing is required."""
    lines = []
    try:
        import torch
        lines.append(f"torch {torch.__version__}, CUDA {torch.version.cuda or 'nije u ovom paketu'}")
    except Exception as e:                                   # noqa: BLE001
        return [f"torch nije dostupan ({e})"]
    devs = cuda_probe()
    for i, (name, free, total) in enumerate(devs):
        lines.append(f"GPU {i}: {name}, slobodno {dc.num(free / GB)} od {dc.num(total / GB)} GB")
    if not devs:
        lines.append("torch ne vidi CUDA grafičku karticu – obuka će raditi na procesoru (vrlo sporo)")
    lines.append(f"bitsandbytes (8-bit): {'da' if has_bitsandbytes() else 'ne'}")
    lines.append(f"Plan: {plan_device().describe()}")
    return lines


# ---------------------------------------------------------------- examples
@dataclass
class Item:
    clip: dl.Clip
    start: float
    end: float
    text: str

    @property
    def seconds(self) -> float:
        return self.end - self.start


class Examples(Sequence):
    """(float32 16 kHz audio slice, target text) pairs. The audio is decoded on demand with a small cache of whole
    clips (a 20 h test set does not fit in memory); groups() keeps the passages of one clip together."""

    def __init__(self, db, items: list[Item], cache: int = 4):
        self.db, self.items, self._cache, self._size = db, list(items), OrderedDict(), cache

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, i):
        it = self.items[i]
        a = self._audio(it.clip)
        s, e = int(it.start * dl.SAMPLE_RATE), int(it.end * dl.SAMPLE_RATE)
        return a[s:e], it.text

    def _audio(self, c: dl.Clip):
        if c.id in self._cache:
            self._cache.move_to_end(c.id)
            return self._cache[c.id]
        import numpy as np
        a = np.asarray(dl.load_audio(self.db, c), dtype="float32")
        self._cache[c.id] = a
        while len(self._cache) > self._size:
            self._cache.popitem(last=False)
        return a

    @property
    def texts(self) -> list[str]:
        return [it.text for it in self.items]

    @property
    def seconds(self) -> float:
        return sum(it.seconds for it in self.items)

    @property
    def clip_ids(self) -> list[int]:
        return sorted({it.clip.id for it in self.items})

    def groups(self) -> list[list[int]]:
        out: dict[int, list[int]] = {}
        for i, it in enumerate(self.items):
            out.setdefault(it.clip.id, []).append(i)
        return list(out.values())


def _audio_present(db, c: dl.Clip) -> bool:
    folders = (dl.audio_dir(db), dl.local_dir() / dl.PENDING_DIR)
    return any(dl.clip_path(f, c.token).is_file() for f in folders)


def _clips(conn, where: str, args) -> list[dl.Clip]:
    cur = conn.execute(f"SELECT * FROM dictation_clips WHERE {where} ORDER BY id", args)
    names = [d[0] for d in cur.description]
    return [dl.Clip.from_row(dict(zip(names, r))) for r in cur.fetchall()]


def _items(db, clips: list[dl.Clip], cap_seconds: float = 0.0) -> tuple[list[Item], int]:
    """Training passages of the clips whose audio is there (and the number of clips whose audio was not found)."""
    out, missing, total = [], 0, 0.0
    for c in clips:
        ps = dl.passages(c)
        if not ps:
            continue
        if not _audio_present(db, c):
            missing += 1
            continue
        for p in ps:
            end = min(p.end, c.seconds) if c.seconds else p.end
            if end - p.start >= MIN_PASSAGE and p.text.strip():
                out.append(Item(c, p.start, end, dictation.transliterate(p.text.strip())))
                total += end - p.start
        if cap_seconds and total >= cap_seconds:
            break
    return out, missing


@dataclass
class UserPlan:
    username: str
    test: list[Item] = field(default_factory=list)
    train: list[Item] = field(default_factory=list)
    missing: int = 0
    unusable: list[int] = field(default_factory=list)   # train clips whose text matches nothing in their audio

    @property
    def test_seconds(self) -> float:
        return sum(i.seconds for i in self.test)

    @property
    def train_seconds(self) -> float:
        return sum(i.seconds for i in self.train)

    @property
    def test_short(self) -> bool:
        return self.test_seconds < dl.TEST_MIN_SECONDS


def plan_user(db, username: str, settings: Settings) -> UserPlan:
    conn = db.conn
    test_clips = _clips(conn, "username=? AND role='test' AND audio IN ('ok','local')", (username,))
    train_clips = _clips(conn, "username=? AND role='train' AND audio IN ('ok','local') AND round_id IS NULL",
                         (username,))
    test, m1 = _items(db, test_clips, settings.test_max_hours * 3600)
    train, m2 = _items(db, train_clips)
    used = {it.clip.id for it in train}
    unusable = [c.id for c in train_clips if c.id not in used and not dl.passages(c)]
    return UserPlan(username, test, train, m1 + m2, unusable)


def users_with_clips(conn, only: str | None = None) -> list[str]:
    if only:
        return [only] if conn.execute("SELECT 1 FROM dictation_clips WHERE username=? LIMIT 1",
                                      (only,)).fetchone() else []
    return [r[0] for r in conn.execute("SELECT DISTINCT username FROM dictation_clips ORDER BY username")]


def previous_adapter(root: Path, username: str) -> Path | None:
    """The LoRA adapter of the user's current package, which the next round continues; None: a new adapter."""
    v = dm.current(root, username).get("version")
    if not v:
        return None
    d = dm.version_dir(root, username, v) / "adapter"
    return d if d.is_dir() and any(d.iterdir()) else None


# ---------------------------------------------------------------- scoring
def evaluate(references: list[str], hypotheses: list[str], terms: set[str] | None = None) -> dc.Score:
    if len(references) != len(hypotheses):
        raise ValueError(f"prepisa {len(hypotheses)}, a test delova {len(references)}")
    terms = dc.important_words() if terms is None else terms
    total = dc.Score()
    for ref, hyp in zip(references, hypotheses):
        total.add(dc.score(dc.align(dc.normalize(ref), dc.normalize(hyp or "")), terms))
    return total


# ---------------------------------------------------------------- trainer
class Trainer(Protocol):
    """What a round needs from the ML side. transcribe(None, …) is the adopted state (base + previous adapter, or
    the base) and is called before train(); transcribe(adapter, …) the adapter train() just returned."""
    plan: DevicePlan | None
    heartbeat: Callable[[], None] | None

    def prepare(self, base: Path, previous_adapter: Path | None, device_plan: DevicePlan) -> None: ...

    def train(self, examples: Sequence) -> Path: ...

    def transcribe(self, adapter_dir: Path | None, examples: Sequence) -> list[str]: ...

    def export(self, adapter_dir: Path, out_dir: Path) -> Path: ...

    def close(self) -> None: ...


class HFTrainer:
    """Hugging Face transformers + peft (LoRA) Whisper fine-tuning; torch & co. are imported here only."""

    def __init__(self, settings: Settings, workdir: Path, log: Callable[[str], None] = _log):
        missing = missing_packages()
        if missing:
            raise MissingPackages(missing)
        import torch
        import transformers
        from packaging.version import Version
        self.torch = torch
        # transformers 4.56 renamed from_pretrained(torch_dtype=…) to dtype=…
        self._dtype_kw = "dtype" if Version(transformers.__version__) >= Version("4.56") else "torch_dtype"
        self.s, self.work, self.log = settings, Path(workdir), log
        self.plan: DevicePlan | None = None
        self.heartbeat: Callable[[], None] | None = None
        self.model = None
        self.processor = None
        self.base: Path | None = None
        self.previous: Path | None = None
        self._trained: Path | None = None
        self._first_step_done = False
        self._n = 0
        if torch.cuda.is_available():
            torch.backends.cuda.matmul.allow_tf32 = True
        torch.set_num_threads(max(1, os.cpu_count() or 1))

    # -- model
    @property
    def device(self):
        p = self.plan
        return self.torch.device(f"cuda:{p.index}" if p and p.device == "cuda" else "cpu")

    def _whisper(self):
        """The WhisperForConditionalGeneration inside the PeftModel (LoRA layers are injected into it)."""
        return self.model.get_base_model()

    def prepare(self, base: Path, previous_adapter: Path | None, device_plan: DevicePlan) -> None:
        self.close()
        self.base, self.previous, self.plan = Path(base), previous_adapter, device_plan
        self._trained = None
        self._load()

    def _load(self) -> None:
        torch = self.torch
        from peft import LoraConfig, PeftModel, get_peft_model
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
        p = self.plan
        self.processor = WhisperProcessor.from_pretrained(str(self.base), language="serbian", task="transcribe")
        kw = {"low_cpu_mem_usage": True, self._dtype_kw: torch.float16 if p.device == "cuda" else torch.float32}
        if p.load_8bit:
            from transformers import BitsAndBytesConfig
            kw["quantization_config"] = BitsAndBytesConfig(load_in_8bit=True)
            kw["device_map"] = {"": p.index}
        model = WhisperForConditionalGeneration.from_pretrained(str(self.base), **kw)
        if not p.load_8bit:
            model.to(self.device)
        model.config.use_cache = False
        model.config.forced_decoder_ids = None               # language / task are given to generate()
        model.generation_config.forced_decoder_ids = None
        if p.load_8bit:
            from peft import prepare_model_for_kbit_training
            model = prepare_model_for_kbit_training(
                model, use_gradient_checkpointing=True, gradient_checkpointing_kwargs={"use_reentrant": False})
        elif p.checkpointing:
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        if self.previous:
            model = PeftModel.from_pretrained(model, str(self.previous), is_trainable=True)
        else:
            parts = "encoder|decoder" if p.train_encoder else "decoder"
            model = get_peft_model(model, LoraConfig(
                r=self.s.lora_r, lora_alpha=2 * self.s.lora_r, lora_dropout=0.05, bias="none",
                target_modules=rf".*\.({parts})\..*\.({'|'.join(LORA_TARGETS)})"))
        if not p.train_encoder:
            for name, prm in model.named_parameters():
                if "lora_" in name and ".encoder." in name:
                    prm.requires_grad = False
        self.model = model
        trainable = sum(q.numel() for q in model.parameters() if q.requires_grad)
        self.log(f"  model: {self.base.name}, adapter: {'nastavak ' + str(self.previous) if self.previous else 'nov'},"
                 f" {trainable / 1e6:.1f} M parametara za obuku; {p.describe()}")

    def close(self) -> None:
        self.model = None
        gc.collect()
        if self.torch.cuda.is_available():
            self.torch.cuda.empty_cache()

    # -- data
    def _features(self, audios):
        f = self.processor.feature_extractor(list(audios), sampling_rate=dl.SAMPLE_RATE, return_tensors="pt")
        dtype = self._whisper().model.encoder.conv1.weight.dtype
        return f.input_features.to(self.device, dtype=dtype)

    def _labels(self, texts):
        tok = self.processor.tokenizer
        start = self._whisper().config.decoder_start_token_id
        seqs = []
        for t in texts:
            ids = tok(t).input_ids                           # <|startoftranscript|><|sr|><|transcribe|>… <|eot|>
            if ids and ids[0] == start:
                ids = ids[1:]                                # the model puts the start token in front itself
            seqs.append(ids[:MAX_LABEL_TOKENS])
        n = max(len(s) for s in seqs)
        lab = self.torch.full((len(seqs), n), -100, dtype=self.torch.long)
        for i, s in enumerate(seqs):
            lab[i, :len(s)] = self.torch.tensor(s, dtype=self.torch.long)
        return lab.to(self.device)

    def _is_oom(self, e: BaseException) -> bool:
        oom = getattr(self.torch.cuda, "OutOfMemoryError", ())
        return (oom and isinstance(e, oom)) or "out of memory" in str(e).lower()

    def _beat(self) -> None:
        if self.heartbeat:
            self.heartbeat()

    # -- the three steps
    def transcribe(self, adapter_dir: Path | None, examples: Sequence) -> list[str]:
        if adapter_dir is None and self._trained is not None:
            raise RuntimeError("stanje pre obuke se meri pre train()")
        if adapter_dir is not None and Path(adapter_dir) != self._trained:
            raise ValueError(f"adapter {adapter_dir} nije upravo obučen")
        torch, model = self.torch, self._whisper()
        self.model.eval()
        cuda = self.plan.device == "cuda"
        b = max(1, self.plan.batch * 2) if cuda else 1
        out: list[str] = []
        i, n, t0, last = 0, len(examples), time.monotonic(), time.monotonic()
        with torch.inference_mode():
            while i < n:
                items = [examples[k] for k in range(i, min(i + b, n))]
                try:
                    feats = self._features(a for a, _ in items)
                    with torch.autocast("cuda", dtype=torch.float16, enabled=cuda):
                        ids = model.generate(input_features=feats, language="sr", task="transcribe",
                                             max_new_tokens=MAX_NEW_TOKENS, num_beams=self.s.beams, use_cache=True)
                except Exception as e:
                    if self._is_oom(e) and b > 1:
                        b //= 2
                        self.close_cache()
                        continue
                    raise
                out += [dictation.transliterate(t).strip()
                        for t in self.processor.batch_decode(ids, skip_special_tokens=True)]
                i += len(items)
                if time.monotonic() - last > 300:
                    self.log(f"    prepis {i}/{n} ({(time.monotonic() - t0) / 60:.0f} min)")
                    last = time.monotonic()
                    self._beat()
        return out

    def close_cache(self) -> None:
        gc.collect()
        if self.torch.cuda.is_available():
            self.torch.cuda.empty_cache()

    def train(self, examples: Sequence) -> Path:
        """LoRA training; CUDA out of memory before the first optimizer step: one level lower and again."""
        while True:
            try:
                return self._train(examples)
            except Exception as e:
                if not self._is_oom(e) or self._first_step_done:
                    raise
                lower = step_down(self.plan)
                if lower is None:
                    raise
                self.log(f"  premalo memorije ({str(e)[:120]}) – prelazim na: {lower.describe()}")
                self.plan = lower
                self.close()
                self._load()

    def _train(self, examples: Sequence) -> Path:
        torch = self.torch
        from transformers import get_linear_schedule_with_warmup
        p, model = self.plan, self.model
        self._first_step_done = False
        model.train()
        params = [q for q in model.parameters() if q.requires_grad]
        if not params:
            raise RuntimeError("nema parametara za obuku")
        opt = torch.optim.AdamW(params, lr=self.s.lr, weight_decay=0.01)
        n = len(examples)
        per_epoch = math.ceil(math.ceil(n / p.batch) / p.accum)
        total = max(1, per_epoch * self.s.epochs)
        sched = get_linear_schedule_with_warmup(opt, max(1, total // 20), total)
        cuda = p.device == "cuda"
        if hasattr(torch, "amp") and hasattr(torch.amp, "GradScaler"):
            scaler = torch.amp.GradScaler("cuda", enabled=cuda)
        else:                                                # torch < 2.3
            scaler = torch.cuda.amp.GradScaler(enabled=cuda)
        groups = examples.groups() if hasattr(examples, "groups") else [[i] for i in range(n)]
        step, t0, last, loss_sum, loss_n = 0, time.monotonic(), time.monotonic(), 0.0, 0
        for epoch in range(self.s.epochs):
            rng = random.Random(1000 + epoch)
            order_groups = list(groups)
            rng.shuffle(order_groups)                        # clips in random order, a clip's passages together
            order = [i for g in order_groups for i in g]
            batches = [order[k:k + p.batch] for k in range(0, len(order), p.batch)]
            opt.zero_grad(set_to_none=True)
            for bi, idx in enumerate(batches):
                items = [examples[i] for i in idx]
                feats = self._features(a for a, _ in items)
                labels = self._labels([t for _, t in items])
                with torch.autocast("cuda", dtype=torch.float16, enabled=cuda):
                    loss = model(input_features=feats, labels=labels).loss / p.accum
                scaler.scale(loss).backward()
                loss_sum, loss_n = loss_sum + float(loss.detach()) * p.accum, loss_n + 1
                if (bi + 1) % p.accum == 0 or bi + 1 == len(batches):
                    scaler.unscale_(opt)
                    torch.nn.utils.clip_grad_norm_(params, 1.0)
                    scaler.step(opt)
                    scaler.update()
                    opt.zero_grad(set_to_none=True)
                    sched.step()
                    step += 1
                    self._first_step_done = True
                    if time.monotonic() - last > 300 or step == total:
                        self.log(f"    korak {step}/{total}, epoha {epoch + 1}/{self.s.epochs}, gubitak "
                                 f"{loss_sum / max(1, loss_n):.3f} ({(time.monotonic() - t0) / 60:.0f} min)")
                        loss_sum, loss_n, last = 0.0, 0, time.monotonic()
                        self._beat()
        self._n += 1
        out = self.work / f"adapter_{self._n}"
        shutil.rmtree(out, ignore_errors=True)
        model.save_pretrained(str(out))
        self._trained = out
        model.eval()
        return out

    def export(self, adapter_dir: Path, out_dir: Path) -> Path:
        """LoRA merged into a fresh base (fp32 on the CPU, saved fp16), then CTranslate2 int8_float16 with the
        tokenizer and the feature extractor (128 mel bands of large-v3), so faster-whisper loads it as it is."""
        torch = self.torch
        from ctranslate2.converters import TransformersConverter
        from peft import PeftModel
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
        self.close()                                         # the GPU copy is not needed any more
        merged = self.work / "spojeni"
        shutil.rmtree(merged, ignore_errors=True)
        base = WhisperForConditionalGeneration.from_pretrained(str(self.base), low_cpu_mem_usage=True,
                                                               **{self._dtype_kw: torch.float32})
        model = PeftModel.from_pretrained(base, str(adapter_dir)).merge_and_unload()
        model = model.to(torch.float16)
        model.save_pretrained(str(merged), safe_serialization=True)
        WhisperProcessor.from_pretrained(str(self.base)).save_pretrained(str(merged))
        del model, base
        gc.collect()
        for f in ("tokenizer.json", "preprocessor_config.json"):
            if not (merged / f).is_file() and (self.base / f).is_file():
                shutil.copy2(self.base / f, merged / f)
        copy = [f for f in ("tokenizer.json", "preprocessor_config.json") if (merged / f).is_file()]
        if len(copy) < 2:
            raise RuntimeError("osnovni model nema tokenizer.json / preprocessor_config.json")
        out_dir = Path(out_dir)
        TransformersConverter(str(merged), copy_files=copy, load_as_float16=True).convert(
            str(out_dir), quantization="int8_float16", force=True)
        shutil.rmtree(merged, ignore_errors=True)
        for f in ("model.bin", "config.json", *copy):
            if not (out_dir / f).is_file():
                raise RuntimeError(f"pretvaranje u CTranslate2 nije uspelo (nema {f})")
        return out_dir


# ---------------------------------------------------------------- database: settings, lock, rounds
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _get(conn, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def _put(conn, key: str, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE key=?", (key,))
    else:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))


def acquire_lock(conn, host: str, now: datetime | None = None) -> str | None:
    """Takes S_LOCK ('host|time'); returns the holder's value when another run holds a fresh lock."""
    now = now or datetime.now()
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = _get(conn, dl.S_LOCK)
        if cur:
            try:
                when = datetime.fromisoformat(cur.partition("|")[2])
            except ValueError:
                when = None
            if when and now - when < LOCK_STALE:
                conn.rollback()
                return cur
        _put(conn, dl.S_LOCK, f"{host}|{now.isoformat(timespec='seconds')}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return None


def _own_lock(conn, host: str) -> bool:
    cur = _get(conn, dl.S_LOCK) or ""
    return cur.partition("|")[0] == host


def refresh_lock(conn, host: str) -> None:
    with conn:
        if _own_lock(conn, host):
            _put(conn, dl.S_LOCK, f"{host}|{_now()}")


def release_lock(conn, host: str) -> None:
    with conn:
        if _own_lock(conn, host):
            _put(conn, dl.S_LOCK, None)


def _insert_round(conn, username: str, host: str, status: str = "running", **kw) -> int:
    cols = {"started_at": _now(), "host": host, "username": username, "status": status, **kw}
    if status != "running":
        cols.setdefault("finished_at", _now())
    with conn:
        cur = conn.execute(f"INSERT INTO dictation_rounds ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                           tuple(cols.values()))
    return cur.lastrowid


def _finish_round(conn, rid: int, status: str, **kw) -> None:
    cols = {"status": status, "finished_at": _now(), **kw}
    with conn:
        conn.execute(f"UPDATE dictation_rounds SET {', '.join(k + '=?' for k in cols)} WHERE id=?",
                     (*cols.values(), rid))


def close_interrupted(conn) -> int:
    """Rounds left 'running' by a run that died (power cut, task stopped): failed, their audio untouched."""
    with conn:
        cur = conn.execute("UPDATE dictation_rounds SET status='failed', finished_at=?, message=? WHERE "
                           "status='running'", (_now(), "prekinuto (računar ugašen ili obuka zaustavljena)"))
    return cur.rowcount


def mark_used(conn, clip_ids, round_id: int) -> None:
    with conn:
        conn.executemany("UPDATE dictation_clips SET round_id=? WHERE id=? AND role='train'",
                         [(round_id, int(i)) for i in clip_ids])


# ---------------------------------------------------------------- the round
def _skip_message(p: UserPlan) -> str:
    return (f"premalo test snimaka: {_minutes(p.test_seconds)}, potrebno {_minutes(dl.TEST_MIN_SECONDS)} – "
            "prekucajte diktate (Treniraj naš model)")


def train_user(db, trainer: Trainer, p: UserPlan, plan: DevicePlan, base: Path, work: Path, host: str,
               log: Callable[[str], None] = _log) -> bool:
    """One user's round; True when it finished (adopted or kept), False when it failed."""
    conn, u = db.conn, p.username
    root = dl.model_dir(db)
    rid = _insert_round(conn, u, host, train_seconds=p.train_seconds, test_seconds=p.test_seconds,
                        device=plan.describe())
    log(f"{u}: obuka (krug {rid}) – test {_hours(p.test_seconds)} ({len(p.test)} delova), za obuku "
        f"{_hours(p.train_seconds)} ({len(p.train)} delova)")
    uwork = work / dm.safe_name(u)
    uwork.mkdir(parents=True, exist_ok=True)
    before = after = None
    t0 = time.monotonic()
    try:
        test, train = Examples(db, p.test), Examples(db, p.train)
        refs = test.texts
        prev = previous_adapter(root, u)
        prev_version = dm.current(root, u).get("version") if prev else None
        trainer.prepare(base, prev, plan)
        before = evaluate(refs, trainer.transcribe(None, test))
        log(f"  pre obuke: ponderisana greška {dc.pct(before.weighted)}, greške po reči {dc.pct(before.wer)}")
        adapter = trainer.train(train)
        after = evaluate(refs, trainer.transcribe(adapter, test))
        log(f"  posle obuke: ponderisana greška {dc.pct(after.weighted)}, greške po reči {dc.pct(after.wer)}")
        used = getattr(trainer, "plan", None) or plan
        scores = {"wer_before": before.weighted, "wer_after": after.weighted, "plain_before": before.wer,
                  "plain_after": after.wer, "device": used.describe()}
        if after.weighted < before.weighted:
            ct2 = trainer.export(adapter, uwork / "model")
            version = dm.next_version(root, u)
            info = {"base": base.name, "wer": after.weighted, "plain": after.wer, "wer_before": before.weighted,
                    "test_hours": round(p.test_seconds / 3600, 3), "train_hours": round(p.train_seconds / 3600, 3),
                    "device": used.describe(), "round_id": rid, "continued_from": prev_version}
            pkg = dm.write_package(root, u, version, ct2, adapter, info)
            dm.adopt(root, u, version)
            dm.record_adopted(conn, u, version, dm.read_json(pkg / dm.MANIFEST) or info)
            msg = f"usvojen model v{version}: ponderisana greška {dc.pct(before.weighted)} → {dc.pct(after.weighted)}"
            _finish_round(conn, rid, "adopted", version=version, message=msg, **scores)
        else:
            msg = (f"zadržan postojeći model: nova ponderisana greška {dc.pct(after.weighted)} nije manja od "
                   f"{dc.pct(before.weighted)}")
            _finish_round(conn, rid, "kept", message=msg, **scores)
        log(f"  {msg} ({(time.monotonic() - t0) / 60:.0f} min)")
    except Exception as e:                                   # noqa: BLE001 (one user's failure stops nobody else)
        msg = f"greška: {e}"[:1000]
        try:
            _finish_round(conn, rid, "failed", message=msg,
                          wer_before=before.weighted if before else None, plain_before=before.wer if before else None,
                          wer_after=after.weighted if after else None, plain_after=after.wer if after else None)
        except Exception as e2:                              # noqa: BLE001
            log(f"GREŠKA: krug {rid} nije upisan: {e2}")
        log(f"GREŠKA: {u}: obuka nije uspela – {e}; snimci se ne brišu")
        log("  " + "".join(traceback.format_exception(type(e), e, e.__traceback__))[-3000:].replace("\n", "\n  "))
        return False
    finally:
        try:
            trainer.close()
        except Exception:                                    # noqa: BLE001
            pass
        shutil.rmtree(uwork, ignore_errors=True)
    # the round finished: the train audio it used is not needed any more (the text pairs stay); so is the audio of
    # train clips the round examined and could not use (their signed text matches nothing that was said)
    try:
        ids = sorted({it.clip.id for it in p.train} | set(p.unusable))
        mark_used(conn, ids, rid)
        n = dl.delete_audio(db, ids)
        log(f"  obrisano {n} snimaka korišćenih u obuci; test snimci ostaju")
    except Exception as e:                                   # noqa: BLE001
        log(f"UPOZORENJE: {u}: snimci posle obuke nisu obrisani: {e}")
    return True


def _dry(db, plans: list[UserPlan], base: Path, device: str, settings: Settings, probe, log) -> int:
    root = dl.model_dir(db)
    log(f"Suvo (bez obuke i brisanja): {len(plans)} korisnika, modeli u {root}")
    missing = missing_packages()
    log("Paketi za obuku: " + ("svi su tu" if not missing else "nedostaju " + ", ".join(missing)))
    try:
        check_base(base)
        log(f"Osnovni model: {base}")
    except SetupError as e:
        log(f"UPOZORENJE: {e}")
    try:
        log(f"Uređaj: {plan_device(device, probe, settings.batch).describe()}")
    except SetupError as e:
        log(f"UPOZORENJE: {e}")
    for p in plans:
        v = dm.current(root, p.username).get("version")
        what = ("nema novih snimaka za obuku" if not p.train else _skip_message(p) if p.test_short else "biće obučen")
        log(f"{p.username}: test {_hours(p.test_seconds)} ({len(p.test)} delova), za obuku {_hours(p.train_seconds)}"
            f" ({len(p.train)} delova), sada {'v' + str(v) if v else 'osnovni model'}"
            f"{', adapter za nastavak' if previous_adapter(root, p.username) else ''}"
            f"{f', {p.missing} snimaka nije nađeno' if p.missing else ''} → {what}")
    return 0


def run(db, make_trainer: Callable[[Path], Trainer], *, base: Path, user: str | None = None, device: str = "auto",
        dry: bool = False, if_due: bool = False, settings: Settings | None = None,
        probe: Callable[[], list] | None = None, log: Callable[[str], None] = _log) -> int:
    """The whole run on an open database. make_trainer(workdir) builds the trainer (SetupError when the machine
    is not prepared)."""
    conn = db.conn
    dl.create(conn)
    settings = settings or Settings()
    if if_due and not dl.due(conn):
        log(f"Obuka diktata nije na redu (poslednja {_get(conn, dl.S_LAST) or '–'}, na {dl.interval_days(conn)} dana).")
        return 0
    if dry:
        return _dry(db, [plan_user(db, u, settings) for u in users_with_clips(conn, user)], base, device, settings,
                    probe, log)
    host = storage.hostname()
    held = acquire_lock(conn, host)
    if held:
        log(f"Obuka diktata već radi ({held.replace('|', ' od ')}) – ovo pokretanje se preskače.")
        return 0
    parent = None
    if settings.workdir:
        try:
            Path(settings.workdir).mkdir(parents=True, exist_ok=True)
            parent = settings.workdir
        except OSError as e:
            log(f"UPOZORENJE: radni folder {settings.workdir} nije dostupan ({e}) – koristi se privremeni")
    work = Path(tempfile.mkdtemp(prefix="sinoptik_obuka_", dir=parent))
    try:
        return _run_locked(db, make_trainer, base, user, device, settings, probe, log, host, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            release_lock(conn, host)
        except Exception as e:                               # noqa: BLE001
            log(f"UPOZORENJE: zaključavanje obuke nije skinuto: {e}")


def _run_locked(db, make_trainer, base, user, device, settings, probe, log, host, work) -> int:
    conn = db.conn
    if close_interrupted(conn):
        log("Prethodna obuka je bila prekinuta; njeni krugovi su označeni kao neuspeli.")
    request = _get(conn, dl.S_REQUEST)
    if not user:                                             # a run for one user leaves the Administrator's request
        with conn:
            _put(conn, dl.S_REQUEST, None)
    log(f"Obuka diktata na {host}" + (f" (zatražio {request.partition('|')[2] or '?'})" if request else "")
        + (f", samo {user}" if user else ""))
    plans = [plan_user(db, u, settings) for u in users_with_clips(conn, user)]
    for p in plans:
        if p.missing:
            log(f"UPOZORENJE: {p.username}: {p.missing} snimaka nije nađeno u {dl.audio_dir(db)}")
        if not p.train:
            log(f"{p.username}: nema novih snimaka za obuku")
        elif p.test_short:
            msg = _skip_message(p)
            _insert_round(conn, p.username, host, "skipped", train_seconds=p.train_seconds,
                          test_seconds=p.test_seconds, message=msg)
            log(f"{p.username}: preskočen – {msg}")
    todo = [p for p in plans if p.train and not p.test_short]
    failed = 0
    if todo:
        try:
            trainer = make_trainer(work)
            plan = plan_device(device, probe, settings.batch)
        except Exception as e:                               # noqa: BLE001 (SetupError, or torch does not load)
            msg = str(e) if isinstance(e, SetupError) else f"paketi za obuku se ne učitavaju: {e}"
            for p in todo:
                _insert_round(conn, p.username, host, "failed", train_seconds=p.train_seconds,
                              test_seconds=p.test_seconds, message=msg)
            log(f"GREŠKA: {msg}")
            return 2
        log(f"Uređaj: {plan.describe()}")
        last = [time.monotonic()]

        def beat():
            if time.monotonic() - last[0] >= HEARTBEAT_SECONDS:
                refresh_lock(conn, host)
                last[0] = time.monotonic()
        if hasattr(trainer, "heartbeat"):
            trainer.heartbeat = beat
        for p in todo:
            refresh_lock(conn, host)
            failed += not train_user(db, trainer, p, plan, base, work, host, log)
            plan = getattr(trainer, "plan", None) or plan      # stepped down after out of memory: stays lower
    if not failed and not user:
        with conn:
            _put(conn, dl.S_LAST, _now())
    log(f"Obuka diktata završena: {len(todo)} korisnika obučeno" + (f", {failed} sa greškom" if failed else ""))
    return 1 if failed else 0


# ---------------------------------------------------------------- command line
_app = None


def _data_dir() -> Path:
    """Same folder as main.data_dir() (QStandardPaths of the application „Sinoptik”, organization „IOV”)."""
    global _app
    from PySide6.QtCore import QCoreApplication, QStandardPaths
    if QCoreApplication.instance() is None:
        _app = QCoreApplication([sys.argv[0] if sys.argv else "sinoptik"])
    QCoreApplication.setApplicationName("Sinoptik")
    QCoreApplication.setOrganizationName("IOV")
    return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))


def _resource_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def open_db(config: str | None = None):
    """Like main.scheduled_backup(): configuration → key → CaseDB. Returns (db, config)."""
    from .db import CaseDB
    from .engine import load_all
    d = _data_dir()
    cfg = storage.load_config(d, ["--config", config] if config else [])
    key = storage.read_key(storage.default_key_path(cfg)) if cfg.encrypted else None
    if cfg.encrypted and key is None:
        raise storage.StorageError(f"nema ključa baze na ovom računaru ({storage.default_key_path(cfg)})")
    return CaseDB(cfg.db_path, load_all(_resource_dir() / "protocols"), d, key=key), cfg


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="dictation_train", description="Obuka modela diktata po korisniku.")
    ap.add_argument("--ako-treba", action="store_true", help="samo ako je obuka na redu (interval ili zahtev)")
    ap.add_argument("--korisnik", help="samo ovaj korisnik")
    ap.add_argument("--uredjaj", choices=("auto", "cuda", "cpu"), default="auto")
    ap.add_argument("--osnova", help=f"osnovni model (HF format); podrazumevano modeli/_obuka/{BASE_NAME}")
    ap.add_argument("--suvo", action="store_true", help="samo pregled: sati po korisniku, bez obuke i brisanja")
    ap.add_argument("--config", help="sinoptik.ini sa [baza] (i [obuka])")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    a = parse_args(argv)
    try:
        db, cfg = open_db(a.config)
    except Exception as e:                                   # noqa: BLE001 (StorageError, sqlite errors)
        _log(f"GREŠKA: baza nije otvorena – {e}")
        return 2
    settings = load_settings(cfg.source)
    base = Path(a.osnova) if a.osnova else settings.base or default_base()

    def make_trainer(work: Path) -> Trainer:
        missing = missing_packages()
        if missing:
            raise MissingPackages(missing)
        check_base(base)
        return HFTrainer(settings, work)
    try:
        return run(db, make_trainer, base=base, user=a.korisnik, device=a.uredjaj, dry=a.suvo, if_due=a.ako_treba,
                   settings=settings)
    except Exception as e:                                   # noqa: BLE001
        _log(f"GREŠKA (obuka diktata): {e}")
        _log("  " + traceback.format_exc()[-3000:])
        return 1
    finally:
        try:
            db.conn.close()
        except Exception:                                    # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
