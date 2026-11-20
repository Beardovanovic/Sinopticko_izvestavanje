# Promene (patch notes)

Sve verzije se objavljuju na grani `main`. Veće (major) verzije dobijaju i sopstvenu granu
`release/vX.Y` (npr. `release/v0.5`) koja pokazuje tačno na tu verziju. Novu granu od određene verzije:

```
git fetch origin
git switch -c moja-grana origin/release/v0.5
```

## v0.7 — 2026-11-20
**pTNM zapis, pM predlog, AJCC/UICC napomene, prošireni TNM**
- pTNM red u kompaktnom zapisu: `ypT1c(m)N1a(sn)M1` (umesto `ypT1c ypN1a(sn)`).
- Predlog pM kategorije iz odgovora „Zahvaćena udaljena mesta”: dojka (pM1), kolorektum
  (pM1a/b/c; dodata opcija „Peritoneum”), svi konvertovani protokoli sa samo pM1, NET GI trakta
  (jetra / ekstrahepatično / oboje), prostata i melanom kože (po mestu metastaze).
- Zelene napomene ispod pT/pN/pM gde se izdanje TNM u CAP protokolu razlikuje od najnovijeg AJCC
  ili UICC TNM 9 (važi od 1.1.2026): kolorektum (TD, pM1c1/pM1c2), dojka i DCIS (LCIS),
  anus (Tis), testis (pT1a/b, semeni konopac), mokraćna bešika (pravilo TURBT), meka tkiva
  (stadijum N1), endometrijum (FIGO 2023), usna duplja i koža glave i vrata (vermilion),
  larinks / hipofarinks / nosna duplja (iENE), paragangliom. Tabela: `sinoptik/staging_notes.py`.
- **Prošireni TNM** (opciono, meni *Prikaz u izveštaju ▾ → Prošireni TNM*): drugi red sa UICC
  deskriptorima L, V, Pn, G, R i faktorima specifičnim za organ – kolorektum: tumorsko pupljenje
  (Bd1–3, ITBCC), broj tumorskih depozita (TD), pMMR/dMMR; dojka: ER, PR, HER2, Ki-67.
  Dva zapisa: UICC (`pT4bN2aM1c L1 V1 Pn1 G3 R0 | Bd3 pMMR`) i kompaktni
  (`pT4bN2aM1cL1V1Pn1G3R0Bd3pMMR`). Izbor se čuva uz slučaj i pamti za nove slučajeve.
- Ispravka konvertera: opcije tipa „___ Prisutno” više se ne spajaju sa prethodnom opcijom
  (vraćeno ~1.200 opcija u konvertovanim protokolima), a uvučeni naslovi markera (npr. KIT, DOG1)
  više se ne tumače kao nove sekcije. Dodat prevod za ~420 novih izraza.

## v0.6 — 2026-11-20
**Svi CAP protokoli**
- Dodato 100 protokola iz CAP kataloga (ukupno 102): GI trakt, ginekologija, kosti i meka tkiva,
  genitourinarni trakt, pluća i grudni koš, glava i vrat, koža, endokrini sistem, CNS, hematologija,
  oko, pedijatrijski tumori, opšti šabloni i biomarker šabloni.
- Ista pravila kao za dojku i kolorektum: uslovna pitanja, obavezni (core) elementi, polje „u izveštaju”,
  dugmad „ⓘ Napomena X”, pTNM zbirni red (sa y/r prefiksom).
- **Važno:** novi protokoli su automatski raščlanjeni iz CAP Word šablona i mašinski prevedeni na srpski –
  u aplikaciji su označeni narandžastom trakom i **zahtevaju stručnu proveru** pre kliničke upotrebe
  (posebno biomarker i hematološki šabloni).
- Objašnjenja za nove protokole prikazuju se u originalu iz vaših CAP .docx datoteka:
  *Podešavanja ▾ → Folder sa CAP protokolima (.docx)…* (tekst napomena nije ugrađen u aplikaciju).
- Izbor protokola: grupisanje po organskim sistemima i polje za pretragu.
- Alat `tools/capconv/` (konverzija .docx → JSON) i datoteka prevoda `prevod_sr.tsv` – ispravka jednog izraza
  važi u svim protokolima.
- Kalkulatori predloga (gradus, pT, pN) za sada samo za dojku i kolorektum.

## v0.5 — 2026-11-20
**Allred skor za ER i PR**
- Novo polje „Allred skor” za ER i PR, predlog iz procenta pozitivnih ćelija (PS 0–5) i intenziteta (IS 0–3).
- Format u izveštaju: `Allred skor 8 (5+3) - izrazito pozitivan`
  (0–2 negativan, 3–4 slabo, 5–6 umereno, 7–8 izrazito pozitivan); uključen podrazumevano, može se isključiti.
- Intenzitet bojenja dobio opciju „Bez bojenja” i prikazuje se čim je receptor označen kao urađen.
- Status ER/PR ostaje prema ASCO/CAP (procenat ćelija); kada se Allred i ASCO/CAP razlikuju,
  obrazac prikazuje ⚠, a izveštaj dodaje napomenu.
- Tehnički: polja protokola `check` (provere doslednosti) i `report_sep` (oblik reda u izveštaju).

## v0.4 — 2026-11-20
**Izbor parametara za izveštaj**
- Polje „u izveštaju” uz svaki parametar; isključeni parametri se ne pojavljuju u izveštaju,
  clipboard-u, HL7 i pTNM redu, ali se podaci čuvaju (baza, JSON izvoz sa `in_report: false`).
- Meni „Prikaz u izveštaju ▾”: uključi sve / sačuvaj izbor kao podrazumevani za protokol / vrati podrazumevano.
- Upozorenje pri finalizaciji ako je isključen obavezni (CAP core) element.

## v0.3 — 2026-11-20
**Objašnjenja (CAP explanatory notes)**
- Dugme „ⓘ Napomena X” uz parametre; panel sa objašnjenjem u donjoj polovini obrasca.
- Sažeci napomena na srpskom: dojka A–O, kolorektum A–M (parafraza, ne doslovni prevod).

## v0.2 — 2026-11-20
**Predlozi izvedenih vrednosti**
- Skor mitoza iz broja mitoza i prečnika vidnog polja (CAP tabela 1), ER/PR status iz procenta,
  RCB klasa, skor tumorskog pupljenja.
- „Primeni sve predloge” (lančano, ne menja već unete odgovore); upozorenje ⚠ kada se unos razlikuje od izračunatog.

## v0.1 — 2026-11-20
**Prva verzija**
- Desktop aplikacija (Python/PySide6) na srpskom; protokoli CAP Breast Invasive Resection 4.11.0.0 i ColoRectal 4.4.0.1.
- Dinamički obrazac sa uslovnim pitanjima, obavezni elementi, pregled izveštaja uživo.
- Predlozi: Nottingham gradus, pT/pN dojke i kolorektuma, interpretacija MMR; zbirni pTNM red.
- SQLite baza slučajeva (nacrt/finalizovan, evidencija izmena), kopiranje u clipboard, izvoz JSON i HL7.
