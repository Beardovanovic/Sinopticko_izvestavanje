"""Differences between the value definitions in a protocol and the newest edition of the
WHO Classification of Tumours (Blue Books Online, tumourclassification.iarc.who.int).

Shown in blue under the answer options of the matching item. Keys: protocol id ->
{item id -> text}. Texts are our own Serbian summaries of the WHO text; the WHO book and
edition are named in each note. Only the newest edition of each book is used
(6th edition: Digestive, Breast, Female Genital, Soft Tissue and Bone; 5th edition: the rest).
"""

_UC = 'SZO Urinary and Male Genital 5. izd.: invazivni urotelni karcinom ima citološke osobine visokog gradusa i gradira se kao visok gradus; retki invazivni karcinomi niskog gradusa su opisani, ali ne postoje standardizovani kriterijumi za njih.'

WHO_NOTES: dict[str, dict[str, str]] = {
    # ---- Digestive System Tumours, 6th edition
    "colorectal_res": {"grade": 'SZO Digestive 6. izd.: dvostepeni gradus – nizak (ranije dobro / umereno diferentovan, G1–G2) i visok (ranije slabo diferentovan, G3); gradira se prema najmanje diferentovanoj komponenti – visok ako postoji bar jedno žarište bez formiranja žlezda ≥ 0,196 mm² (polje objektiva 40×); invazivni front i pupljenje se ne gradiraju, kribriformni obrazac nije visok gradus. Prstenaste ćelije, mikropapilarni i adenoskvamozni = visok; adenomu sličan i niskogradusni tubuloglandularni = nizak; medularni i tumori posle neoadjuvantne terapije = nije primenljivo.'},
    "colorectal_bx": {"histologic_grade": 'SZO Digestive 6. izd.: dvostepeni gradus – nizak (ranije dobro / umereno diferentovan, G1–G2) i visok (ranije slabo diferentovan, G3); gradira se prema najmanje diferentovanoj komponenti – visok ako postoji bar jedno žarište bez formiranja žlezda ≥ 0,196 mm² (polje objektiva 40×); invazivni front i pupljenje se ne gradiraju, kribriformni obrazac nije visok gradus. Prstenaste ćelije, mikropapilarni i adenoskvamozni = visok; adenomu sličan i niskogradusni tubuloglandularni = nizak; medularni i tumori posle neoadjuvantne terapije = nije primenljivo.'},
    "small_int": {"histologic_grade": ("SZO Digestive 6. izd.: adenokarcinom jejunuma i ileuma se gradira dvostepeno kao "
                                       "kolorektalni – nizak (ranije G1–G2) i visok (ranije G3), prema najmanje diferentovanoj "
                                       "komponenti.")},
    "appendix": {"histologic_grade": ("SZO Digestive 6. izd.: mucinozni adenokarcinom = gradus 2; mucinozni sa ≥ 10 % "
                                      "prstenastih ćelija = gradus 3; nemucinozni adenokarcinom se gradira dvostepeno kao "
                                      "kolorektalni (nizak / visok). Adenokarcinom peharastih ćelija ima posebno trostepeno "
                                      "gradiranje prema udelu niskogradusne i visokogradusne komponente.")},
    "esophagus": {"histologic_grade": ('SZO Digestive 6. izd.: gradiraju se samo tubularni i papilarni adenokarcinomi, poželjno dvostepeno – nizak (ranije G1–G2, ≥ 50 % žlezdane diferencijacije) i visok (ranije G3, < 50 %); ostali podtipovi se ne gradiraju.' + " Skvamocelularni karcinom jednjaka se i dalje gradira trostepeno "
                                       "(G1–G3) prema atipiji, mitozama i keratinizaciji.")},
    "stomach": {"histologic_grade": 'SZO Digestive 6. izd.: gradiraju se samo tubularni i papilarni adenokarcinomi, poželjno dvostepeno – nizak (ranije G1–G2, ≥ 50 % žlezdane diferencijacije) i visok (ranije G3, < 50 %); ostali podtipovi se ne gradiraju.'},
    "anus": {"histologic_grade": ("SZO Digestive 6. izd.: nema uverljivih dokaza o prognostičkom ili prediktivnom značaju "
                                  "gradusa skvamocelularnog karcinoma anusa.")},
    "anus_bx_tde": {"histologic_grade": ("SZO Digestive 6. izd.: nema uverljivih dokaza o prognostičkom ili prediktivnom "
                                         "značaju gradusa skvamocelularnog karcinoma anusa.")},
    # ---- Female Genital Tumours, 6th edition
    "uterus": {"histologic_grade": ("SZO Female Genital 6. izd.: FIGO kriterijumi (≤ 5 %, 6–50 %, > 50 % solidnog "
                                    "neglandularnog, neskvamoznog rasta; teška atipija u > 50 % ćelija podiže gradus za jedan), "
                                    "ali se preporučuje binarni gradus: FIGO 1–2 = nizak, FIGO 3 = visok. Prognostički značaj "
                                    "gradusa je uglavnom ograničen na NSMP endometrioidne karcinome.")},
    "cervix": {"histologic_grade": ("SZO Female Genital 6. izd.: skvamocelularni karcinom se ne gradira (ne korelira sa "
                                    "ponašanjem; preporuka ICCR). HPV-asocirani adenokarcinom: modifikovani FIGO – ≤ 10 % "
                                    "solidnog rasta = gradus 1, 11–50 % = gradus 2, > 50 % = gradus 3 (za razliku od "
                                    "endometrijuma, gde je granica 5 %).")},
    "cervix_bx": {"histologic_grade": ("SZO Female Genital 6. izd.: skvamocelularni karcinom se ne gradira (preporuka ICCR). "
                                       "HPV-asocirani adenokarcinom: modifikovani FIGO – ≤ 10 % solidnog rasta = gradus 1, "
                                       "11–50 % = gradus 2, > 50 % = gradus 3.")},
    "vulva": {"histologic_grade": ("SZO Female Genital 6. izd.: skvamocelularni karcinom vulve (HPV-asociran i HPV-nezavisan) "
                                   "se ne gradira – sistemi gradiranja ne koreliraju sa ponašanjem (preporuka ICCR).")},
    "vagina": {"histologic_grade": ("SZO Female Genital 6. izd.: skvamocelularni karcinom se ne gradira – sistemi gradiranja "
                                    "ne koreliraju sa ponašanjem (preporuka ICCR).")},
    "ovary_ft_perit": {
        "who_grading_system": ("SZO Female Genital 6. izd.: mucinozni karcinom jajnika se gradira prema obrascu rasta – "
                               "infiltrativna / destruktivna komponenta ≥ 10 % karcinomskih područja = visok gradus, "
                               "< 10 % = nizak (bolja prognostička korelacija od Silverberg i FIGO). Endometrioidni karcinom "
                               "se gradira po FIGO (alternativa Silverberg); gradus 3 je dijagnoza isključenja HGSC."),
        "silverberg_grading_system": ("SZO Female Genital 6. izd.: za mucinozni karcinom se preporučuje gradiranje prema "
                                      "obrascu rasta (granica 10 % infiltrativne komponente), ne Silverberg."),
    },
    # ---- Soft Tissue and Bone Tumours, 6th edition
    "soft_tissue": {"histologic_grade": 'SZO Soft Tissue and Bone 6. izd.: FNCLCC ostaje preporučeni sistem (diferencijacija + mitoze + nekroza). Gradus je manje informativan kod miksoidnog liposarkoma, rabdomiosarkoma, Ewingovog sarkoma, ASPS, epiteloidnog sarkoma, ekstraskeletnog miksoidnog hondrosarkoma i sarkoma svetlih ćelija, a ne primenjuje se na tumore koji retko metastaziraju.', "mitotic_rate": 'SZO Soft Tissue and Bone 6. izd.: mitotsku aktivnost prijavljivati na mm² (ne na 10 HPF), jer veličina vidnog polja zavisi od mikroskopa.'},
    "soft_tissue_bx": {"histologic_grade": ('SZO Soft Tissue and Bone 6. izd.: FNCLCC ostaje preporučeni sistem (diferencijacija + mitoze + nekroza). Gradus je manje informativan kod miksoidnog liposarkoma, rabdomiosarkoma, Ewingovog sarkoma, ASPS, epiteloidnog sarkoma, ekstraskeletnog miksoidnog hondrosarkoma i sarkoma svetlih ćelija, a ne primenjuje se na tumore koji retko metastaziraju.' + " U biopsiji je konačan samo visok gradus; nizak i "
                                            "intermedijarni gradus su privremeni (greška uzorkovanja do 40 %)."),
                       "mitotic_rate": 'SZO Soft Tissue and Bone 6. izd.: mitotsku aktivnost prijavljivati na mm² (ne na 10 HPF), jer veličina vidnog polja zavisi od mikroskopa.'},
    "bone": {"histologic_grade": 'SZO Soft Tissue and Bone 6. izd.: ne postoji opšteprihvaćen sistem gradiranja sarkoma kostiju, a FNCLCC nije validiran za kost; gradus uglavnom određuje histološki tip (Ewingov sarkom, mezenhimni i dediferentovani hondrosarkom su uvek visokog gradusa, parostealni osteosarkom niskog). Izuzeci su konvencionalni hondrosarkom (Evans, nepouzdan u falangama i larinksu) i leiomiosarkom kosti.', "mitotic_rate": 'SZO Soft Tissue and Bone 6. izd.: mitotsku aktivnost prijavljivati na mm² (ne na 10 HPF), jer veličina vidnog polja zavisi od mikroskopa.'},
    "bone_bx": {"histologic_grade": 'SZO Soft Tissue and Bone 6. izd.: ne postoji opšteprihvaćen sistem gradiranja sarkoma kostiju, a FNCLCC nije validiran za kost; gradus uglavnom određuje histološki tip (Ewingov sarkom, mezenhimni i dediferentovani hondrosarkom su uvek visokog gradusa, parostealni osteosarkom niskog). Izuzeci su konvencionalni hondrosarkom (Evans, nepouzdan u falangama i larinksu) i leiomiosarkom kosti.', "mitotic_rate": 'SZO Soft Tissue and Bone 6. izd.: mitotsku aktivnost prijavljivati na mm² (ne na 10 HPF), jer veličina vidnog polja zavisi od mikroskopa.'},
    # ---- Thoracic Tumours, 5th edition
    "lung": {"histologic_grade": ("SZO Thoracic 5. izd.: IASLC gradus važi samo za invazivni nemucinozni adenokarcinom "
                                  "(predominantni obrazac + ≥ 20 % solidnog, mikropapilarnog, kribriformnog ili složenog "
                                  "žlezdanog obrasca = gradus 3). Za skvamocelularni karcinom pluća ne postoji ustanovljen "
                                  "sistem gradiranja.")},
    # ---- Head and Neck Tumours, 5th edition
    "hn_oral": {"histologic_grade": ("SZO Head and Neck 5. izd.: konvencionalni gradus oralnog skvamocelularnog karcinoma "
                                     "slabo korelira sa ishodom; prognostički su značajniji nekohezivni obrazac invazije "
                                     "(worst pattern of invasion), pupljenje tumora, perineuralna i limfovaskularna invazija, "
                                     "invazija kosti i dubina invazije.")},
    # ---- Urinary and Male Genital Tumours, 5th edition
    "bladder": {"for_urothelial_carcinoma_other_variants": _UC},
    "bladder_bx_turbt": {"for_urothelial_carcinoma_other_subtypes": _UC},
    "ureterrenalpelvis_res": {"for_urothelial_carcinoma_other_subtypes": _UC},
    "ureterrenalpelvis_bx": {"for_urothelial_carcinoma_other_variants": _UC},
    "urethra": {"for_urothelial_carcinoma_other_subtypes": _UC},
    "urethra_bx": {"for_urothelial_carcinoma_other_subtypes": _UC},
    # ---- Skin Tumours, 5th edition
    "hn_skin_cutaneous": {"histologic_grade": ("SZO Skin 5. izd.: invazivni skvamocelularni karcinom kože se opisuje kao dobro, "
                                               "umereno ili slabo diferentovan (većina dobro do umereno); kategorija "
                                               "„nediferentovan” (G4) se ne navodi. Keratoakantom je zaseban tip epidermalne "
                                               "neoplazme.")},
    # ---- Eye and Orbit Tumours, 5th edition
    "retinoblastoma": {"grade_based_on_the_highest_level_of_anap": (
        "SZO Eye and Orbit 5. izd.: anaplazija je dodatni faktor rizika za metastaze i smrt i kada drugih visokorizičnih "
        "osobina nema (velika, izrazito pleomorfna, hiperhromna, uglasta / romboidna / vretenasta jedra, „cell wrapping”, "
        "brojne mitoze). SZO ne koristi diferencijacijski gradus G1–G4.")},
    # ---- Haematolymphoid Tumours, 5th edition
    "heme_lymphoid_bx_res": {"follicular_neoplasms": (
        "SZO Haematolymphoid 5. izd.: gradiranje folikularnog limfoma (FL1, FL2, FL3A) više nije obavezno – nema dokaza o "
        "razlici u ishodu, a brojanje centroblasta je slabo ponovljivo; FL1–2 i FL3A čine klasični FL, a raniji FL3B je "
        "folikularni krupnoćelijski B-limfom.")},
    # ---- Endocrine and Neuroendocrine Tumours, 5th edition
    "thyroid": {"histologic_tumor_types_and_subtypes": (
        "SZO Endocrine 5. izd.: medularni karcinom štitaste žlezde se gradira dvostepeno – visok gradus ako postoji bar "
        "jedno: ≥ 5 mitoza / 2 mm², Ki-67 ≥ 5 % ili nekroza tumora; inače nizak. Protokol nema posebno pitanje za gradus "
        "MTC – navesti u komentaru.")},
    "paragang_pheochrom": {"histologic_type": (
        "SZO Endocrine 5. izd.: nijedan pojedinačni nalaz ne predviđa metastaze pouzdano; sistemi PASS, GAPP, modifikovani "
        "GAPP i COPPS imaju određenu prediktivnu vrednost, pre svega za isključivanje rizika. Nepovoljni nalazi: visok "
        "proliferativni indeks, komedonekroza, difuzan rast, visoka celularnost.")},
}


def who_note_for(protocol_id: str, item_id: str) -> str | None:
    notes = WHO_NOTES.get(protocol_id)
    if not notes:
        return None
    if item_id in notes:
        return notes[item_id]
    for key, val in notes.items():
        if key.endswith("*") and item_id.startswith(key[:-1]):
            return val
    return None
