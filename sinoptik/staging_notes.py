"""Differences between the TNM edition used by the CAP protocol and the latest
AJCC (8th edition / Version 9) and UICC TNM (9th edition, valid from 1 January 2026).

Shown in green under the answer options of the matching item. Keys:
protocol id -> {item key -> text}; item key "pt" / "pn" / "pm" matches the hand-made
ids pt / pn / pm and the CAP-converted ids pt_category[_N], pn_category, pm_category;
any other key is an exact item id. Texts are our own Serbian summaries.

Sources (checked 2026-11-20):
- AJCC Current Staging System 2026 (which sites are on Version 9)
- Brierley et al., The 9th Edition of the UICC TNM Classification: Updates and
  Rationale for Change, Int J Cancer 2026
- UICC TNM 9th Edition Updates: Cancers of the Colon and Rectum, Int J Cancer 2026
- NHS England NDRS TNM 9 staging sheets (notes on AJCC differences)
- RCPath datasets (UICC TNM 9 appendices; bladder pT rule)
Sites where CAP already uses AJCC Version 9 and UICC TNM 9 is congruent (lung, thymus,
pleural mesothelioma, nasopharynx, HPV-associated oropharynx, salivary glands,
appendix, GI NETs, cervix, vulva) have no notes.
"""

_LCIS = ("UICC TNM 9 zadržava kategoriju pTis (LCIS); AJCC 8 (CAP) je isključuje – "
         "LCIS se po AJCC ne stadijumira kao pTis.")

_HN_N = ("UICC TNM 9: neosporno radiološko ekstranodalno širenje (iENE) je novi kriterijum za "
         "cN3 (klinička klasifikacija); definicije pN i pENE su precizirane, kategorije pN "
         "ostaju iste kao u AJCC 8.")

STAGING_NOTES: dict[str, dict[str, str]] = {
    "colorectal_res": {
        "pn": ("UICC TNM 9 (od 1.1.2026): tumorski depoziti (TD) su diskretni čvorići u "
               "perikoličnom / perirektalnom masnom tkivu, odvojeni od limfnih čvorova, EMVI i PNI, "
               "i beleže se kao deskriptor stadijuma; opturatorni čvorovi su regionalni za karcinom "
               "rektuma, a kod nisko položenog karcinoma rektuma i površinski ingvinalni. "
               "AJCC 8 (CAP) ovo ne navodi; AJCC verzija 9 za kolon i rektum je u pripremi."),
        "pm": ("UICC TNM 9 deli pM1c na pM1c1 (samo peritonealne metastaze) i pM1c2 "
               "(peritonealne uz metastaze na drugim mestima); AJCC 8 (CAP) ima samo pM1c."),
    },
    "breast_invasive_res": {"pt": _LCIS},
    "breast_dcis": {"pt": _LCIS},
    "anus": {"pt": ("UICC TNM 9 ima kategoriju Tis; AJCC verzija 9 (CAP) je nema. Direktna "
                    "invazija zida rektuma, perianalne kože, potkožnog tkiva ili sfinktera sama "
                    "po sebi nije T4 (isto u oba sistema).")},
    "testis": {
        "pt": ("AJCC 8 (CAP) deli pT1 seminoma na pT1a (manji od 30 mm) i pT1b (30 mm ili veći); "
               "UICC TNM 9 nema ovu podelu – po UICC se navodi pT1."),
        "pm": ("AJCC 8: diskontinuirano zahvatanje semenog konopca smatra se pM1; "
               "UICC TNM 9 ovo pravilo ne navodi."),
    },
    "bladder": {"pt": ("Pravilo se razlikuje: AJCC – pT cistektomije se određuje nezavisno od "
                       "prethodne biopsije / TURBT (bez rezidualnog tumora = pT0); UICC – pT "
                       "cistektomije uključuje nalaz TURBT (npr. pT2 ako je TURBT pokazao invaziju "
                       "mišića).")},
    "soft_tissue": {"pn": ("pN kategorija je ista; razlikuje se stadijum: AJCC 8 svrstava N1 kod "
                           "sarkoma ekstremiteta i površinskog trupa u stadijum IV, UICC TNM 9 ne.")},
    "uterus": {"pt": ("pT kategorije (AJCC 8 i UICC TNM 9) zasnivaju se na FIGO 2009. FIGO 2023 "
                      "(histološki tip, LVSI, molekularna klasifikacija) nije preveden u TNM – "
                      "pT ne izvoditi iz FIGO 2023 stadijuma.")},
    "hn_oral": {
        "pt": ("UICC TNM 9: crveni rub usne (vermilion) i komisura premešteni su u klasifikaciju "
               "karcinoma kože glave i vrata; površinska invazija kože od sluznice usne nije pT4a. "
               "CAP (AJCC 8) ovo ne razdvaja."),
        "pn": _HN_N,
    },
    "hn_skin_cutaneous": {"pt": ("UICC TNM 9: ovde spadaju i crveni rub usne i komisura; "
                                 "precizirane su definicije duboke invazije i perineuralne "
                                 "invazije (faktori za pT3).")},
    "hn_larynx": {"pn": _HN_N},
    "hn_hpv_ind_oropharynx_hypopharynx": {"pn": _HN_N},
    "hn_nasal": {"pn": _HN_N},
    "paragang_pheochrom": {"pt": ("UICC TNM 9 je prvi put uvela klasifikaciju tumora srži "
                                  "nadbubrega i ekstraadrenalnih paraganglija; CAP koristi AJCC 8 – "
                                  "pre upotrebe UICC kategorija proveriti njihove definicije.")},
}


def note_for(protocol_id: str, item_id: str) -> str | None:
    notes = STAGING_NOTES.get(protocol_id)
    if not notes:
        return None
    if item_id in notes:
        return notes[item_id]
    for key, conv in (("pt", "pt_category"), ("pn", "pn_category"), ("pm", "pm_category")):
        if key in notes and (item_id == conv or item_id.startswith(conv + "_")):
            return notes[key]
    return None
