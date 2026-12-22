# BRPIS – Patološki informacioni sistem

BRPIS je patološki informacioni sistem odeljenja patologije: od prijema materijala i makroskopije, preko
laboratorije (histologija, imunohistohemija, spoljne laboratorije, zalihe antitela), skeniranja preparata i
fotografija, do nalaza patologa sa CAP protokolima, šiframa MKB-10 i elektronskim potpisom. Radi na lokalnoj
mreži bolnice; podaci i slike ne izlaze iz bolnice. Interfejs i izveštaji su na srpskom jeziku (latinica).

*English:* BRPIS – Pathology Information System for a hospital pathology department: specimen intake, grossing,
histology and IHC lab, slide scanning and photos, imaging-centre orders and CAP-based pathology reports. Windows,
Serbian UI, runs on the hospital's local network only.

Program se ranije zvao **Sinoptik**. Interna imena ostaju stara, jer ih čita program koji je na svakom računaru
(paket `sinoptik/`, `sinoptik.ini`, `C:\ProgramData\Sinoptik\`, `%APPDATA%\IOV\Sinoptik\`, ime zip-a u folderu
za ažuriranje, zakazani zadaci). Pregled promena po verzijama: [CHANGELOG.md](CHANGELOG.md).

Aplikacija sadrži **107 protokola** – ceo aktuelni CAP katalog (resekcije, biopsije, biomarker šabloni i obdukcija).

| Protokol | Izvor | Staging |
|---|---|---|
| Dojka – invazivni karcinom (resekcija) – *ručno izrađen* | CAP Breast.Invasive.Res 4.11.0.0 (jun 2026) | AJCC 8 |
| Kolon i rektum – karcinom (resekcija) – *ručno izrađen* | CAP ColoRectal 4.4.0.1 (septembar 2025) | AJCC 8 |

Svi protokoli po organskim sistemima:

| Oblast | Broj | Protokoli |
|---|---|---|
| Dojka | 6 | Dojka – DCIS (biopsija); Dojka – DCIS (resekcija); Dojka – biomarkeri; Dojka – filodes tumor (resekcija); Dojka – invazivni karcinom (biopsija); Dojka – invazivni karcinom (resekcija) |
| Gastrointestinalni trakt | 26 | Anus – abdominoperinealna resekcija; Anus – lokalna ekscizija; Apendiks – karcinom (resekcija); Apendiks – neuroendokrini tumor; Distalni ekstrahepatični žučni vodovi; Duodenum i ampula – neuroendokrini tumor; GIST – biomarkeri; GIST – biopsija; GIST – resekcija; Intrahepatični žučni vodovi; Jednjak – karcinom; Jejunum i ileum – neuroendokrini tumor; Jetra – hepatocelularni karcinom; Kolon i rektum – biomarkeri; Kolon i rektum – karcinom (resekcija); Kolon i rektum – neuroendokrini tumor; Kolon i rektum – polipektomija (ekscizijska biopsija); Pankreas – egzokrini karcinom; Pankreas – neuroendokrini tumor; Perihilarni žučni vodovi; Tanko crevo – karcinom; Vaterova ampula – karcinom; Želudac – karcinom; Želudac / EGJ – HER2 biomarker; Želudac – neuroendokrini tumor; Žučna kesa – karcinom |
| Ginekologija | 9 | Endometrijum – karcinom; Gestacijske trofoblastne neoplazme; Ginekološki tumori – biomarkeri; Grlić materice – ekscizija; Grlić materice – resekcija; Jajnik, jajovod i primarni peritoneum; Materica – sarkom; Vagina – resekcija; Vulva – karcinom |
| Kosti i meka tkiva | 6 | Ewingov sarkom – biopsija; Ewingov sarkom – resekcija; Kost – biopsija; Kost – resekcija; Meka tkiva – biopsija; Meka tkiva – resekcija |
| Genitourinarni trakt | 17 | Bubreg – biopsija; Bubreg – nefrektomija; Ekstragonadni tumor germinativnih ćelija – biopsija; Ekstragonadni tumor germinativnih ćelija – resekcija; Mokraćna bešika – biopsija i TURBT; Mokraćna bešika – cistektomija; Penis – karcinom; Prostata – TURP / enukleacija; Prostata – iglena biopsija (nivo slučaja); Prostata – iglena biopsija (nivo uzorka); Prostata – radikalna prostatektomija; Testis – orhiektomija; Testis – retroperitonealna limfadenektomija; Ureter i pijelon – biopsija; Ureter i pijelon – resekcija; Uretra – biopsija; Uretra – resekcija |
| Grudni koš | 4 | Difuzni pleuralni mezoteliom; Pluća – biomarkeri; Pluća – karcinom (resekcija); Timus – timom i karcinom timusa |
| Glava i vrat | 10 | Glava i vrat – biomarkeri; Kožni karcinom glave i vrata; Larinks (supraglotis, glotis, subglotis); Mukozni melanom glave i vrata; Nazofarinks; Nosna duplja i paranazalni sinusi; Orofarinks (nezavisan od HPV) i hipofarinks; Orofarinks – karcinom povezan sa HPV; Pljuvačne žlezde; Usna duplja |
| Koža | 4 | Invazivni melanom kože – biopsija; Invazivni melanom kože – ekscizija / reekscizija; Karcinom Merkelovih ćelija kože; Melanom – biomarkeri |
| Endokrini sistem | 5 | Hipofiza – neuroendokrini tumor; Nadbubrežna žlezda – karcinom; Paragangliom i feohromocitom; Štitasta žlezda – biomarkeri; Štitasta žlezda – karcinom |
| Centralni nervni sistem | 1 | Centralni nervni sistem – tumori |
| Hematologija | 3 | Limfoidne neoplazme (prekursorske i zrele); Mijeloidne neoplazme i neoplazme mešovite / dvosmislene linije; Neoplazme plazma ćelija i bolesti depozicije imunoglobulina |
| Oko | 2 | Melanom uvee; Retinoblastom |
| Pedijatrija | 8 | Hepatoblastom – biopsija; Hepatoblastom – resekcija; Neuroblastom – biopsija; Neuroblastom – resekcija; Pedijatrijski tumori bubrega – biopsija; Pedijatrijski tumori bubrega – resekcija; Rabdomiosarkom i srodne neoplazme – biopsija; Rabdomiosarkom i srodne neoplazme – resekcija |
| Opšti | 4 | DNK mismatch repair (MMR) – testiranje; Kvantitativni IHH biomarkeri; Opšti šablon – biopsija tumora; Opšti šablon – resekcija tumora |
| Obdukcija | 2 | Obdukcija – odrasli; Obdukcija – centralni nervni sistem (odrasli) (CAP 1.0.0.0, decembar 2023) |

## Pokretanje (Windows)

1. Instalirati Python 3.11 – 3.14 sa python.org (označiti „Add Python to PATH”); za Python 3.15 još ne postoji paket za šifrovanje baze, pa `run.bat` sam bira ili instalira 3.14.
2. `run.bat` – pokreće aplikaciju iz izvornog koda.
3. `build_windows.bat` – pravi samostalnu aplikaciju `dist\Sinoptik\Sinoptik.exe`
   (folder `dist\Sinoptik` može se kopirati na druge računare; Python tamo nije potreban).
4. `build_portable.bat` – pravi **prenosivu verziju** `dist\Sinoptik-<verzija>-portable-win64.zip`: Windows
   Python 3.14 i svi paketi su u folderu, pokreće se sa `Sinoptik.bat` (ništa se ne instalira; uputstvo `PROCITAJ.txt`).
   Istu verziju pravi GitHub Actions (*Windows*) posle svakog push-a: testovi sa šifrovanjem i provera paketa.
   Posle svakog push-a na `main` zip `Sinoptik-<verzija>-portable-win64.zip` se preuzima sa stranice
   **Releases** (izdanje `v<verzija>`). Artefakt u Actions se čuva samo 1 dan i nije potreban.

Podaci se čuvaju lokalno u `%APPDATA%\IOV\Sinoptik\sinoptik.db` (SQLite). Imena pacijenata se ne čuvaju – samo broj slučaja i ID pacijenta.

## Funkcije

- Dinamički obrazac sa uslovnim pitanjima (npr. pitanja o DCIS se pojavljuju samo ako je DCIS prisutan;
  mezorektum i radijalna margina samo za tumore rektuma).
- Obavezni (CAP „core”) elementi označeni zvezdicom; nepopunjeni su istaknuti i navedeni u kartici „Nedostaje”.
- Automatski **predlozi** za sve vrednosti koje se izvode iz drugih parametara (nikad se ne primenjuju bez potvrde patologa):
  - dojka: skor mitoza iz broja mitoza na 10 HPF i prečnika vidnog polja (CAP tabela 1); Nottingham gradus iz
    tri skora; ER i PR status iz procenta pozitivnih ćelija; RCB klasa iz RCB skora; pT iz veličine i T4 kriterijuma;
    **RCB indeks i klasa (MD Anderson kalkulator ugrađen u aplikaciju)** iz dimenzija ležišta, celularnosti,
    procenta in situ karcinoma i nalaza u limfnim čvorovima;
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
  klik otvara panel u donjoj polovini obrasca (izbor svih napomena u padajućem meniju).
  - Napomene su sažeci CAP objašnjenja za sve protokole (`protocols/napomene/<id protokola>.json`; za dojku i kolorektum u ključu `"notes"` JSON protokola).
- **Izbor protokola**: padajući meni grupisan po organskim sistemima + polje za pretragu (kucati deo naziva, npr. „želud”).
- **Izbor parametara za izveštaj**: uz svaki parametar je polje „u izveštaju”. Isključeni parametar se precrta i
  ne pojavljuje se u tekstu izveštaja, clipboard-u ni HL7 poruci, ali se **podaci čuvaju** u bazi i u JSON izvozu
  (oznaka `"in_report": false`). Meni **Prikaz u izveštaju ▾**: uključi sve; sačuvaj trenutni izbor kao
  podrazumevani za protokol (važi za nove slučajeve); vrati podrazumevano. Pri finalizaciji aplikacija upozorava
  ako je isključen obavezni (CAP core) element.
- Zbirni red pTNM u kompaktnom zapisu (npr. `ypT1c(m)N1a(sn)M1`) – za sve protokole sa pT/pN kategorijama;
  predlozi za pT, pN i **pM** (pM iz zahvaćenih udaljenih mesta).
- **AJCC / UICC napomene** (zeleno, ispod pT/pN/pM): gde se izdanje TNM u CAP protokolu razlikuje od najnovijeg
  AJCC (8. izdanje / verzija 9) ili UICC TNM 9 (od 1.1.2026). Izvori i tekstovi: `sinoptik/staging_notes.py`.
- **FIGO stadijum – predlog** u ginekološkim protokolima (grlić, endometrijum FIGO 2009 i 2023, jajnik, vulva,
  vagina, sarkomi materice, trofoblastne neoplazme) iz pTNM i ostalih unetih parametara.
- **Kalkulatori u konvertovanim protokolima** (`sinoptik/autocalc.py`): ISUP gradusna grupa iz Gleason obrazaca,
  FNCLCC gradus, GIST rizik i gradus, WHO gradus NET-a, Nottingham (biopsija dojke), pT iz veličine / dubine /
  proširenosti i pN iz broja, lokalizacije, veličine i ENE čvorova za sve organe sa TNM klasifikacijom
  (uključujući glavu i vrat, pluća po stanicama, oko, mokraćne puteve, ginekologiju po FIGO kategorijama čvorova).
  Za svaki pN: „Status regionalnih čvorova” daje pNX (nisu dostavljeni) ili pN0 (svi negativni).
  Svaki predlog navodi na osnovu čega je izračunat.
- **Prošireni TNM** (podrazumevano uključen, spojeni zapis; *Prikaz u izveštaju ▾ → Prošireni TNM*): drugi red sa UICC deskriptorima
  L (limfna), V (venska), Pn (perineuralna invazija), G (gradus), R (rezidualni tumor na resekcionim marginama)
  i faktorima specifičnim za organ. Primer (kolorektum): `pT4bN2aM1c L1 V1 Pn1 G3 R0 | Bd3 TD2 pMMR`
  ili kompaktno `pT4bN2aM1cL1V1Pn1G3R0Bd3TD2pMMR`. Kada CAP ne razdvaja limfnu i vensku invaziju, piše se `LV1`
  (nije zvanični UICC simbol). R se odnosi na margine preparata – konačni R (npr. R2 zbog neresecirane metastaze)
  određuje tim. Za ostale protokole L, V, Pn, G i R se izvode iz odgovarajućih CAP pitanja kada postoje.
- Pregled izveštaja uživo; **Kopiraj izveštaj** stavlja tekst u clipboard za unos u LIS.
- Baza slučajeva sa pretragom, statusima nacrt / finalizovan, ponovnim otvaranjem i evidencijom izmena (tabela `audit`).
- Izvoz u **JSON** (struktuirani podaci za istraživanje/registar) i **HL7 v2.5.1 ORU^R01**.
- **Laboratorija** (od v0.34): narudžbenice za dodatnu obradu materijala (imunohistohemija, dodatno sečenje,
  prekalupljivanje, kalup i rezerva na uvid), tabla laboratorije sa tri kolone i evidencija sa izvozom u Excel;
  od v0.38 i zalihe reagenasa (klon, lot i rok trajanja antitela, upozorenje pre isteka roka), slanje materijala
  u spoljne laboratorije i rezultati imunohistohemije u nalazu (od v0.49 po jedno polje za svako naručeno antitelo
  i jedan red „Imunofenotip: …”) – vidi [Laboratorija](#laboratorija).
- **Citološki nalazi** (grupa „Citologija”): šabloni prema sistemima za izveštavanje u citologiji, sa izborom
  kategorije kao u sinoptičkim protokolima – vidi [Citologija](#citologija).

## Struktura

```
main.py                      pokretanje, stil
sinoptik/engine.py           učitavanje protokola, uslovi, validacija, tekst izveštaja
sinoptik/calculators.py      predlozi (gradus, pT, pN, MMR) i pTNM zbir
sinoptik/db.py               SQLite baza (zaključavanje slučajeva, provera revizije)
sinoptik/auth.py             korisnici, nivoi naloga i prava
sinoptik/lab.py              evidencija laboratorije: analize, antitela, narudžbenice, tabla, izvoz, uvoz spiska
sinoptik/storage.py          gde je baza (sinoptik.ini), šifrovanje (SQLCipher), ključ
sinoptik/backup.py           rezervne kopije
sinoptik/export.py           JSON i HL7
sinoptik/labels.py           nalepnice za kasetice i pločice, štampa (Windows, ZPL, folder)
sinoptik/datamatrix.py       DataMatrix kod za nalepnice (bez dodatnih paketa)
sinoptik/ui/                 PySide6 (Qt) interfejs (lab_window.py: tabla laboratorije; lab_orders.py: narudžbenice kod lekara)
protocols/*.json             definicije protokola (cap_*.json = automatski konvertovani)
tools/capconv/               konverzija CAP .docx → JSON i srpski prevod (prevod_sr.tsv)
tests/                       automatski testovi (pytest)
```

## Korisnici i rezervne kopije

**Prijava.** Pri prvom pokretanju pravi se nalog administratora. Svaki korisnik ima svoju BRPIS lozinku
(najmanje 10 znakova; 5 pogrešnih pokušaja zaključava nalog na 5 minuta; nova i resetovana lozinka mora se promeniti
pri prvoj prijavi). Korisnik povezan sa Windows nalogom prijavljuje se automatski (može se isključiti u
Podešavanja → Korisnici), ali se za potpis uvek traži BRPIS lozinka. Posle 15 minuta neaktivnosti program se
zaključava (ili Ctrl+L); otvoreni slučaj ostaje kakav je.

**Nivoi naloga** (od v0.33, laboratorijski tehničar od v0.34; određuje ih administrator u Podešavanja → Korisnici):

| Pravo | Administrator | Patolog | Lekar na specijalizaciji | Laboratorijski tehničar |
|---|---|---|---|---|
| Koje slučajeve vidi | sve | svoje i nedodeljene | svoje i nedodeljene | u listi svoje; bilo koji po broju ili kodu, samo makroskopski opis |
| Potpisani raniji nalazi istog pacijenta od kolega (kartica „Pacijent”) | sve | samo čitanje | samo čitanje | ne |
| Novi slučaj i nacrti | da | da | da | novi slučaj: broj, ID pacijenta, protokol, patolog (može i bez) |
| Makroskopski opis (diktiranje, fotografije, štampa koda slučaja) | da | da | da | da, dok slučaj nije potpisan |
| Finalizacija (potpis) | da | da | ne | ne |
| Dodatak (potpisan) | da | da | ne | ne |
| Izmeni izveštaj (potpisan) | da | svoj potpis, do 3 dana | ne | ne |
| Izvoz (JSON, HL7, registar za otvoreni slučaj) | da | da | ne | ne |
| Brisanje slučaja | da | dok nije potpisan | ne | ne |
| Pretraga (prozor sa uslovima), registar za period | da | ne | ne | ne |
| Podešavanja: folderi, kopije, dijagnostika, modeli za diktiranje, korisnici, baza | da | ne | ne | ne |
| Narudžbenica za laboratoriju („Dodatna obrada materijala”) | šalje | šalje | predlaže, patolog potvrđuje | ne |
| Tabla laboratorije: preuzimanje, predviđeno vreme, završeno i predato | da, obe laboratorije | ne | ne | svoja laboratorija |
| Analize i antitela koje laboratorija nudi | da | ne | ne | svoja laboratorija (antitela: Imunolab) |
| Evidencija laboratorije (Excel), štampači laboratorija | da | ne | ne | ne |

Ono što nivo ne sme nije ni na njegovoj traci alata (od v0.45 za sve opcije, iz jedne tabele prava): patolog i
lekar na specijalizaciji nemaju „Pretragu” ni „Podešavanja”, a lekar na specijalizaciji nema ni „Izvoz”,
„Finalizuj”, „Dodatak”, „Izmeni izveštaj”, „Obriši slučaj” ni „Potvrdi i pošalji”/„Odbij” u pregledu
narudžbenica. „Pročitaj ponovo sve nalepnice…” vidi samo administrator. Opcija koju nivo sme da koristi, ali ne u
ovom trenutku (npr. nijedan slučaj nije otvoren, izveštaj je potpisan, rok od 3 dana je istekao), ostaje vidljiva
i siva. Prozor i dalje ne zavisi samo od skrivanja: svaka radnja i baza proveravaju pravo ponovo.
Lekar na specijalizaciji ne štampa ništa (v0.46.1): nema „Štampa ▾”.
„Kopiraj izveštaj” imaju svi. Laboratorijski tehničar
posle prijave ne dobija prozor sa nalazima, nego tablu svoje laboratorije (vidi [Laboratorija](#laboratorija));
nalog mu se vezuje za Imunolab, Histolab ili obe laboratorije. Od v0.43 na tabli ima „Makroskopija…” (Ctrl+M):
prozor izveštavanja samo za makroskopski opis. Slučaj koji tehničar unese bez patologa je „nedodeljen” i vidi ga
svaki patolog i lekar na specijalizaciji dok ga neko ne preuzme u polju „Patolog”. Ostala polja i ostali delovi
izveštaja su za tehničara zatvoreni, i to proverava i baza pri čuvanju, ne samo prozor.

**Svoj slučaj** je onaj koji je korisnik uneo, pripremio ili potpisao, ili koji mu je dodeljen u polju
**Patolog**. To polje je lista patologa: novi slučaj patologa je odmah njegov, a lekar na specijalizaciji u njemu
bira patologa koji će potpisati, pa ga i taj patolog vidi u svojoj listi. Dok patolog nije izabran, slučaj vide
samo onaj ko ga je uneo i administrator (program na to podseti pri čuvanju). Ko potpiše izveštaj postaje patolog
slučaja. Patolog može slučaj da preda kolegi izborom u istom polju; ako ga posle toga više ne bi video, program
prvo pita. Ista pravila važe za listu slučajeva i otvaranje slučaja. Kada broj slučaja već postoji kod drugog
korisnika, program kaže kod koga, ali ne i šta je u slučaju.

**Raniji nalazi istog pacijenta.** Jedini izuzetak je kartica „Pacijent”: uz svoje slučajeve, patolog i lekar na
specijalizaciji u njoj vide i **potpisane** nalaze kolega za istog pacijenta (isti ID pacijenta), npr. biopsiju
pre resekcije. Takav nalaz nosi ime patologa koji ga je potpisao i oznaku „samo čitanje”: tekst se čita ispod
liste, a slučaj se ne otvara i ne menja. Nacrti kolega se ne vide.

**Rok od 3 dana.** Patolog koji je potpisao izveštaj može sam da ga izmeni („Izmeni izveštaj”) najkasnije 3 dana
(72 sata) posle potpisa; traka iznad obrasca pokazuje do kada. Posle toga izmenu otvara administrator (uz razlog),
a patolog je unosi i ponovo potpisuje. Novi potpis znači nova 3 dana. „Dodatak” nema rok.

Nivo „Samo čitanje” je ukinut: nalog koji ga još ima može da se prijavi, ali ne vidi slučajeve dok mu
administrator ne dodeli drugi nivo. Ograničenja po nivoima sprovodi program. Baza je jedna i svi računari imaju
isti ključ, pa nivoi ne štite od nekoga ko ima pristup samoj datoteci baze; za to služe prava na folderu i
šifrovanje (vidi „Zajednička baza odeljenja”).

Finalizacija je elektronski potpis: traži se lozinka, a izveštaj se završava redom
„Elektronski potpisao: dr …, 21.11.2026. 14:30”. Nacrt lekara na specijalizaciji nosi red
„Pripremio: … (lekar na specijalizaciji)”, a finalizuje ga patolog kome je dodeljen.

**Potpisan izveštaj se ne menja.** Naknadni nalazi (IHH, molekularne analize, dodatni preseci) dodaju se kao
**Dodatak**: poseban tekst sa datumom i sopstvenim elektronskim potpisom, prikazan ispod izveštaja (i u kopiji,
JSON-u, HL7 poruci i nedeljnom izvozu). Kada se menja sam izveštaj (dijagnoza, stadijum, margine…), koristi se
**Izmeni izveštaj**: obavezan razlog, potpisana verzija se čuva nepromenjena, a nova verzija se ponovo finalizuje i
počinje redom „IZMENJENI IZVEŠTAJ – verzija N. Razlog izmene: … Zamenjuje verziju N-1 (potpisao …, datum).”
**Biomarkeri** se dodaju kao strukturisani dodatak po CAP šablonu (dojka, kolorektum, MMR, želudac HER2, GIST,
ginekološki tumori, glava i vrat, pluća, štitasta žlezda, melanom, kvantitativna IHH); šabloni za tumor slučaja su
označeni ★. Vrednosti se čuvaju kao podaci, pa se mogu pretraživati (npr. ER status) i izvoziti.
**Istorija** prikazuje sve verzije, dodatke i dnevnik promena. Kartica **Pacijent** prikazuje ranije nalaze istog
pacijenta (po ID-ju), npr. biopsiju pre resekcije; dvoklik otvara svoj slučaj. Patolog i lekar na specijalizaciji u
njoj vide svoje slučajeve i potpisane nalaze kolega za istog pacijenta (samo čitanje), administrator sve.

**Rezervne kopije.** Podešavanja → Rezervne kopije: folder na drugom disku (nikad isti folder kao baza).
Kopija se pravi pri prvom pokretanju u danu i pri zatvaranju ako je poslednja uspešna starija od 24 h, proverava se
(`integrity_check` i broj slučajeva) i čuva kao `sinoptik_GGGG-MM-DD_SSMM.zip`. Čuva se najnovija kopija svakog dana
14 dana, svake nedelje 8 nedelja, svakog meseca 12 meseci i svake godine trajno. Jednom nedeljno se svi finalizovani
izveštaji izvoze i kao tekst + JSON (`izvestaji\GGGG-Wnn`). Status u donjem desnom uglu postaje narandžast posle
48 h i crven posle 7 dana bez uspešne kopije. Vraćanje kopije (administrator) prvo čuva trenutnu bazu.

Zakazani zadatak na računaru sa bazom (radi i kad niko ne otvori program): `server_task.bat` pored
`Sinoptik.exe`, pokrenut kao administrator (svaki dan u 02:00, kao SYSTEM). Ishod svake kopije se upisuje u
`C:\ProgramData\Sinoptik\sinoptik.log`. Kod zajedničke baze kopije pravi samo računar sa bazom (`server = da`).

## Zajednička baza odeljenja

Detaljno uputstvo za IT i plan pilota: [docs/PILOT.md](docs/PILOT.md).

- Baza (`sinoptik.db`) je na posebnom računaru u deljenom folderu (`\\SERVER\Sinoptik`), sa dozvolama za jednu
  Windows grupu. Mesto baze se čuva u `C:\ProgramData\Sinoptik\sinoptik.ini` (primer: `sinoptik.ini.primer`).
- **Šifrovanje** (SQLCipher, AES-256): baza i rezervne kopije su nečitljive bez ključa. Ključ se na svakom računaru
  čuva zaštićen za taj računar (Windows DPAPI); upisuje se jednom, kao **kod za oporavak** od 14 grupa po 4 znaka,
  koji administrator dobija pri šifrovanju i čuva zaključan. Bez koda šifrovana baza ne može da se otvori.
- Podešavanje: prvo pokretanje na novom računaru („Zajednička baza odeljenja”) ili Podešavanja → Baza podataka
  (administrator: premeštanje u deljeni folder, šifrovanje, prikaz koda).
- **Zaključavanje**: nacrt uređuje jedan korisnik; ostali vide 🔒, ime i računar, i slučaj samo za čitanje.
  Zaključavanje ističe 3 minuta posle pada računara ili mreže; administrator ga može preuzeti odmah.
- **Bez prepisivanja**: čuvanje se odbija ako je slučaj u međuvremenu izmenio neko drugi.
- Režim dnevnika (journal) prilagođen mrežnom folderu, čekanje do 15 s kada drugi upisuje, ponovno povezivanje
  posle prekida mreže, osvežavanje liste slučajeva svakog minuta.
- Starija verzija programa odbija bazu koju je nadogradila novija – ažurirati sve računare zajedno.

## Makroskopski opis

Svaki protokol resekcije i biopsije (94) počinje sekcijom **Makroskopski opis**: fiksacija, oznaka na posudi, broj
delova, dimenzije, za resekcije masa, orijentacija i tuš po marginama, za resekcije creva/organa digestivnog trakta
dužina segmenta, zatim opis, ključ kaseta i ko je uradio makroskopski opis (popunjava se automatski imenom prvog
korisnika koji unosi podatke). **Prikaz: Makroskopski opis** (desno od polja Patolog) prikazuje samo tu sekciju i
elemente CAP protokola koji se beleže pri makroskopiji (sekcija Preparat, lokalizacija, fokalnost i veličina
tumora, broj tumora, makroskopski nalazi, mezorektum, masa prostate…) sa pratećim pitanjima. To su isti odgovori kao
u celom protokolu, pa sve uneto pri makroskopiji odmah ide u sinoptički izveštaj; makroskopski opis je prvi blok
izveštaja.

### Kod slučaja: štampa i skener

**Štampa ▾ → Štampaj kod slučaja…** štampa samo kod, jedan ili više na A4 za sečenje (list sa makroskopskim opisom
se više ne štampa, od 5. decembra 2026). Kod slučaja i nalepnice štampaju samo laboratorijski tehničar i
administrator (v0.44); ostali ne vide „Štampa ▾”. Kod nosi samo broj slučaja
(nnnnn/yy, za raspon prvi broj), sa brojem sitno ispod, i staje u 4 × 2 cm; dovoljni su običan papir i bilo koji
štampač. Vrstu koda (bar kod ili QR kod) i mesto na listu bira administrator u **Podešavanja → Položaj koda na
A4…** (polja od 1 cm, klik na gornji levi ugao koda; isto za sve računare i štampače; podrazumevano gore desno).

Skener: radi **bilo koji USB skener u režimu tastature** („keyboard wedge”, HID), bez drajvera, podešen da posle
koda pošalje Enter (fabričko podešavanje kod većine). **Bar kod** (podrazumevano) čitaju i najjeftiniji **1D
skeneri** (laserski ili CCD) i 2D skeneri; **QR kod** čita samo **2D skener** (imager). Skener samo „otkuca” broj:
program sam prepozna skeniranje, gde god da je kursor, otvori slučaj i upiše broj u pretragu levo. Ako u programu
minut nije bilo unosa, slučaj se odmah otvara; inače program pita. Skeniranje dok je otvoren dijalog se ne
obrađuje. Raspored tastature (srpski ili engleski) nije bitan.

### Makroskopske fotografije

Panel **Fotografije** (levo, ispod liste slučajeva – donje dve trećine) prikazuje fotografije sa makroskopske stanice za broj slučaja koji je unet:
sličice po delovima uzorka, dvoklik otvara fotografiju u Windows pregledaču, „Otvori folder” otvara folder slučaja.
Fotografije se čitaju sa deljenog foldera (podešava administrator: Podešavanja → Folder makroskopskih fotografija… ili dugme „Folder fotografija…” u panelu, npr.
`\\SERVER\Makroskopija`; za sve računare ili samo za jedan) po rasporedu `<godina>\1234-26\1234-26_<deo>_<redni broj>.jpg`; program ih ne kopira
i ne menja. Detalji za IT: [docs/PILOT.md](docs/PILOT.md), tačka 6b.

### Indeksiranje fotografija i preparata

Program prolazi kroz sve podfoldere foldera fotografija i foldera skenera, do kraja. Svaka fotografija i svaki
preparat se obrađuju jednom: posle toga se gledaju samo novi i izmenjeni fajlovi, a najnoviji idu prvi, pa su
skorašnji slučajevi spremni odmah, a stari se dopunjavaju u pozadini. Prolaz nikad ne staje kod prvog poznatog
fajla, pa nijedan stariji fajl ne ostaje preskočen. Prekinut prolaz nastavlja se sledeći put. Fajl koji je nestao
iz foldera se označi, ne briše se iz spiska. Prozor **Fotografije/Sken** pokazuje koliko je indeksirano i koliko je
preostalo.

Indeks je na disku svakog računara (`%LOCALAPPDATA%\Sinoptik\indeks`: `fotografije.db` i `preparati.db`), sa
putanjama u odnosu na izabrani folder. Najpotpuniji indeks može da se kopira na drugi računar: u prozoru
Fotografije/Sken dugme „Otvori folder indeksa” pokazuje fajlove, a „Uvezi kopiju indeksa…” dodaje ono što na tom
računaru nedostaje i zatim proverava sve prema folderu (veličina i vreme svakog fajla). Ručne dodele preparata
čuvaju se i u zajedničkoj bazi, pa ispravka napravljena na jednom računaru važi na svima i ima prednost nad
pročitanom nalepnicom.

U panelu **Preparati** crveno upozorenje navodi kalupe koji nedostaju (npr. ima kalupe 1, 2, 4 i 8, nedostaju
3, 5, 6 i 7; ex tempore EXTn se gledaju posebno). Ispod su mogući kandidati sa „?”: prvo preparati bez broja
skenirani istog dana, pa najbliži po vremenu (desni klik → Dodeli slučaju). Manje je verovatno da preparat nije
skeniran ili nije mogao da se skenira.

### Nalepnice za kasetice i pločice

Dugme **Nalepnice** otvara prozor za broj slučaja koji je unet. Vide ga i štampaju samo laboratorijski tehničar
(u prozoru Makroskopija…) i administrator (v0.44). Kartica „Kasetice” prima kalupe kao
`1-5, 8, EXT1` (EXT su ex tempore kalupi), kartica „Pločice” tabelu: kalup, bojenje ili antitelo, broj pločica i
napomenu (npr. nivo). Desno je pregled svih nalepnica.

Nalepnica ima isti raspored koji čita skener preparata: broj slučaja gore (`10926/26`), kalup ispod (`000001`,
ex tempore `0EXT1`); pločica ispod toga ima bojenje i redni broj pločice. Uz tekst je DataMatrix kod sa istim
brojevima (`10926/26-000001`, druga pločica tog kalupa `10926/26-000001-2`). Ime pacijenta, ID pacijenta i broj
istorije se ne štampaju.

Štampač se podešava u istom prozoru, posebno za kasetice i posebno za pločice, i pamti se na tom računaru:
običan Windows štampač (jedna nalepnica = jedna strana veličine nalepnice; podrazumevano),
ZPL za Zebra i slične štampače (preko Windows štampača ili mreže, port 9100) ili datoteka u folderu koji prati
program štampača kasetica (kolone `vrsta;slucaj;kalup;oznaka;plocica;bojenje;napomena;kod`). Veličina nalepnice
se zadaje u milimetrima (podrazumevano 26 × 12 mm za kasetice, 25 × 25 mm za pločice).

## Laboratorija

Od v0.34 BRPIS ima dva radna okruženja. **Izveštavanje** je prozor sa nalazima, koji posle prijave dobijaju
administrator, patolog i lekar na specijalizaciji. **Laboratorija** je tabla koju posle prijave dobija
laboratorijski tehničar. Povezuje ih narudžbenica za dodatnu obradu materijala: jedna narudžbenica je jedna
analiza za jedan slučaj.

Svaka analiza pripada jednoj laboratoriji i njene kartice vidi samo ta laboratorija:

| Laboratorija | Analize na početku |
|---|---|
| Imunolab | Imunohistohemija; Kalup(i) na uvid; Prekalupljivanje; Spoljna laboratorija (od v0.38) |
| Histolab | Kalup(i) na uvid; Prekalupljivanje; Dodatno sečenje – nastaviti niz; Dodatno sečenje – n nivoa (dubine na po 50 µm); Doneti rezervu nnnn/yy na uvid; Doneti rezervu nnnn/yy i spremiti kasetice; Spoljna laboratorija (od v0.38) |

„Kalup(i) na uvid” i „Prekalupljivanje” su zato u meniju lekara po dve stavke: „Imunolab · Kalup(i) na uvid” i
„Histolab · Kalup(i) na uvid”, i isto za prekalupljivanje.

**Citologija** (od v0.84.0) je treća laboratorija: prima citološke uzorke i na početku nema analiza ni spoljnu
laboratoriju (svoje analize, npr. ćelijski blok, dodaje u „Analize…”; na njihovoj narudžbenici piše „Razmaz”
umesto „Kalup”). Uzorak dobija karticu na dva načina: aspiracija tankom iglom iz Centra za imidžing dijagnostiku
primljena na „Prijem biopsija…” sa PH brojem, ili „Prijem citološkog uzorka…” na tabli Citologije (razmazi iz
Nuklearne medicine i drugi uzorci: PH broj, odakle, materijal, broj razmaza, broj uputnice). Kolone njene table su
**Primljeno**, **Bojenje – u radu** i **Predato patologu**. Nalog tehničara dobija laboratoriju „Citologija”;
„Imunolab i Histolab” je ne uključuje, a administrator bira i „Sve laboratorije”.

### Lekar: „Dodatna obrada materijala”

Traka odmah ispod trake alata, iznad obrasca (klik na naslov je skuplja i širi).

- Iz menija se bira analiza; ime laboratorije ispred nje kaže kome narudžbenica ide. Uz analizu se upisuje kalup
  (ili više njih), za „n nivoa” broj nivoa (1–50), a za rezervu broj slučaja čija se rezerva traži (ponuđen je broj
  otvorenog slučaja).
- **Imunohistohemija:** meni sa brojem 1 nudi sva antitela; „+” dodaje sledeći (2, 3, …), do 100 antitela u jednoj
  narudžbenici, a „−” uklanja poslednji. Kucanjem se spisak sužava; važi samo ceo naziv sa spiska. Antitelo koje
  nije trenutno dostupno ili mu je istekao rok trajanja je sivo i ne može da se naruči („CD30 (nije dostupno)”,
  „CD30 (istekao rok)”). Oznaka „(pri kraju)” uz naziv znači da reagensa ima još malo; takvo antitelo može da se
  naruči.
- **Pošalji** (patolog, administrator): program pita „Samo elektronski” ili „Elektronski i odštampaj” na štampaču
  laboratorije kojoj je narudžbenica upućena. Novi ili izmenjeni slučaj se pre toga sam sačuva, pa narudžbenica
  uvek pripada sačuvanom slučaju. Na narudžbenicu idu PH broj, ID pacijenta, organ i patolog slučaja.
- **Predloži patologu** (lekar na specijalizaciji): predlog vidi patolog izabran u polju „Patolog”, a laboratorija
  ga dobija tek kada ga patolog potvrdi („Potvrdi i pošalji”). Patolog može predlog i da izmeni ili odbije (uz
  razlog), a lekar koji ga je napravio da ga izmeni ili povuče.
- Desno su **narudžbenice otvorenog slučaja** sa stanjem: čeka potvrdu patologa; naručeno; u radu (ko je preuzeo,
  od kada i predviđeni završetak); završeno i predato (ko i kada); nije moguće (razlog). Narudžbenica može da se
  otkaže dok je laboratorija nije preuzela.
- Dugme **Laboratorija** na traci alata otvara pregled svih narudžbenica korisnika (administrator: svih), sa
  pretragom po PH broju ili ID-ju pacijenta. Broj u zagradi, npr. „Laboratorija (2)”, kaže koliko predloga čeka
  potvrdu tog patologa.
- **Spoljna laboratorija** (od v0.38): uz kalup se označava **Šalje se** (kalup(i), pločice ili oboje), upisuje
  **Tražena analiza** (npr. EGFR, KRAS, HER2 FISH, konsultacija) i, ako je poznato, **Odredište**. Oba polja nude
  spisak laboratorije, a može da se upiše i nešto drugo. Kada rezultat stigne, upisuje ga laboratorija, patolog
  slučaja ili administrator („Rezultat stigao…” u redu narudžbenice), a „Ispravi…” ispravlja pogrešno upisan
  rezultat.
  - **U nalaz…** stavlja rezultat u odeljak **„Rezultati spoljnih laboratorija”** nacrta, npr. „EGFR – Institut X
    (kalup A3), rezultat od 26.11.2026.: bez mutacije”; patolog tekst vidi i menja pre čuvanja. Dugme **Spoljne
    laboratorije u nalazu…** menja ili uklanja ceo odeljak. Kod potpisanog izveštaja „U nalaz…” otvara dodatak.
  - Kada je rezultat ispravljen, a u nalazu je ostao raniji tekst, red narudžbenice kaže **„u nalazu je raniji
    tekst”**. „U nalaz…” tada u nacrtu zamenjuje raniji tekst ispravljenim, a kod potpisanog izveštaja dodatak
    počinje rečima „Ispravka rezultata spoljne laboratorije:”. Nalaz se nikada ne menja sam.
- **Imunohistohemija u obrascu izveštaja** (od v0.49): kada patolog pošalje narudžbenicu imunohistohemije (ili
  potvrdi predlog lekara na specijalizaciji), odmah posle odeljaka protokola (pre odeljka „Šifre”) se sam pojavi
  odeljak **„IMUNOHISTOHEMIJA”** sa jednim redom za svako naručeno antitelo (kalup, klon kada je poznat). Predlog
  koji čeka patologa ne daje redove.
  - Dok laboratorija nije završila, red je siv i ne menja se: „Naručeno – čeka laboratoriju”. Kada tehničar
    preuzme karticu („U radu”), red piše „Preuzeto u rad – bojenje nije započeto”. Na kartici u „U radu” dugme
    **„Na bojenju…”** ima kvačicu za svako antitelo (i „Sva antitela”); za štiklirano antitelo ispod reda crveno
    piše **„U procesu IHC bojenja”**. Kvačica može da se skine dok je kartica u radu, „Vrati u naručene” ih briše,
    a za „Završeno i predato” nisu potrebne. Kartica pokazuje „Na bojenju: 2/5”; ko je i kada štiklirao čuva se
    na liniji antitela i u dnevniku laboratorije. Kartica sa „Nije moguće” ostavlja redove sive, sa „Nije urađeno:
    razlog”.
  - Kada je kartica zelena („Završeno i predato”), redovi te narudžbenice se otključavaju za patologa (i za lekara
    na specijalizaciji, po običnim pravilima nacrta). **Rezultat** je obavezan: Pozitivan, Fokalno pozitivan,
    Mrljasto (patchy) pozitivan, Negativan, Neinterpretabilan. **Procenat ćelija** (1–100) je obavezan za fokalno
    i mrljasto pozitivan, nije obavezan za Pozitivan, a za Negativan i Neinterpretabilan se ne nudi.
    **Intenzitet** (Jak, Umeren, Slab, Mozaičan) je obavezan za pozitivne i delimično pozitivne rezultate.
    **Napomena** (npr. „membranski”) nije obavezna. Spiskovi su podaci u `sinoptik/ihc.py` i mogu da se dopune.
  - Isto antitelo naručeno dva puta daje dva reda; u nalazu se razlikuju po kalupu („CD20 [A1]”).
  - U nalazu je sve u jednom redu, posle odeljaka protokola, a pre šifara: **„Imunofenotip: CK7 pozitivan (jak), p63 pozitivan
    (umeren, 80%); CD30 fokalno pozitivan (20%, slab); CK20, S100 negativan; ER neinterpretabilan.”** – prvo
    pozitivni, pa delimično pozitivni, pa negativni, pa neinterpretabilni, svaka grupa redom naručivanja.
  - **Finalizacija** se ne može dok otključan red nema potpun rezultat (za neuspelo bojenje: „Neinterpretabilan”).
    Ako je bojenje još u toku, program pita; ta antitela tada nisu u nalazu, a rezultat se kasnije dodaje kao
    dodatak.
  - Kod potpisanog izveštaja dugme **Imunohistohemija – dodatak…** u traci „Dodatna obrada materijala” nudi
    antitela završena posle potpisa; tekst dodatka je red „Imunofenotip: …”.
  - Izveštaji potpisani pre v0.49 zadržavaju svoj tekst i tabelu „Imunohistohemija”. Nacrt sa tabelom iz v0.38
    pri nadogradnji dobija redove nove vrste (pozitivno → Pozitivan, fokalno pozitivno → Fokalno pozitivan,
    negativno → Negativan, nije interpretabilno → Neinterpretabilan; ranija napomena ostaje napomena).
  - Rezultati se čuvaju sa slučajem (Ctrl+S) i, za svaku liniju narudžbenice, u tabeli `ihc_results` sa istorijom
    promena (`ihc_result_log`: ko i kada). JSON izvoz ih nosi po antitelu, HL7 kao poseban OBX za svako antitelo,
    a list „Antitela” u evidenciji laboratorije kolone Rezultat, Procenat, Intenzitet i Napomena.

### Tehničar: tabla laboratorije

Tri kolone; kartica ide sleva nadesno.

| Kolona | Kartica | Šta tehničar radi |
|---|---|---|
| **Naručene** | žuta: patolog, PH broj, organ, kalup, ID pacijenta, analiza (antitela su numerisana), vreme naručivanja | „Preuzmi” |
| **U radu** | bela: uz to ko je preuzeo i kada, i predviđeni završetak | „Predviđeno vreme…” (imunohistohemija: tura i datum; ostalo: danas ili sutra i vreme), „Završeno i predato”; pod „Još”: „Vrati u naručene”, „Nije moguće…” (uz razlog) |
| **Završeni preanalitički procesi** | zelena: uz to ko je završio i kada je predato patologu | – |

Slanje u spoljnu laboratoriju (od v0.38) ide kroz iste kolone: u „Naručene” kartica ima **Poslato…** (datum i
odredište), u „U radu” stoji kao „poslato, čeka se rezultat” sa dugmetom **Rezultat stigao…** (datum i tekst
rezultata, do 1000 znakova), a među završenim **Ispravi rezultat…** (kartica tada pokazuje ko je i kada ispravio).
Pod „Još” su „Vrati u naručene” i „Nije moguće…”. **Spoljne laboratorije…** na traci alata vodi spiskove
odredišta i traženih analiza svake laboratorije, koje lekar dobija u meniju.

- Tabla se osvežava sama na 20 sekundi; nova narudžbenica se pojavi bez ikakve radnje. Tehničar vezan za obe
  laboratorije i administrator biraju jednu laboratoriju ili obe.
- Završene kartice su za današnji dan. Raniji dan se bira datumom, a kartice jednog slučaja ili pacijenta nalaze
  se upisom PH broja ili ID-ja pacijenta, bez obzira na dan.
- Računar u laboratoriji je zajednički: posle 15 minuta bez aktivnosti tabla se zaključava (ili Ctrl+L), ali ostaje
  vidljiva i dalje se osvežava. Dugmad rade posle „Prijava”; tako i sledeći tehničar preuzima tablu pod svojim
  imenom.
- Istu karticu preuzima samo jedan tehničar; ko zakasni dobija poruku ko ju je preuzeo. Radnja sa kartice koja je
  u međuvremenu promenjena na drugom računaru se ne izvršava, nego tabla pokaže novo stanje.
- **Analize…**: analize koje laboratorija nudi lekarima – nova analiza za svoju laboratoriju (lekar uz nju upisuje
  kalup, kalup i broj nivoa, ili broj slučaja čija se rezerva traži), „Ukloni iz ponude” i „Vrati u ponudu”.
  Izmena je u meniju lekara najkasnije za 20 sekundi.
- **Antitela…** (Imunolab): novo antitelo, preimenovanje i uklanjanje sa spiska. Spisak se unosi ručno („Novo
  antitelo…”, ili „Dodaj više…” za nalepljen spisak) ili se uvozi iz tekstualnog fajla ili iz Excela („Uvezi iz
  fajla…”: .txt, .csv, .xlsx). Pre dodavanja program prikazuje šta je našao u fajlu: bira se list i kolona sa
  nazivima i broj naslovnih redova, a uz svaki naziv piše šta će biti (novo, već na spisku, vraća se na spisak,
  menja podatke, predugačak naziv). Broj antitela nije ograničen.
- **Zalihe reagenasa** (od v0.38, u istom prozoru „Antitela…”):
  - **Stanje** antitela: „Dostupno”, „Pri kraju” (lekar može da naruči i vidi oznaku) i „Nije trenutno dostupno”
    (lekar ga vidi sivo i ne može da naruči).
  - **Podaci i lot…** (ili dvoklik na red): klon, proizvođač, lot u upotrebi i rok trajanja. Sve je neobavezno;
    antitelo bez roka ne ističe. Datum se upisuje kao 31.03.2027. ili kao 03/2027 (tada važi poslednji dan
    meseca). Jedno antitelo ima jedan lot: novi lot zamenjuje stari posle pitanja, a stari ostaje u dnevniku
    laboratorije i na narudžbenicama koje su njime završene.
  - **Rok trajanja:** antitelo kome je rok istekao računa se kao nedostupno dok se ne upiše novi lot. Istekli rok
    i rok koji ističe u narednih 30 dana obeleženi su u spisku; „Samo upozorenja” prikazuje samo antitela na koja
    treba obratiti pažnju. Na tabli Imunolaba tada stoji red, npr. „Reagensi: 1 istekao, 3 ističu u narednih 30
    dana – prikaži”. Antitelo sa isteklim rokom koje laboratorija prebaci na „Nije trenutno dostupno” u tom redu
    se više ne broji.
  - **Uvoz iz fajla** čita i klon, proizvođača, lot i rok trajanja: kolone se prepoznaju po naslovima ili se
    biraju ručno („Podaci o reagensu u fajlu”). Antitelo koje je već na spisku dobija podatke iz fajla, a uz novi
    podatak piše šta se zamenjuje, npr. „0012 (bilo: A1)”. Prazna polja u fajlu ništa ne menjaju. Ako se antitelo
    u fajlu ponavlja sa različitim podacima (red za svaku bočicu), uzima se prvi red i to piše u pregledu.
  - Kada se kartica završi („Završeno i predato”), uz svako antitelo narudžbenice ostaju klon i lot kakvi su tada
    bili.

### Administrator

- **Podešavanja → Korisnici:** nivo „Laboratorijski tehničar” i laboratorija naloga (Imunolab, Histolab ili obe).
- **Podešavanja → Štampači laboratorija…:** naziv mrežnog štampača svake laboratorije, onako kako ga Windows
  prikazuje na računarima lekara („Za sve računare”); ako se štampač na nekom računaru zove drugačije, upisuje se
  i „Samo ovaj računar”. „Probna strana” proverava štampač. Štampač mora biti dodat na svakom računaru sa kog se
  naručuje; bez toga narudžbenica sa tog računara ide samo elektronski.
- **Mrežni štampač po IP adresi (od v0.40.1):** umesto Windows naziva, „Način: Mrežni štampač (IP adresa i port)”
  i upišite IP adresu (ili mrežni naziv) štampača i port, za HP LaserJet Pro 4003dn i M404dn obično **9100**. Tada
  ništa ne treba dodavati u Windows: narudžbenica se pretvori u PDF i šalje pravo na štampač (port 9100, PJL,
  ENTER LANGUAGE=PDF). Adresa se proverava pri upisu; mrežni štampač važi za sve računare (i ispred naziva „Samo
  ovaj računar”). „Probna strana” šalje stranu sa nazivom laboratorije i kaže tačno šta nije u redu (štampač ne
  odgovara posle 5 s, odbija vezu na portu, naziv nije pronađen). Ako štampa prave narudžbenice ne uspe,
  narudžbenica je i dalje u laboratoriji (elektronski), a program nudi „Štampaj na drugom štampaču…” (Windows
  dijalog za štampu) ili „Sačuvaj kao PDF…”. **Provera i dijagnostika** ima red za štampač svake laboratorije
  (dostupan ili ne).
- **Laboratorija → Tabla laboratorije…:** ista tabla kao kod tehničara, bez zaključavanja.
- **Laboratorija → Evidencija laboratorije (Excel)…:** jedan red po narudžbenici koja je stigla u laboratoriju,
  za period po datumu naručivanja: ID pacijenta, PH broj, patolog, organ, kalup; po jedna kolona za svaku analizu;
  podaci sa kartice (naručeno, naručio, predložio, slanje, laboratorija, preuzeo, preuzeto, predviđeno, završio,
  završeno i predato, stanje, razlog, ko je i kada zatvorio narudžbenicu koja nije završena); na kraju po jedna
  kolona za svako antitelo. „Izvezi u Excel…” pravi .xlsx. Od v0.38 fajl ima i list „Antitela”: jedan red za
  svako antitelo narudžbenice – PH broj, ID pacijenta, kalup, antitelo, klon i lot kojim je urađeno, vreme predaje
  i stanje narudžbenice – i kolone slanja u spoljne laboratorije: Odredište, Šalje se, Tražena analiza, Poslato,
  Rezultat stigao, Rezultat.

Evidencija je u istoj šifrovanoj bazi kao nalazi (tabele `lab_*`) i ulazi u iste rezervne kopije. Kada se u
slučaju ispravi PH broj, ID pacijenta ili organ, ispravka prelazi na njegove narudžbenice; brisanje slučaja
otkazuje narudžbenice koje laboratorija još nije preuzela, a kartice u radu i završene ostaju.

## Šifre ICD-O-3 i MKB-10

Na kraju obrasca (84 protokola) je sekcija **Šifre (ICD-O-3 / MKB-10)** sa predlozima, koje patolog potvrđuje kao
i ostale izračunate vrednosti („Primeni sve predloge”):

- **Topografija** iz lokalizacije tumora (npr. sigmoidni kolon → C18.7), inače organ protokola (C18.9). Više
  lokalizacija istog organa → .9 (za jedan tumor koji prelazi granicu upisuje se .8).
- **Morfologija** iz histološkog tipa (1.176 tipova, i kod protokola gde su tipovi grupisani pod naslovom – mokraćna
  bešika, bubreg, prostata, larinks, timus…; ICD-O-3.2 sa dopunama NAACCR/SEER; šifre zavisne od lokalizacije, npr.
  acinarni adenokarcinom pluća 8551/3, prostate 8140/3). Deo tipova nema sigurnu šifru
  (npr. novi entiteti SZO 5. izdanja) – spisak je u `tools/icdo/nekodirano.txt`; tada se šifra upisuje ručno.
- **MKB-10** iz topografije i morfologije: maligni tumori (/3) – šifra lokalizacije, uz izuzetke melanom kože (C43),
  mezoteliom (C45) i Kapošijev sarkom (C46); in situ (/2) – D00–D09. Benigni, nesigurnog ponašanja i
  hematolimfoidni tumori se šifriraju ručno.
- Ručno upisana šifra se proverava (format i postojanje u tabeli). Šifre su varijable kao i ostali podaci, pa se
  mogu pretraživati i izvoziti (osnova za izvoz u registar za rak).

Tabela se pravi skriptom `tools/icdo/build_icdo.py` (izvori i pravila su opisani u skripti).

## Citologija

Grupa **Citologija** u izboru protokola sadrži šablone za citološke nalaze. Svaki šablon prati jedan sistem za
izveštavanje: dijagnostička kategorija (obavezno, rimski broj ispred naziva bliskog knjizi), podkategorije koje se
pojavljuju samo uz svoju kategoriju, adekvatnost uzorka, dodatne analize i komentar. Na početku je kratak
**Makroskopski opis** (fiksacija razmaza, oznaka na posudi, opis primljenog uzorka, ko je primio), a podaci o
uzorku (postupak, broj prolaza i razmaza, zapremina i izgled tečnosti, preparati) su u sekciji „Preparat”.

- **Štitasta žlezda** – The Bethesda System for Reporting Thyroid Cytopathology, 3. izdanje (2023), kategorije I–VI.
- **Serozne tečnosti** (pleuralna, peritonealna, perikardna tečnost, ispirak) – Međunarodni sistem za izveštavanje
  citologije seroznih tečnosti (2020): ND, NFM, AUS, SFM, MAL.
- **Grlić materice** i **anus** – Betezda sistem (2014).
- **Urin** – Pariski sistem (2022). **Pljuvačne žlezde** – Milanski sistem (2023).
- **Dojka** – Jokohama sistem (2020). **Limfni čvor, slezina i timus** – SZO (2024).
- **Pluća** i **pankreas i žučni putevi** – SZO (2022). **Meka tkiva** – SZO (2026).
- **Druge tečnosti i likvor** – opšti šablon sa pet kategorija.

U CAP protokolima jajnika/jajovoda/peritoneuma, materice i sarkoma materice dugme **„Preuzmi iz citologije”** pored
pitanja o peritonealnoj tečnosti uzima rezultat citološkog nalaza seroznih tečnosti istog pacijenta kao predlog;
polje se menja tek kada ga patolog prihvati.

Punkcija dojke (FNA) sa uputnice centra za snimanje povezuje se samo sa šablonom **Citologija dojke**; „Otvori
slučaj po uputnici” odmah bira taj šablon. Slučaj koji je ranije povezan sa drugim šablonom ostaje kako jeste.

**Korelacija citologija – histologija.** Pri potpisu histološkog slučaja BRPIS nudi potpisane citološke nalaze istog
pacijenta (samo po ID-u pacijenta) i istog organa, potpisane najviše 12 meseci pre otvaranja slučaja (spisak organa:
`sinoptik/data/cyto_histo.json`; serozne i druge tečnosti se ne uparuju same). Patolog bira Saglasno, Manja razlika,
Veća razlika ili Nije uporedivo (razlog je obavezan za razlike); ništa nije unapred izabrano. „Kasnije” potpisuje bez
ocene i par ostaje „Čeka”, a ocenjuje se pri sledećem potpisu ili dugmetom „Oceni korelaciju…” na slučaju. Red sa
ocenom se vidi na oba slučaja, ne štampa se. Administrator: Podešavanja → „Citologija – histologija…” (spisak i
Excel).

Nalaz **ne sadrži rizik maligniteta ni MKB-10 šifre** (odluka 2. decembra 2026). Vrednosti postoje u programu i
administrator može da ih uključi za sve računare (dve zajedničke postavke, podrazumevano isključene:
`cyto_print_rom` – rizik maligniteta i preporuka, `cyto_suggest_icd10` – sekcija „Šifre (MKB-10)”);
drugi računari vide promenu pri sledećem pokretanju.

## ICCR setovi podataka

Kartica **ICCR** (desno) prikazuje odgovarajući set podataka Međunarodne saradnje za izveštavanje o raku (ICCR,
najnovije izdanje, sa vezom na iccr-cancer.org) i za svaki njegov osnovni (core) i dodatni element: ✓ popunjeno,
○ nije popunjeno, ＋ zabeleženo u dodatku (biomarkeri), – CAP protokol nema pitanje za taj element (po potrebi ga
navesti u komentaru). Osnovni elementi koji nisu popunjeni su na vrhu; klik vodi na pitanje. Naslov kartice
pokazuje koliko je osnovnih elemenata popunjeno (npr. ICCR 15/19). CAP ostaje standard izveštaja – ICCR je pregled.

- 69 protokola je povezano sa 67 objavljenih ICCR setova; 86% osnovnih ICCR elemenata ima odgovarajuće pitanje.
- Pregled po protokolima i spisak osnovnih ICCR elemenata koje CAP protokoli ne beleže: `docs/ICCR_mapiranje.md`.
- Mapiranje se pravi skriptama u `tools/iccr/` (preuzimanje i čitanje setova, pravila poklapanja, izveštaj).

## Pretraga slučajeva

**Pretraga** na traci alata (Ctrl+F, samo administrator) otvara poseban prozor koji može ostati otvoren uz glavni.

- **Tekst**: broj slučaja (`1234/26` ili samo `1234`), ID pacijenta ili bilo koja reč iz izveštaja.
  Dijakritici nisu bitni, a početak reči je dovoljan („adeno” nalazi „adenokarcinom”).
- **Uslovi po varijablama**: varijabla · operator · vrednost, spojeni sa I ili ILI. Varijabla je ista
  u svim protokolima (npr. „Limfna i/ili vaskularna invazija” u 67 protokola), pa jedan uslov pretražuje
  sve vrste tumora. Za kategorijske varijable ponuđene su vrednosti koje postoje u bazi, sa brojem slučajeva.
  Dužine se porede u mm.
- **Filteri**: protokol, status, patolog koji je potpisao, period.
- **Rezultati**: tabela sa kolonama za tražene varijable (može se dodati još kolona). Dvoklik otvara slučaj.
- **Izvoz** u Excel ili CSV. Opcija „Zameni ID pacijenta šifrom” (podrazumevano uključena) upisuje
  P0001, P0002 … umesto ID-ja; isti pacijent dobija istu šifru u okviru jednog izvoza, a veza se ne čuva.

## Baza slučajeva i rečnik varijabli

Baza je SQLite fajl `%APPDATA%\IOV\Sinoptik\sinoptik.db` (šema verzije 7 od v0.34, 8 od v0.38):
- `cases` – slučaj sa kompletnim odgovorima (JSON, tačan zapis) i tekstom izveštaja; `audit` – istorija.
  Ko vidi slučaj određuju kolone `created_by`, `prepared_by`, `finalized_by` i `assigned_to` (patolog kome je
  slučaj dodeljen).
- `case_values` – svaki odgovor kao poseban, indeksiran red: varijabla, originalno pitanje, kod opcije, tekst kako je
  odštampan i broj u jednoj jedinici (dužine uvek u mm). Gradi se iz JSON-a u istoj transakciji kao svako čuvanje.
- `variables` i `variable_map` – rečnik: isto ili vrlo slično pitanje je ista varijabla u svakom protokolu
  (npr. `lvi`, `pt`, `tumor_size`, `ln_positive`), bez obzira gde se nalazi u protokolu.
- `report_fts` – pretraga celog teksta izveštaja bez obzira na dijakritike („zeludac” nalazi „želudac”,
  „adeno” nalazi „adenokarcinom”).
- `case_wide` – pogled sa 50 najčešćih varijabli kao kolonama (jedan red po slučaju) za Excel, SPSS ili R.
- `lab_services`, `lab_antibodies`, `lab_orders`, `lab_order_antibodies`, `lab_log` – evidencija laboratorije
  (od v0.34): analize koje laboratorije nude, spisak antitela, narudžbenice (svaka sa svojom kopijom PH broja,
  ID-ja pacijenta, organa i patologa), antitela svake narudžbenice i dnevnik promena. Od v0.38 uz antitelo
  stoje klon, proizvođač, lot i rok trajanja, a uz antitelo završene narudžbenice klon i lot kojim je urađeno;
  uz narudžbenicu slanje u spoljnu laboratoriju, rezultat i njegova ispravka, a u `lab_sendout_lists` spiskovi
  odredišta i traženih analiza. Imunohistohemija i odeljak spoljnih laboratorija čuvaju se uz odgovore
  slučaja (JSON, ključevi `_ihc` i `_sendouts`). Od v0.49 linija antitela nosi i kvačicu „Na bojenju”
  (`staining_by`, `staining_name`, `staining_at`).
- `ihc_results`, `ihc_result_log` (od v0.49, šema 12): rezultat, procenat, intenzitet i napomena za svaku liniju
  antitela narudžbenice (`lab_order_antibodies`), i svaka promena sa korisnikom i vremenom.

Pre nadogradnje šeme pravi se automatska kopija baze (npr. `sinoptik_pre-v8_<datum>.db`) u istoj fascikli.

Rečnik za pregled: `python tools/export_dictionary.py recnik.csv` (otvara se u Excelu). Ispravke se upisuju u
`variable_overrides.json` u istoj fascikli kao baza, npr. `{"breast_dcis:tumor_size": "dcis_size"}`; posle
izmene: `python tools/export_dictionary.py --reindex <putanja do sinoptik.db>`.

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
- opcija sa `"retired": true` se više ne nudi za nov odgovor (povučena opcija); slučaj koji je već ima zadržava je,
  vidi je u obrascu i štampa kao ranije, a pretraga i izvoz je i dalje poznaju. `id` povučene opcije se nikad ne briše.
- `show_if`: `{"item","in"}`, `{"item","not_in"}`, `{"item","answered"}`, `{"all":[...]}`, `{"any":[...]}`, `{"not":...}`
- `suggest`: ime funkcije iz `calculators.py`; `code` na opciji koristi se u pTNM zbiru

### Konvertovani CAP protokoli

Protokoli `protocols/cap_*.json` generišu se alatom u `tools/capconv/`:

```
python tools/capconv/convert.py <folder sa CAP .docx> tools/capconv/en
python tools/capconv/build.py protocols
```

Prevod je u `tools/capconv/prevod_sr.tsv` (engleski izraz ⇥ srpski prevod, jedan po redu). Ispravka
termina: izmeniti desnu kolonu i ponovo pokrenuti `build.py` – ispravka važi u svim protokolima gde se izraz javlja.
Naziv, oblast i tip (resekcija/biopsija/biomarkeri) protokola podešavaju se u tabeli `META` u `build.py`.

## Ograničenja

- Jedan „Tumor Characteristics” blok po slučaju (CAP dozvoljava ponavljanje za multifokalne tumore različitih karakteristika – za sada u komentar).
- HL7 poruka je generička (OBX po elementu); mapiranje na kodove vašeg LIS-a i CAP eCC/SDC identifikatore treba dogovoriti sa IT službom.
  Najviše provere traže biomarker i hematološki šabloni (najsloženija struktura).
- Kalkulatori pokrivaju najčešće kriterijume; gde CAP/AJCC definicija zavisi od podataka kojih nema u obrascu
  (npr. pluća – pleura i bronh, pankreas – krvni sudovi), predlog to navodi i treba ga proveriti.
