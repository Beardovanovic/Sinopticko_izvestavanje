# Sinoptik

Desktop aplikacija za sinoptičko izveštavanje u patologiji tumora, zasnovana na
protokolima College of American Pathologists (CAP). Interfejs i izveštaji su na
srpskom jeziku (latinica).

**Verzija 0.5** — pregled promena po verzijama: [CHANGELOG.md](CHANGELOG.md). Protokoli:

| Protokol | Izvor | Staging |
|---|---|---|
| Dojka – invazivni karcinom (resekcija) | CAP Breast.Invasive.Res 4.11.0.0 (jun 2026) | AJCC 8 |
| Kolon i rektum – karcinom (resekcija) | CAP ColoRectal 4.4.0.1 (septembar 2025) | AJCC 8 |

## Pokretanje (Windows)

1. Instalirati Python 3.11 ili noviji sa python.org (označiti „Add Python to PATH”).
2. `run.bat` – pokreće aplikaciju iz izvornog koda.
3. `build_windows.bat` – pravi samostalnu aplikaciju `dist\Sinoptik\Sinoptik.exe`
   (folder `dist\Sinoptik` može se kopirati na druge računare; Python tamo nije potreban).

Podaci se čuvaju lokalno u `%APPDATA%\IOV\Sinoptik\sinoptik.db` (SQLite).

## Funkcije

- Dinamički obrazac sa uslovnim pitanjima (npr. pitanja o DCIS se pojavljuju samo ako je DCIS prisutan;
  mezorektum i radijalna margina samo za tumore rektuma).
- Obavezni (CAP „core”) elementi označeni zvezdicom; nepopunjeni su istaknuti i navedeni u kartici „Nedostaje”.
- Automatski **predlozi** za sve vrednosti koje se izvode iz drugih parametara (nikad se ne primenjuju bez potvrde patologa):
  - dojka: skor mitoza iz broja mitoza na 10 HPF i prečnika vidnog polja (CAP tabela 1); Nottingham gradus iz
    tri skora; ER i PR status iz procenta pozitivnih ćelija; RCB klasa iz RCB skora; pT iz veličine i T4 kriterijuma;
    pN iz broja makro/mikrometastaza (pretpostavka: aksilarni čvorovi);
    **Allred skor** za ER i PR iz procenta i intenziteta (format u izveštaju: `Allred skor 8 (5+3) - izrazito pozitivan`;
    0–2 negativan, 3–4 slabo, 5–6 umereno, 7–8 izrazito pozitivan). Status ER/PR i dalje se određuje prema ASCO/CAP
    (procenat ćelija); ako se Allred i ASCO/CAP razlikuju, prikazuje se upozorenje, a u izveštaj se dodaje napomena;
  - kolorektum: skor tumorskog pupljenja iz broja pupoljaka; pT iz dubine invazije; pN iz broja pozitivnih
    čvorova i tumorskih depozita (pN1c); interpretacija MMR.
  - **Primeni sve predloge** (Ctrl+Shift+P) popunjava sva prazna izvedena polja, uključujući lančane
    (mitoze → skor → gradus); već uneti odgovori se ne menjaju.
  - Ako se uneti odgovor razlikuje od izračunatog, ispod polja se prikazuje upozorenje ⚠.
- **Objašnjenja (CAP explanatory notes)**: uz parametre koji imaju napomenu stoji dugme „ⓘ Napomena X”;
  klik otvara panel u donjoj polovini obrasca sa sažetkom napomene na srpskom (izbor svih napomena u padajućem meniju).
  Tekst napomena je parafraza, ne doslovni prevod – nalazi se u ključu `"notes"` u JSON protokolu i može se dopuniti
  sopstvenim prevodom (Markdown); parametar se vezuje ključem `"note": "E"`.
- **Izbor parametara za izveštaj**: uz svaki parametar je polje „u izveštaju”. Isključeni parametar se precrta i
  ne pojavljuje se u tekstu izveštaja, clipboard-u ni HL7 poruci, ali se **podaci čuvaju** u bazi i u JSON izvozu
  (oznaka `"in_report": false`). Meni **Prikaz u izveštaju ▾**: uključi sve; sačuvaj trenutni izbor kao
  podrazumevani za protokol (važi za nove slučajeve); vrati podrazumevano. Pri finalizaciji aplikacija upozorava
  ako je isključen obavezni (CAP core) element.
- Zbirni red pTNM (npr. `ypT1c ypN1a(sn)`).
- Pregled izveštaja uživo; **Kopiraj izveštaj** stavlja tekst u clipboard za unos u LIS.
- Baza slučajeva sa pretragom, statusima nacrt / finalizovan, ponovnim otvaranjem i evidencijom izmena (tabela `audit`).
- Izvoz u **JSON** (struktuirani podaci za istraživanje/registar) i **HL7 v2.5.1 ORU^R01**.

## Struktura

```
main.py                      pokretanje, stil
sinoptik/engine.py           učitavanje protokola, uslovi, validacija, tekst izveštaja
sinoptik/calculators.py      predlozi (gradus, pT, pN, MMR) i pTNM zbir
sinoptik/db.py               SQLite baza
sinoptik/export.py           JSON i HL7
sinoptik/ui/                 PySide6 (Qt) interfejs
protocols/*.json             definicije protokola
tests/                       automatski testovi (pytest)
```

## Dodavanje ili izmena protokola

Protokoli su JSON datoteke – za izmenu teksta ili dodavanje opcija nije potrebno menjati kod.
Lokalne dopune mogu se staviti u `%APPDATA%\IOV\Sinoptik\protocols\` (isti `id` zamenjuje ugrađeni protokol).

Element protokola:

```json
{"id": "dcis_grade", "label": "Nuklearni gradus DCIS", "type": "choice", "required": false,
 "show_if": {"item": "dcis", "in": ["present"]},
 "options": [{"id": "g1", "label": "Gradus I (nizak)"}, ...]}
```

- `type`: `choice` (jedan odgovor), `multi` (više odgovora), `number`, `text`
- opcija može imati `"input": "text" | "number" | "integer"` i `"unit"` (polje za unos uz opciju)
- `show_if`: `{"item","in"}`, `{"item","not_in"}`, `{"item","answered"}`, `{"all":[...]}`, `{"any":[...]}`, `{"not":...}`
- `suggest`: ime funkcije iz `calculators.py`; `code` na opciji koristi se u pTNM zbiru

## Ograničenja verzije 0.1

- Jedan „Tumor Characteristics” blok po slučaju (CAP dozvoljava ponavljanje za multifokalne tumore različitih karakteristika – za sada u komentar).
- RCB skor se računa van aplikacije (MD Anderson kalkulator) i unosi ručno; klasa se predlaže.
- HL7 poruka je generička (OBX po elementu); mapiranje na kodove vašeg LIS-a i CAP eCC/SDC identifikatore treba dogovoriti sa IT službom.
- Prevod protokola na srpski je radna verzija i treba ga stručno pregledati.

## Licenca CAP sadržaja

Protokoli CAP su zaštićeni autorskim pravom. Pre upotrebe van internog testiranja proveriti
CAP Cancer Protocol Terms of Use (www.cap.org/cancerprotocols), posebno odredbe o ugradnji
sadržaja u softver.
