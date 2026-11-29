"""Build Serbian Sinoptik protocol JSONs from converted CAP protocols + translations.

Usage (from the repository root):
    python tools/capconv/convert.py <folder with CAP .docx> tools/capconv/en
    python tools/capconv/build.py protocols

convert.py parses the CAP Cancer Protocol Word files into English JSON (tools/capconv/en,
not committed); build.py applies prevod_sr.tsv and META below and writes protocols/cap_*.json.
"""
import glob, json, re, sys
from pathlib import Path

HERE = Path(__file__).parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else HERE.parent.parent / "protocols")

R, B, M = "Resekcija", "Biopsija", "Biomarkeri"
GI, GYN, ST, GU = "Gastrointestinalni trakt", "Ginekologija", "Kosti i meka tkiva", "Genitourinarni trakt"
TH, HN, SK, EN = "Grudni koš", "Glava i vrat", "Koža", "Endokrini sistem"
CNS, HEM, EYE, PED, GEN, BR = "Centralni nervni sistem", "Hematologija", "Oko", "Pedijatrija", "Opšti", "Dojka"
AUT = "Obdukcija"

META = {
    "adrenal": ("Nadbubrežna žlezda – karcinom", EN, R),
    "ampulla": ("Vaterova ampula – karcinom", GI, R),
    "anus": ("Anus – abdominoperinealna resekcija", GI, R),
    "anus_bx_tde": ("Anus – lokalna ekscizija", GI, B),
    "appendix": ("Apendiks – karcinom (resekcija)", GI, R),
    "appendix_net": ("Apendiks – neuroendokrini tumor", GI, R),
    "bileductde": ("Distalni ekstrahepatični žučni vodovi", GI, R),
    "bileductih": ("Intrahepatični žučni vodovi", GI, R),
    "bileductph": ("Perihilarni žučni vodovi", GI, R),
    "bladder": ("Mokraćna bešika – cistektomija", GU, R),
    "bladder_bx_turbt": ("Mokraćna bešika – biopsija i TURBT", GU, B),
    "bone": ("Kost – resekcija", ST, R),
    "bone_bx": ("Kost – biopsija", ST, B),
    "breast_bmk": ("Dojka – biomarkeri", BR, M),
    "breast_dcis": ("Dojka – DCIS (resekcija)", BR, R),
    "breast_dcis_bx": ("Dojka – DCIS (biopsija)", BR, B),
    "breast_invasive_bx": ("Dojka – invazivni karcinom (biopsija)", BR, B),
    "breast_phyllodes": ("Dojka – filodes tumor (resekcija)", BR, R),
    "centralnervoussystem_bx_res": ("Centralni nervni sistem – tumori", CNS, R),
    "cervix": ("Grlić materice – resekcija", GYN, R),
    "cervix_bx": ("Grlić materice – ekscizija", GYN, B),
    "colorectal_bmk": ("Kolon i rektum – biomarkeri", GI, M),
    "colorectal_bx": ("Kolon i rektum – polipektomija (ekscizijska biopsija)", GI, B),
    "colorectal_net": ("Kolon i rektum – neuroendokrini tumor", GI, R),
    "dna_mmr_bmk": ("DNK mismatch repair (MMR) – testiranje", GEN, M),
    "duodamp_net": ("Duodenum i ampula – neuroendokrini tumor", GI, R),
    "esophagus": ("Jednjak – karcinom", GI, R),
    "exgonad_gct": ("Ekstragonadni tumor germinativnih ćelija – resekcija", GU, R),
    "exgonad_gct_bx": ("Ekstragonadni tumor germinativnih ćelija – biopsija", GU, B),
    "gallbladder": ("Žučna kesa – karcinom", GI, R),
    "gist": ("GIST – resekcija", GI, R),
    "gist_bmk": ("GIST – biomarkeri", GI, M),
    "gist_bx": ("GIST – biopsija", GI, B),
    "gynecologic_bmk": ("Ginekološki tumori – biomarkeri", GYN, M),
    "heme_lymphoid_bx_res": ("Limfoidne neoplazme (prekursorske i zrele)", HEM, R),
    "heme_myeloid_mixed_amb_bx_res": ("Mijeloidne neoplazme i neoplazme mešovite / dvosmislene linije", HEM, R),
    "heme_plasmacell_immuno_bx_res": ("Neoplazme plazma ćelija i bolesti depozicije imunoglobulina", HEM, R),
    "hn_bmk": ("Glava i vrat – biomarkeri", HN, M),
    "hn_hpv_assoc_oropharynx_res": ("Orofarinks – karcinom povezan sa HPV", HN, R),
    "hn_hpv_ind_oropharynx_hypopharynx": ("Orofarinks (nezavisan od HPV) i hipofarinks", HN, R),
    "hn_larynx": ("Larinks (supraglotis, glotis, subglotis)", HN, R),
    "hn_mucosalmelanoma_res": ("Mukozni melanom glave i vrata", HN, R),
    "hn_nasal": ("Nosna duplja i paranazalni sinusi", HN, R),
    "hn_nasopharynx_res": ("Nazofarinks", HN, R),
    "hn_oral": ("Usna duplja", HN, R),
    "hn_salivary_res": ("Pljuvačne žlezde", HN, R),
    "hn_skin_cutaneous": ("Kožni karcinom glave i vrata", HN, R),
    "ihc_bmk": ("Kvantitativni IHH biomarkeri", GEN, M),
    "jejunum_ileum_net": ("Jejunum i ileum – neuroendokrini tumor", GI, R),
    "kidney": ("Bubreg – nefrektomija", GU, R),
    "kidney_bx": ("Bubreg – biopsija", GU, B),
    "kidney_wilms": ("Pedijatrijski tumori bubrega – resekcija", PED, R),
    "kidney_wilms_bx": ("Pedijatrijski tumori bubrega – biopsija", PED, B),
    "liver_hcc": ("Jetra – hepatocelularni karcinom", GI, R),
    "liver_hepatoblastoma": ("Hepatoblastom – resekcija", PED, R),
    "liver_hepatoblastoma_bx": ("Hepatoblastom – biopsija", PED, B),
    "lung": ("Pluća – karcinom (resekcija)", TH, R),
    "lung_bmk": ("Pluća – biomarkeri", TH, M),
    "neuroblastoma": ("Neuroblastom – resekcija", PED, R),
    "neuroblastoma_bx": ("Neuroblastom – biopsija", PED, B),
    "ovary_ft_perit": ("Jajnik, jajovod i primarni peritoneum", GYN, R),
    "panc_endo": ("Pankreas – neuroendokrini tumor", GI, R),
    "panc_exo": ("Pankreas – egzokrini karcinom", GI, R),
    "paragang_pheochrom": ("Paragangliom i feohromocitom", EN, R),
    "penis": ("Penis – karcinom", GU, R),
    "pituitary_net": ("Hipofiza – neuroendokrini tumor", EN, R),
    "pleurapericard": ("Difuzni pleuralni mezoteliom", TH, R),
    "pnet_ewing": ("Ewingov sarkom – resekcija", ST, R),
    "pnet_ewing_bx": ("Ewingov sarkom – biopsija", ST, B),
    "prostate": ("Prostata – radikalna prostatektomija", GU, R),
    "prostate_needle_case_bx": ("Prostata – iglena biopsija (nivo slučaja)", GU, B),
    "prostate_needle_specimen_bx": ("Prostata – iglena biopsija (nivo uzorka)", GU, B),
    "prostate_turp": ("Prostata – TURP / enukleacija", GU, R),
    "retinoblastoma": ("Retinoblastom", EYE, R),
    "rhabdomyosarcoma": ("Rabdomiosarkom i srodne neoplazme – resekcija", PED, R),
    "rhabdomyosarcoma_bx": ("Rabdomiosarkom i srodne neoplazme – biopsija", PED, B),
    "skin_inv_melanoma_bx": ("Invazivni melanom kože – biopsija", SK, B),
    "skin_inv_melanoma_res": ("Invazivni melanom kože – ekscizija / reekscizija", SK, R),
    "skin_merkel": ("Karcinom Merkelovih ćelija kože", SK, R),
    "small_int": ("Tanko crevo – karcinom", GI, R),
    "soft_tissue": ("Meka tkiva – resekcija", ST, R),
    "soft_tissue_bx": ("Meka tkiva – biopsija", ST, B),
    "stomach": ("Želudac – karcinom", GI, R),
    "stomach_net": ("Želudac – neuroendokrini tumor", GI, R),
    "testis": ("Testis – orhiektomija", GU, R),
    "testis_rpl": ("Testis – retroperitonealna limfadenektomija", GU, R),
    "thymus": ("Timus – timom i karcinom timusa", TH, R),
    "thyroid": ("Štitasta žlezda – karcinom", EN, R),
    "trophoblast": ("Gestacijske trofoblastne neoplazme", GYN, R),
    "tumor": ("Opšti šablon – resekcija tumora", GEN, R),
    "tumor_bx": ("Opšti šablon – biopsija tumora", GEN, B),
    "ureterrenalpelvis_bx": ("Ureter i pijelon – biopsija", GU, B),
    "ureterrenalpelvis_res": ("Ureter i pijelon – resekcija", GU, R),
    "urethra": ("Uretra – resekcija", GU, R),
    "urethra_bx": ("Uretra – biopsija", GU, B),
    "uterus": ("Endometrijum – karcinom", GYN, R),
    "uterus_sarc": ("Materica – sarkom", GYN, R),
    "uvea_mel": ("Melanom uvee", EYE, R),
    "vagina": ("Vagina – resekcija", GYN, R),
    "vulva": ("Vulva – karcinom", GYN, R),
    # older biomarker templates (2016–2019 layout)
    "cp_biomarker_thyroid_2016_v1001": ("Štitasta žlezda – biomarkeri", EN, M),
    "cp_gastric_her2biomarker17_1001": ("Želudac / EGJ – HER2 biomarker", GI, M),
    "cp_skin_melanoma_15biomarker_1002": ("Melanom – biomarkeri", SK, M),
    # autopsy (CAP Autopsy.Adult / Autopsy.Adult_CNS 1.0.0.0, December 2023)
    "autopsy_adult": ("Obdukcija – odrasli", AUT, AUT),
    "autopsy_adult_cns": ("Obdukcija – centralni nervni sistem (odrasli)", AUT, AUT),
}
LEGACY = {  # id -> (CAP name, version) for templates whose file name has no version field
    "cp_biomarker_thyroid_2016_v1001": ("Thyroid Biomarker", "1.0.0.1"),
    "cp_gastric_her2biomarker17_1001": ("Gastric HER2 Biomarker", "1.0.0.1"),
    "cp_skin_melanoma_15biomarker_1002": ("Melanoma Biomarker", "1.0.0.2"),
}
SKIP = {"breast_invasive_res", "colorectal"}   # hand-made versions are kept
KEEP_UPPER = {"AJCC", "UICC", "FIGO", "SZO", "WHO", "HPV", "IHH", "ISH", "MMR", "MSI", "HER2", "ER", "PR",
              "DNK", "DNA", "CNS", "GIST", "NET", "EBV", "TURP", "TURBT", "PET", "NOS", "TNM", "PD-L1",
              "ALK", "ROS1", "EGFR", "KRAS", "BRAF", "NTRK", "RET", "MET", "TMB", "IDH", "MGMT", "DCIS",
              "LCIS", "ENE", "LVI", "ITC", "SIOP", "COG", "INRG", "INPC", "MKI", "POLE", "P53", "II", "III", "IV"}


def load_tr():
    tr = {}
    for ln in open(HERE / "prevod_sr.tsv", encoding="utf-8"):
        ln = ln.rstrip("\n")
        if ln and not ln.startswith("#"):
            en, sr = ln.split("\t", 1)
            tr[en] = sr
    return tr


TR = load_tr()


def t(en):
    if en is None:
        return None
    return TR.get(en, en)


def t_opt(en):
    return " – ".join(t(p) for p in en.split(" – "))


def sentence(en, sr):
    """CAP section titles are ALL CAPS; render the Serbian text in sentence case."""
    letters = [c for c in en if c.isalpha()]
    if not letters or not all(c.isupper() for c in letters):
        return sr
    words = []
    en_words = set(re.findall(r"[\w\-]+", en))
    for w in sr.split(" "):
        core = re.sub(r"[^\wČĆŽŠĐčćžšđ\-]", "", w)
        if (core in en_words and core.upper() not in ("TUMOR", "TUMORI", "ZONE", "MISMATCH", "REPAIR")) or core.upper() in KEEP_UPPER or re.search(r"\d", core) or re.match(r"^p?[TNM]$|^pTNM|^pNM|^pT|^pN|^pM", core):
            words.append(w)
        else:
            words.append(w.lower())
    out = " ".join(words)
    return out if re.match(r"^p[A-Z]", out) else out[:1].upper() + out[1:]


_TNM_RE = re.compile(r"^(y?p[TNM](?:is|X|0|1mi|[1-4])[a-d]?\d?(?:\s?\((?:i\+|mol\+|sn|DCIS|Paget|LAMN)\))?)\s*:")


def tnm_code(label_en: str):
    """pT/pN/pM code from an option label such as 'pT1b: Tumor ...' (for items the converter missed)."""
    if re.match(r"^p([TNM]) not assigned", label_en):
        return "p" + label_en[1] + "X"
    m = _TNM_RE.match(label_en)
    return m.group(1).replace(" ", "") if m else None


def fix_autopsy(d):
    """Structure corrections for the autopsy templates (layout differs from the cancer protocols)."""
    for se in d["sections"]:
        items, out, last_pct = se["items"], [], None
        byid = {it["id"]: it for it in items}
        for it in items:
            if it["id"] in ("patient_name", "name_of_consenter"):   # no personal names (anonymous cases)
                continue
            it["label_en"] = it["label_en"].rstrip("# ").strip()
            if it["id"] == "unique_patient_identifiers_reviewed":     # no name / MRN, only hospital ID (v0.32)
                it["options"] = [o for o in it.get("options", []) if o["id"] not in ("patient_name", "medical_record_number")]
                it["options"].insert(1, {"id": "hospital_patient_id", "label": "Hospitalni ID pacijenta",
                                         "label_en": "Hospital patient ID"})
            # organ weights / contents / urine volume are nested under "Other" in the layout, but belong
            # to the organ itself (always shown)
            si = it.get("show_if")
            if si and all(x.startswith("other") for x in si.get("in", [])) \
                    and byid.get(si["item"], {}).get("type") == "multi":
                it.pop("show_if")
            # coronary arteries: pattern / plaque / lesion / thrombus follow "Percent Stenosis"
            if it["id"].startswith("percent_stenosis"):
                last_pct = it
                it["type"], it["unit"] = "number", "%"
            elif last_pct and re.match(r"(pattern_of_stenosis|acute_plaque_changes|lesion_type|thrombus)", it["id"]):
                it["show_if"] = dict(last_pct["show_if"])
            elif not re.match(r"(pattern_of|acute_plaque|lesion_type|thrombus)", it["id"]):
                last_pct = None
            # "Unique Patient Identifiers Reviewed" + "Select at least two identifiers" -> one multi-select
            if it["id"] == "select_at_least_two_identifiers" and out and out[-1]["type"] == "header":
                hdr = out.pop()
                it = {**it, "id": hdr["id"], "label_en": hdr["label_en"], "type": "multi",
                      "hint_en": "Select at least two identifiers"}
            if it["id"] in ("body_weight_in_kilograms", "body_mass_index"):
                it["type"] = "number"
                if it["id"] == "body_weight_in_kilograms":
                    it["unit"] = "kg"
                else:
                    it["suggest"] = "bmi"
            if it["id"] == "body_length_in_centimeters":
                it["unit"] = "cm"
            out.append(it)
        se["items"] = out
    return d


# Serbian labels that differ from the general translation table for one option (v0.27): group choices of
# "Histologic Type" that open a list of subtypes, so the report does not read "Histološki tip: Orofarinks".
OPTION_LABEL_SR = {
    ("hn_hpv_ind_oropharynx_hypopharynx", "histologic_type", "oropharynx"): "Orofarinks – skvamocelularni karcinom i podtipovi",
    ("hn_hpv_ind_oropharynx_hypopharynx", "histologic_type", "hypopharynx"): "Hipofarinks – skvamocelularni karcinom i podtipovi",
    ("hn_hpv_ind_oropharynx_hypopharynx", "histologic_type", "neuroendocrine"): "Neuroendokrine neoplazme",
}


def _apply_option_labels(out):
    for se in out["sections"]:
        for it in se["items"]:
            for o in it.get("options") or []:
                lab = OPTION_LABEL_SR.get((out["id"], it["id"], o["id"]))
                if lab:
                    o["label"] = lab
    return out


def build_one(d):
    pid = d["id"]
    if pid.startswith("autopsy"):
        d = fix_autopsy(d)
    title, cat, kind = META[pid]
    secs = []
    has_pt = False
    for se in d["sections"]:
        # a "pT Category" header followed by a note-like question holding the pT options -> one item
        merged = []
        for it in se["items"]:
            prev = merged[-1] if merged else None
            if (prev and prev["type"] == "header" and re.match(r"^p[TNM] Category", prev["label_en"])
                    and it.get("options") and any(tnm_code(o["label_en"]) for o in it["options"])):
                it = {**it, "label_en": prev["label_en"], "hint_en": it["label_en"]}
                merged[-1] = it
                continue
            merged.append(it)
        se = {**se, "items": merged}
        items = []
        cur = None
        for it in se["items"]:
            if it["type"] == "header" and re.match(r"^(pTNM|pT |pNM|TNM)", it["label_en"]) and "CLASSIF" in it["label_en"].upper():
                # promote the pTNM header to its own section (as in the hand-made protocols)
                if items or cur is None:
                    secs.append(cur or {"id": se["id"], "title": sentence(se["title_en"], t(se["title_en"])), "items": items,
                                        **({"note": se["note"]} if se.get("note") else {})})
                sid = "ptnm" if not any(x["id"] == "ptnm" for x in secs) else f"ptnm_{len(secs)}"
                cur = {"id": sid, "title": sentence(it["label_en"].upper(), t(it["label_en"])), "items": []}
                items = cur["items"]
                continue
            label = t(it["label_en"]) or ((items[-1]["label"] + " (nastavak)") if items else "Napomena")
            ni = {"id": it["id"], "label": label, "label_en": it["label_en"], "type": it["type"],
                  "required": it.get("required", False)}
            for k in ("show_if", "unit", "note", "suggest"):
                if it.get(k):
                    ni[k] = it[k]
            if it.get("hint_en"):
                ni["hint"] = t(it["hint_en"])
            if it.get("options"):
                opts = []
                for o in it["options"]:
                    no = {"id": o["id"], "label": t_opt(o["label_en"]), "label_en": o["label_en"]}
                    for k in ("input", "unit", "render", "code"):
                        if o.get(k):
                            no[k] = o[k]
                    if o.get("define_en"):
                        no["define"] = t(o["define_en"])
                        no["define_en"] = o["define_en"]
                    if "code" not in no:
                        c = tnm_code(o["label_en"])
                        if c:
                            no["code"] = c
                    opts.append(no)
                ni["options"] = opts
                if any((o.get("code") or "").startswith("pM") for o in opts):
                    ni["suggest"] = "generic_pm"
                if any((o.get("code") or "").startswith("pT") for o in opts):
                    has_pt = True
            items.append(ni)
        if cur is not None:
            secs.append(cur)
            continue
        ns = {"id": se["id"], "title": sentence(se["title_en"], t(se["title_en"])), "items": items}
        if se.get("note"):
            ns["note"] = se["note"]
        secs.append(ns)
    ver = d.get("version_cap") or ""
    if pid in LEGACY:
        d = {**d, "cap_name": LEGACY[pid][0]}
        ver = LEGACY[pid][1]
    return _apply_option_labels({
        "id": pid,
        "title": title,
        "report_title": ("Obdukcioni nalaz" + title[len("Obdukcija"):]) if pid.startswith("autopsy") else
                        "Sinoptički izveštaj: " + title[0].lower() + title[1:] if not title[:2].isupper() else "Sinoptički izveštaj: " + title,
        "source": f"CAP {d['cap_name']} {ver}".strip(),
        "version": f"{ver}-sr1-auto",
        "staging": d.get("staging") or "",
        "summary": "tnm" if has_pt else None,
        "category": cat,
        "kind": kind,
        "cap_file": d["file"],
        "auto_converted": True,
        "notes": {},
        "sections": secs,
    })


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from cm_to_mm import convert_protocol
    OUT.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in sorted(glob.glob(str(HERE / "en" / "*.json"))):
        d = json.load(open(f))
        if d["id"] in SKIP:
            continue
        p = build_one(d)
        p, _ = convert_protocol(p)          # v0.57: lengths in mm (tools/cm_to_mm.py); the manifest is kept by it
        (OUT / f"cap_{d['id'].replace('cp_', '', 1) if d['id'] in LEGACY else d['id']}.json").write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
        n += 1
    print("built", n)


if __name__ == "__main__":
    main()
