# Promene (patch notes)

Sve verzije se objavljuju na grani `main`. Veće (major) verzije dobijaju i sopstvenu granu
`release/vX.Y` (npr. `release/v0.5`) koja pokazuje tačno na tu verziju. Novu granu od određene verzije:

```
git fetch origin
git switch -c moja-grana origin/release/v0.5
```

## v0.159.1 — Samo slovo C ispred PH broja; proba vraćanja rezervne kopije uz svaku verziju (2026-12-24)

Nema nove šeme baze.

**Samo slovo C ispred PH broja**
- Ispred PH broja sme da stoji samo slovo C (veliko ili malo, npr. C-1234/26, C1234/26, c 1234-26), ili nijedno
  slovo. Isto važi i kada skener kuca preko srpske latinične ili ćirilične tastature.
- Svako drugo slovo ispred broja (npr. AB-1234/26) odbija se porukom „… nije broj slučaja (PH) …” u polju
  „Broj slučaja”, u polju „Skeniraj ili upiši broj”, u praćenju uzoraka, arhivi, tabli Skener, nalepnicama,
  dodeli fotografija i preparata, spoljašnjem materijalu i papirnoj uputnici; takav broj nikada ne otvara slučaj.
- Slučaj sačuvan ranije sa drugim slovima i dalje se otvara iz liste i pretrage, prikazuje fotografije i
  preparate po svom broju (i uz povezani redovni slučaj, ako je ex tempore) i čuva se pod svojim brojem.
- Dozvoljena slova su na jednom mestu u programu, pa se lako menjaju.

**Diktiranje: oslobađanje memorije na niti prozora**
- Kada se model za diktiranje izbaci iz memorije (posle neaktivnosti ili između dva modela u „Poređenju modela”),
  memoriju sada čisti nit prozora, a ne pozadinska nit; time se izbegava gašenje programa bez traga (GC1).

**Provere na GitHub-u (R10, GC1)**
- Uz svaku verziju se, na Linux-u i na Windows-u, pre pravljenja zip-a izvodi proba vraćanja rezervne kopije sa
  izmišljenim podacima: noćna kopija šifrovane baze vraća se na „praznom računaru” samo datotekom i kodom za
  oporavak i poredi sa originalom red po red; proverava se i da pogrešan kod, oštećena baza i presečena datoteka
  daju tačnu poruku.
- Zamrznuta kopija koju je napravila verzija 0.42.1 mora da se vrati i nadogradi, i programom iz samog zip-a, pre
  nego što se zip objavi.
- Testovi skupljaju memoriju samo na glavnoj niti, kao i program (uzrok jednog pada testova 23. decembra).

## v0.159.0 — Pred pilot, grupa 7: rezervna kopija tokom rada, isti broj sa dva računara, brzina na sporoj mreži (2026-12-24)

Sedma grupa ispravki, iz dve probe pred pilot verzije 0.157.0: proba vraćanja rezervne kopije
(`pred-pilot/restore-proba/izvestaj.md`, R1–R9) i proba deset računara na jednoj bazi
(`pred-pilot/stres-test/izvestaj.md`, F1–F6 i manja zapažanja). Nema nove šeme baze.

**Rezervna kopija tokom rada ne smeta kolegama i ne odbacuje se (R1–R9, F1–F3)**
- Kopija u 02:00 je glavna kopija i pravi se kao i do sada, odjednom (tada niko ne radi). Svaka kopija tokom dana
  (prvo pokretanje na serveru kada noćna nije uspela, zatvaranje programa, „Napravi kopiju sada”, pre vraćanja i
  pre uvoza) kopira bazu u malim koracima sa kratkom pauzom posle svakog, pa ničije čuvanje, potpis ni korak u
  laboratoriji ne čeka na nju. Kopija tokom dana se nikad ne prebacuje na kopiranje odjednom.
- Kopija se proverava sama za sebe (provera integriteta, provera svake šifrovane stranice i broj slučajeva u samoj
  kopiji), pa se kopija napravljena dok kolega čuva slučaj više ne odbacuje kao „nije ispravna”.
- Ako kolege sve vreme čuvaju promene, dnevna kopija posle 10 minuta odustaje (pri zatvaranju programa posle 2
  minuta). To nije greška: statusna linija piše „Dnevna kopija nije napravljena … jer se radilo u bazi” i datum
  poslednje uspešne kopije. Automatska dnevna kopija pokušava se još jednom posle 60 minuta, najviše dva puta dnevno.
  Crveno i jedno upozorenje administratoru tek kada poslednja uspešna kopija ima više od 24 sata ili kada je uzrok
  pravi kvar.
- „Napravi kopiju sada” radi u pozadini sa trakom napretka; prozor ostaje upotrebljiv. Ako odustane, jasno kaže da
  kopiju treba ponoviti kada manje ljudi radi.
- Noćna kopija koja ne može ni da otvori bazu (npr. na serveru nedostaje `kljuc.bin`) upisuje kratko stanje pored
  baze (bez podataka o pacijentima): statusna linija na svakom računaru je crvena, a administrator dobija upozorenje
  pri sledećem pokretanju.
- Vraćanje kopije: oštećena kopija više se ne prijavljuje kao pogrešan kod za oporavak („Kopija je oštećena … kod za
  oporavak nije problem”) i kod se ne traži ponovo. Posle vraćanja na novom računaru program pita da li folderi za
  kopije iz vraćene baze važe i tu; vraćanje na serveru zadržava folder kopija tog računara. Kopija više ne nosi
  zauzetost „kopiju pravi drugi računar”.
- Nedostupan folder za kopije daje poruku i beleži se kao neuspela kopija, umesto greške programa.
- Prozor „Rezervne kopije” i PILOT.md jasno kažu šta NIJE u kopiji (snimci diktata, modeli diktata, model provere
  organa), gde je i kako se kopira ručno; PILOT.md ispravljen za nedeljni izvoz izveštaja šifrovane baze i dopunjen
  potrebnim mestom na disku za kopije.

**Dva računara u istom trenutku ne dobijaju isti broj (F4, F5, F6)**
- Dva računara u istom trenutku više ne dobijaju isti broj: broj dodatka, broj verzije izmenjenog izveštaja, broj
  pločice istog kalupa i brojevi uputnica (IMG, GIN, NM) biraju se tek kad program drži upis u bazu, a baza sama
  odbija dupli broj.
- Isti novi PH broj (ili raspon koji se preklapa) više ne može da se sačuva dva puta sa dva računara: drugi računar
  dobija uobičajeno pitanje „Broj slučaja … već postoji” i ništa od upisanog se ne gubi.
- Brojevi pločica se dodeljuju pre štampe; obe nalepnice se upisuju u RFZO usluge; ako štampa ne uspe, brojevi se
  vraćaju.
- Ako baza već ima duple brojeve iz ranijih verzija, program se normalno pokreće, podaci se ne menjaju, a
  administrator dobija jedno obaveštenje na Oglasnoj tabli.

**Program brz i na sporoj mreži (SU2, SL2, SL3)**
- Pokretanje programa na deljenoj bazi: kada je baza već podešena za ovu verziju, program pri pokretanju samo jednom
  čita bazu umesto da ponovo izvršava sve skripte (na sporoj mreži 10 računara: oko 2,5 s → 0,25 s); posle nove
  verzije skripte izvršava jedan računar, ostali sačekaju i nastavljaju čim je gotovo.
- Zaključavanje slučaja: ako mreža zastane baš pri zatvaranju slučaja, otključavanje se ponavlja u pozadini (nekoliko
  puta u 2,5 minuta), pa kolege ne vide „otvoren kod …” 3 minuta; slučaj koji je korisnik ponovo otvorio se nikad ne
  otključava. Korisnik ne čeka.
- Manje čitanja preko mreže u pozadini: provera nove verzije na 30 s (šema baze na 60 s), prozor „Podešavanje
  servera” na 15 s bez ponovnog pitanja Windows zadatka, pravopis jednim čitanjem i ništa kada je isključen na
  računaru, „Izvoz za istraživanje” broji tek posle poslednje otkucane cifre datuma, prenos snimaka diktata pri
  prijavi u pozadini, brojač „Praćenje uzoraka” miruje dok baza nije dostupna.

## v0.158.1 — Prenosiva verzija sa ispravkama grupe 6 (2026-12-24)

- Ova verzija donosi sve promene iz v0.158.0 (ispod), čiji zip nije napravljen: završna provera prenosive verzije
  je i dalje očekivala staru vrstu veze sa bazom. Program se ne menja; ispravljena je samo ta provera.

## v0.158.0 — Ispravke iz drugog pregleda celog koda, grupa 6: kodovi uputnica, veza sa bazom, zaključavanje i zatvaranje svih prozora (2026-12-24)

Šesta grupa ispravki, iz drugog pregleda celog koda verzije 0.157.0 (`pregled-koda/pregled-2.md`): RO5a, RC1, ENT1,
BR2S, KZ1, NUM1; RCN1, H1S, GC1, DW1, OP1, EH1; LK1, LK2, UR1, UR1b, SG1, SD2, PW1, C42S, DA2S, C20S, DM1.
Nema nove šeme baze.

**Kod uputnice nikad kao broj slučaja, prijem bez lažnih pogrešnih lozinki (RO5a, RC1, ENT1, BR2S, KZ1, NUM1)**
- Kod sa uputnice ili nalepnice posude (npr. IMG-0042/26) više se nigde ne čita kao broj slučaja: polje „Skeniraj ili
  upiši broj”, praćenje uzoraka, tabla Skenera, arhiva, fotografije, preparati i polje „Broj slučaja” javljaju da je to
  broj uputnice koji se prima u prozoru za prijem uputnica, i ne otvaraju tuđi slučaj sa istim brojem.
- Prijem po uputnici: skeniranje sa Enter-om više se ne računa kao pogrešna lozinka i ne zaključava nalog; „Potvrdi
  prijem” je podrazumevano dugme tek kada je lozinka upisana. Prazna lozinka se nigde u programu ne računa kao pokušaj.
- Enter u pretrazi „Nastavne zbirke” više ne otkriva dijagnozu; „Pretraga” na Enter traži jednom, a ne dvaput.
- Izvoz prijave greške uklanja i brojeve uputnica (IMG-, GIN-, NM-), oblik „PH-160/26” i foldere slučajeva u putanjama
  sa kosom crtom.
- Stari zaključak konzilijuma skraćen na 2.000 znakova ponovo može da se izmeni.
- Polja za brojeve u imidžing obrascima primaju samo obične cifre.

**Veza sa bazom ostaje ista posle kratkog prekida mreže (RCN1, H1S, OP1)**
- Kada mreža ili server zastane, program ponovo otvara vezu sa bazom, a svi prozori (BI-RADS, O-RADS, LI-RADS,
  štitasta žlezda, preparati, otvoreni dijalozi) nastavljaju da čuvaju bez ponovnog pokretanja programa. Izmena koja je
  bila u toku u trenutku prekida nije upisana napola: javlja se „Baza trenutno nije dostupna” i može se sačuvati ponovo.
- Dok server ne odgovara, ili dok se program zaključava, zatvara ili ažurira, spiskovi i table se ne osvežavaju i
  prozor ne zastaje na svakom otkucaju; RADS prozori u statusnoj liniji pišu da se spisak ne osvežava.
- „Pretraga” i prozori koji se nisu otvorili zbog prekida veze otvaraju se normalno kada se baza vrati.

**Stabilnost: Makroskopija, pozadinski poslovi i poruke o greškama (GC1, DW1, EH1)**
- Program sam čisti memoriju u trenucima kada se ne radi, uvek na glavnom prozoru, pa pozadinski poslovi (npr.
  učitavanje pravopisa) više ne mogu da obore program. Ako se program ipak sruši, trag se upisuje u `pad.log` u
  folderu dnevnika programa. Pravopis se zaustavlja pri izlasku iz programa.
- Tehničarev prozor „Makroskopija” sa Table laboratorije je jedan prozor koji se ponovo koristi: zatvoren ne radi ništa
  u pozadini, a ponovo otvoren počinje novi prazan unos. Ako je zatvoren zaključavanjem ili ažuriranjem dok je unos bio
  nesačuvan, unos se čuva i ponovo nudi, nikad se ne gubi.
- Neočekivana greška pri radu korisnika (klik, taster) prikazuje poruku svaki put; greška pozadinskog otkucaja
  prikazuje se jednom, a posle toga u statusnoj liniji.

**Zaključavanje, zatvaranje i ažuriranje obuhvataju sve prozore (LK1, LK2, UR1, UR1b, SG1, SD2, PW1, C42S, DA2S, C20S, DM1)**
- Kada se program zaključa, svi prozori otvoreni iz prozora za izveštavanje (BI-RADS, Ginekologija, Nuklearna
  medicina, Tabla laboratorije, Spoljašnji materijal, Makroskopija, Pretraga) ostaju zaključani i ne mogu se
  koristiti ni zatvoriti; „Zatvori program” ih zatvara sve, bez pitanja, a nesačuvan rad se čuva i vraća pri
  sledećoj prijavi (LK1, LK2).
- Prinudno ažuriranje uvek zatvara stari program kada je novi pokrenut; nijedan prozor više ne zaustavlja
  zatvaranje pitanjem, a svaki nacrt se čuva (UR1).
- Administratoru se nacrt BI-RADS, O-RADS, LI-RADS, ginekološkog i nalaza štitaste žlezde sačuvan pri ažuriranju ili
  zaključavanju vraća u odgovarajućem prozoru; nacrti više ne ističu posle 7 dana, stariji se nude uz napomenu o
  starosti (UR1b).
- HL7 izvoz potpisanog nalaza sadrži tekst kakav je potpisan (SG1).
- „Uvezi lokalnu bazu…” traži lozinku Administratora (SD2); sve osetljive radnje Administratora traže lozinku u istom
  prozoru „Potvrda lozinke”, prazna lozinka se ne računa kao pogrešan pokušaj (PW1).
- Registar hemikalija i EQA više ne prepisuju tuđu izmenu sa drugog računara (C42S); greška u učenju formulacija ne
  sprečava potpisivanje (DA2S); alat za rečnik varijabli ne pravi praznu bazu (C20S); izveštaj uvoza lokalne baze
  navodi i zapis izvoza za istraživanje (DM1).

## v0.157.0 — Ispravke iz pregleda celog koda, grupa 5: broj uputnice u bar kodu, bez imena pacijenata i brojeva slučaja gde ne treba (2026-12-23)

Peta grupa ispravki iz pregleda celog koda verzije 0.152.1 (`pregled-koda/pregled.md`): RO5, C49, C25, BR2, TE3.
Nema nove šeme baze; dve nove kolone se dodaju same pri pokretanju.

**Bar kod na uputnici i nalepnici za posudu nosi broj uputnice (RO5)**
- Na A4 uputnici i na nalepnici za posudu (56 × 30 mm) sve četiri vrste uputnica patologiji (BI-RADS, LI-RADS,
  O-RADS, Nuklearna medicina) bar kod sada nosi broj uputnice (IMG-…, GIN-…, NM-…), a ne ID pacijenta; ID
  pacijenta je odštampan kao tekst (na nalepnici prvi red počinje sa „ID …”). Bar kod se crta i čita kao i do sada
  (jedna logika bar kodova u programu).
- Prijem u laboratoriji: skeniran kod uputnice otvara tačno tu uputnicu, i kada pacijent ima dve otvorene uputnice
  (dve promene biopsirane istog dana). Skener radi i kada je na računaru srpska latinica ili ćirilica.
- Stariji papiri sa kodom pacijenta i dalje rade: skeniran ili upisan ID pacijenta prikazuje njegove uputnice koje
  čekaju prijem, a kada ih je više nijedna nije unapred izabrana – tehničar bira onu čiji broj piše na posudi.
  Uputnica se unapred bira samo kada je na spisku jedna.
- Ko sme da štampa uputnicu i nalepnicu – nepromenjeno.

**Pozajmice blokova i preparata bez imena pacijenta (C49), šta štite nalozi u BRPIS-u (C25)**
- „Zahtev pacijenta”: nema slobodnog upisa primaoca; pozajmica čuva bolnički ID pacijenta tog slučaja (upisuje se
  samo za stari materijal koji nije u BRPIS-u) i obaveznu oznaku „identitet proveren”; revers i dnevnik štampaju
  stalni tekst sa ID-om. Za ostale razloge primalac je ustanova ili zaposleni, uz napomenu da se ne upisuju imena
  pacijenata; stara imena se više ne nude pri kucanju. Stare pozajmice se ne menjaju.
- `docs/PILOT.md` (7a): nalozi, uloge i dnevnik izmena štite samo rad kroz BRPIS; svaki Windows korisnik računara
  sa BRPIS-om može doći do fajla baze, zato Windows naloge na tim računarima treba ograničiti.

**Prijave grešaka, nastavna zbirka i konzilijum (BR2, TE3)**
- Prijave grešaka: uz prijavu se čuva samo vrsta prozora, nikad njegov naslov (u prozoru za izveštavanje to je PH
  broj). Izvoz za programera iz svih tekstova (opis, napomena, poslednji redovi dnevnika, stari nazivi prozora)
  zamenjuje PH brojeve, ID pacijenata i nazive datoteka koji ih nose oznakom [uklonjeno]; prozor izvoza kaže šta
  tekstualne datoteke sadrže. Sačuvane prijave se ne menjaju (BR2).
- Nastavna zbirka: „Otvori u SlideViewer-u” vide samo onaj ko je dodao slučaj i administrator, jer SlideViewer
  prikazuje nalepnicu sa brojem slučaja; ostali vide sken tkiva u BRPIS-u i objašnjenje. „Sakrij dijagnozu” krije i
  organski sistem i oznake. Tekst unosa se prikazuje kao običan tekst (TE3).
- Konzilijum: predugo pitanje ili zaključak se ne skraćuje bez reči – brojač znakova i poruka, tekst ostaje. Ako je
  kolega u međuvremenu sačuvao zaključak, drugi dobija poruku i sveži tekst umesto da ga prepiše. Datum sastanka se
  ne učitava posle svake otkucane cifre; naziv konzilijuma za štampu i PDF uzima se iz podataka (TE3).

## v0.156.1 — GitHub provere: testovi na istim paketima kao zip, ponovljiv zip, zaštita Release-a (2026-12-23)

Ispravke CI1, CI3, TS1 i BP1 iz pregleda celog koda (`pregled-koda/pregled.md`); menja se samo način testiranja i
pravljenja zip-a, ne program.

- **Isti paketi u testovima i u zip-u (CI1).** Novi `tools/portable/requirements-lock.txt` je pun spisak paketa zip-a
  i njihovih zavisnosti, svaki sa tačnom verzijom i kontrolnim zbirom SHA-256. Iz njega instaliraju testovi na
  Linux-u i Windows-u (do sada su testovi imali najnovije verzije i pun PySide6, a zip zakucane i PySide6-Essentials);
  `tools/ci/check_lock.py` proverava da su posle alata za testove verzije i dalje iste. Testovi rade na istom
  Python-u kao zip (3.14.11). `requirements.txt` za razvoj na računaru upućuje na isti spisak.
- **Qt u zip-u: 6.12.0 → 6.12.1 (PySide6-Essentials).** Testovi su od 6. decembra radili na 6.12.1, a zip je
  nosio 6.12.0, koji nije bio testiran; na 6.12.0 jedan Windows test je jednom pao (pad u niti učitavanja rečnika
  pravopisa). Sada zip i testovi imaju isti, proveren Qt.
- **Ponovljiv zip (BP1).** Paketi se u zip instaliraju sa `pip --require-hashes`; embeddable Python, model
  `eng.traineddata` i licenca Tesseract-a su zakucani na verziju i kontrolni zbir (zamenjeno preuzimanje zaustavlja
  build); Tesseract je zakucane verzije (Chocolatey 5.5.3.20260724).
- **Zaštita Release-a i najmanja prava (CI3).** Ako Release te verzije već postoji sa drugog commit-a (verzija nije
  podignuta), zip se ne prepisuje i provera pada. Samo posao koji pravi Release sme da piše; akcije su zakucane na
  commit. Linux proverava da je svaki prikupljeni test pokrenut tačno jednom (ranije samo „bar 97 testova”).
  Provera zip-a sada proverava svaki fajl koji build stavlja u zip i bazu kao na serveru: šifrovanu bazu slučajeva,
  nalog table „Skener” i otvaranje samo za čitanje (i kroz mrežnu putanju `\\localhost\X$`, gde je ima).
- **Testovi ne diraju podešavanja računara (TS1).** Svaki test ima svoje `%APPDATA%`, `%LOCALAPPDATA%`,
  `%PROGRAMDATA%` i podešavanja programa (QSettings, na Windows-u inače u registru), u privremenom folderu.
- **Čišćenje posle testa.** Pozivi koje prozor testa zakaže „odmah posle” (`QTimer.singleShot(0, …)`, npr.
  brojač rotacije reagenasa novog glavnog prozora) izvršavaju se u čišćenju posle tog testa, dok prozor još postoji,
  a ne u nekom kasnijem testu. Novi raspored testova po delovima na Windows-u je otkrio da su ranije, posle fajla
  koji odmah briše sve prozore, padali na već obrisanoj akciji („QAction already deleted”).

## v0.156.0 — Ispravke iz pregleda celog koda, grupa 4: spiskovi koji rastu sa istorijom, prozori koji se ne zamrzavaju, izgled i uputnice (2026-12-23)

Četvrta (poslednja) grupa ispravki iz pregleda celog koda verzije 0.152.1 (`pregled-koda/pregled.md`). Nema nove šeme
baze; nove tabele, kolone, indeksi i okidači prave se sami pri pokretanju.

**Spiskovi i listovi koji su rasli sa istorijom**
- „Praćenje uzoraka”: „Nije viđeno” se računa iz poslednjih skeniranja (ne iz cele istorije); laborant ili
  administrator može stavku označiti „Provereno…” uz kratku napomenu (ime i vreme se beleže, stavka se vraća na listu
  tek posle novog skeniranja); brojač na tabli se preračunava samo kad se nešto promeni (TR1).
- RFZO list jednog dana ili perioda čita samo slučajeve tog perioda; isti sadržaj kao ranije (RF3).
- Ponavljanje IHC serija, potrošnja antitela, zalihe, hemikalije, neusaglašenosti i rotacija reagenasa čitaju samo
  potreban period (C46).
- „Stope pozitivnosti” posle promene ponovo čitaju samo promenjene potpisane slučajeve; broj slučajeva u „Izvozu za
  istraživanje” se broji po indeksu perioda (PO1).
- Lokalni indeks preparata: sačuvani tekstovi nalepnica se obrađuju jednom po verziji programa, posle toga samo
  promenjeni preparati; otvaranje i preuzimanje objavljenog indeksa više ne traju sekundama (C51).
- „Pretraga” radi za bilo koliko pronađenih slučajeva (ranije greška posle oko 32.000) (C4).

**Prozori koji se ne zamrzavaju kada baza nije dostupna**
- Kada server baze nije dostupan, prozor za izveštavanje se više ne zamrzava iznova: program to primeti za najviše
  jednu sekundu, u statusnoj liniji piše „Baza trenutno nije dostupna” i sam proverava vezu (posle 5, 10, 20, 40,
  pa na svakih 60 sekundi). Upisani tekst ostaje na ekranu; sačuvajte kada se veza vrati.
- Registri laboratorije (neusaglašenosti, arhiva, praćenje uzoraka, zalihe, RFZO, EQA, hemikalije, temperature,
  rotacija reagenasa, lotovi, potrošnja antitela, stope pozitivnosti, istraživanje, korelacija, raniji nalazi,
  pretraga, saglasnost ET, registar, štampači laboratorije i ostali) kada baza nakratko nije dostupna pokazuju
  jednu poruku „Baza trenutno nije dostupna”, a ne „Neočekivana greška”.
- Tabla laboratorije: greška u programu se više ne prikazuje kao „baza nije dostupna”; tabla tada ima stalnu
  liniju „Tabla se ne osvežava zbog greške u programu”, a greška se upisuje u dnevnik.
- Spoljašnji materijal: zauzeta baza se više ne skriva (oznaka Hitno i prijem na kartici se ne gube tiho); novu
  ustanovu na spisak dodaje administrator, a prijem samo ukucani naziv.
- Pretrage u zalihama, arhivi, tabli, EQA, hemikalijama, nastavnoj zbirci i datumi u knjizi rada čitaju bazu kada
  se kucanje zaustavi (300 ms), a ne na svaki taster; Enter traži odmah.
- Prozori za snimanje (dojka, O-RADS, LI-RADS, Nuklearna medicina) čitaju imena korisnika jednom u minuti, a ne
  na svaki taster; LI-RADS tekst više ne skače na vrh pri kucanju.
- Nastavna zbirka: velika slika se učitava u pozadini; sličice ranije otvorenog slučaja se ne učitavaju dalje.
- Indeksi fotografija i preparata: dok baza nije dostupna, provera na 15 sekundi ne dira deljeni folder; novi
  indeks koji nije mogao da se stavi na mesto pokušava se ponovo umesto da indeks ostane zatvoren do ponovnog
  pokretanja.

**Izgled i uputnice**
- Izgled: promena izgleda više ne izaziva grešku za već zatvorene dijagrame (štitna žlezda, materica, jetra,
  jajnici); tamni izgled ima iste, jasnije ivice polja (kontrast 3,3:1) i kada se na njega pređe posle svetle prijave.
- Uputnice patologiji (BI-RADS, O-RADS, LI-RADS, Nuklearna medicina): jedan zajednički prozor za uputnicu i za
  prijem; „Dnevnik uputnice” i oznaka Hitno u sva četiri; uputnicu i nalepnicu za posudu štampa samo nivo koji piše tu
  uputnicu i administrator (rezident i patolog koji je samo čita ne štampaju).
- Polja za veličinu (mm) u BI-RADS, TI-RADS, O-RADS i LI-RADS izveštajima primaju samo broj veći od 0 (najviše
  999 mm); „nan”, „inf”, nula i negativan broj se odbijaju pri unosu i navode u spisku „Nedostaje”.
- Dijagram dojke: intramamarni limfni čvor sa položajem na satu crta se na tom položaju.
- Sitne ispravke: liste lotova, rotacije reagenasa i dijagnostike ne padaju na nepoznat status; upozorenje lota
  zavisi od statusa, a ne od teksta.

## v0.155.0 — Ispravke iz pregleda celog koda, grupa 3: bezbedno ažuriranje, izvozi u Excel, čuvanje uputnica i izveštaja (2026-12-23)

Treća grupa ispravki iz pregleda celog koda verzije 0.152.1 (`pregled-koda/pregled.md`). Nema nove šeme baze; nove
tabele (zapisi objavljenih verzija) i jedinstveni indeks izdavanja arhive prave se sami pri pokretanju.

**Važno pri prelasku:** verziju 0.155.0 jednom ručno raspakujte na računaru sa bazom i na jačem računaru (PILOT.md,
odeljak 3b), pa Administrator ponovo objavi verziju („Objavi verziju…”): računari sa 0.155.0 instaliraju samo
verziju zabeleženu u bazi.

**Bezbedno ažuriranje i preuzimanja**
- Računar instalira samo verziju čiju je kontrolnu sumu Administrator zabeležio u bazi slučajeva pri objavi („Objavi
  verziju…”, „Vrati prethodnu verziju”); zamenjen zip ili `objava.json` u folderu za ažuriranje se ne instalira (C29).
- Noćni zadaci rade samo iz foldera programa koji menjaju administratori: `server_task.bat` i obe „Zakazi obuku…”
  skripte proveravaju dozvole i odbijaju sa porukom ako obični korisnici mogu da menjaju folder; „Provera i
  dijagnostika” ima red „Dozvole foldera programa”; PILOT.md, odeljak 3b: program na računaru sa bazom i jačem računaru
  ide u `C:\Program Files\BRPIS` (ST1).
- Na zaštićenom folderu programa novu verziju instalira noćni zadatak ili Administrator; ostali rade u trenutnoj
  verziji, bez poruke o grešci i bez prinudnog restarta u krug.
- Duga prva instalacija se više ne smatra prekinutom posle 15 minuta (C30).
- Provera mreže više ne proglašava server „OMEGA” ili sličan za sinhronizovani folder (C31).
- Preuzimanje modela, llama.cpp i paketa za obuku: tačno određene verzije, provera SHA-256 posle preuzimanja,
  pogrešna datoteka se briše; pored modela `IZVOR.txt` (DL1, DL2, PT1). Paketi za obuku nikad ne menjaju pakete
  prenosive verzije.

**Izvozi u Excel i dokumenti**
- Svi izvozi u Excel pišu se preko jednog zajedničkog pisača ćelija: znak koji Excel ne prihvata (npr. prelom reda
  iz Worda ili razdvajač iz skeniranog koda) više ne ruši izvoz – ni kod knjiga u koje se samo dopisuje (Saopštenja,
  verifikacija lotova …), koje se sada ponovo izvoze sa svim redovima (C64).
- Tekst koji počinje znakom „=” u izvozu ostaje tekst, nikad formula; u CSV-u takav tekst dobija apostrof (C40).
- ID pacijenta, PH broj, lot i druge šifre ostaju tekst sa svim početnim nulama i ciframa; brojevi postaju brojevi
  samo u kolonama brojnih promenljivih Pretrage (C39).
- Izvoz za istraživanje više ne usporava sa kvadratom broja redova (C41).
- Neuspeo izvoz kaže da datoteka nije sačuvana i zašto, umesto opšte poruke o grešci; datoteka se piše cela ili
  nikako.
- Poruka za Registar za rak nosi i imunohistohemiju, rezultate spoljnih laboratorija i ex tempore nalaz (C37).
- Izvoz za registar: datoteka i oznaka „poslato” upisuju se zajedno ili nijedno – slučajevi se ne šalju dvaput, a
  ni ne preskaču (RG1).
- Dokumenti EQA kola i bezbednosni listovi hemikalija mogu biti samo PDF, DOCX, XLSX, PNG, JPG, TIFF ili TXT; druge
  datoteke (npr. „.exe”, „.bat”) se odbijaju uz poruku. Dokument se otvara samo ako mu sadržaj odgovara vrsti, a
  privremene kopije se brišu pri zatvaranju programa (E1).

**Uputnice i izveštaji centara se čuvaju bezbedno**
- Prijem uzorka po uputnici (BI-RADS, Nuklearna medicina, O-RADS, LI-RADS) upisuje se odjednom: prijem, veza sa
  brojem slučaja i kartica za Citologiju ili sve ili ništa; greška baze se javlja porukom, ništa nije upisano (RO3).
- „Poništi prijem” uklanja i vezu sa brojem slučaja i karticu koja još čeka u „Primljeno”; ako je citologija već
  preuzela uzorak, prijem se ne poništava. Uputnica se ne poništava ako je laboratorija u istom trenutku primila
  uzorak (ORD1).
- Nacrt izveštaja i uputnica sačuvani u istom trenutku na drugom računaru više se ne prepisuju bez upozorenja; prozor
  uputnice nudi „Učitaj noviju verziju” (C42).
- Potpis BI-RADS izveštaja ili se upiše i zabeleži, ili se ne desi ništa; ponovno otvaranje potpisanog izveštaja na dva
  računara beleži se jednom (C43).
- Kratak rezultat na uputnici (LI-RADS, O-RADS) pokazuje dijagnozu samo potpisanog nalaza; dok se nalaz menja piše
  „izveštaj se menja – dijagnoza će biti prikazana po potpisivanju” (C45).

**RFZO, arhiva, uvoz baze, makroskopski opis**
- „Uneto u BIRPIS” beleži tačno šifre koje je tehničar video ili nalepio; šifra dodata u međuvremenu na drugom
  računaru pojavljuje se u „Ispravke” (RF1).
- Isti kalup ili pločica ne može biti izdat dvaput u isto vreme; povraćaj skeniranjem zatvara sve otvorene stavke
  (ARCH1).
- Uvoz lokalne baze: slučaj sa greškom se prijavljuje i uvoz se nastavlja; veze ex tempore se prave i pri sledećem
  uvozu (C26).
- Zajednički makroskopski opis promenjen u povezanom slučaju preuzima se u otvoren slučaj sam, uz poruku, ako ga
  korisnik nije menjao; ako jeste, ostaje obaveštenje i poruka o sukobu (C5).

## v0.154.0 — Ispravke iz pregleda celog koda, grupa 2: potpisan nalaz, brojevi slučajeva, diktat i nesačuvani nacrti (2026-12-23)

Druga grupa ispravki iz pregleda celog koda verzije 0.152.1 (`pregled-koda/pregled.md`). Nema nove šeme baze; nova
tabela `label_reprints` pravi se sama pri prvoj ponovnoj štampi.

**Potpisan nalaz ostaje kako je potpisan**
- Potpisan nalaz se uvek prikazuje, kopira i izvozi tačno onako kako je potpisan; ne računa se ponovo iz šablona (C38).
- Odbijena „Finalizuj” ne ostavlja liniju potpisa; nepotpisan nalaz kopiran iz prozora počinje oznakom „NACRT” (C60).
- Administrator: novi meni „Citologija – rizik maligniteta i MKB-10…”; oba su isključena dok ih ne uključi, a važe samo
  za nalaze potpisane posle toga (CY1).
- Zapisi uz potpis (vremena fiksacije, saglasnost ex tempore, raniji nalazi, vrsta izmene, citologija–histologija,
  drugi patolog) čuvaju se zajedno sa potpisom ili se ne čuvaju uopšte (SO1); greška u savetodavnoj proveri više ne
  zaustavlja potpisivanje, a obavezna provera koja ne može da se uradi kaže to jasno (SC1).
- Za vreme pitanja pred potpis i unosa lozinke prozor se ne osvežava sam; vremena fiksacije čitaju se ponovo neposredno
  pre potpisa (C63, C65, L3).
- Promena faze ex tempore nije više „izmena slučaja”; zajednički makroskopski opis sa drugog računara preuzima se sam
  kada korisnik svoj makroskopski deo nije menjao (L4).
- Sačuvan LI-RADS / O-RADS obrazac pokazuje potpisanu kategoriju, uz malu napomenu ako bi današnja bila drugačija (OW5).
- „Učitaj sačuvanu verziju” pita pre odbacivanja nesačuvanog teksta i kopira ga u clipboard; slučaj obrisan na drugom
  računaru ostaje samo za čitanje (L5).
- „Sačuvaj” i „Finalizuj” čekaju dok diktat snima ili prepisuje; tiho čuvanje sa zaključanog ekrana ne postavlja
  pitanja i zaustavlja diktat koji je u toku (C62).

**Brojevi slučajeva, nalepnice i preparati**
- Kod na fotografiji makroskopije razvrstava fotografiju samo ako ga je odštampao BRPIS (oblik 1234/26 ili
  nalepnica kalupa/pločice) i ako taj slučaj postoji; bar-kodovi klinika, lotovi i datumi isteka se više ne čitaju
  kao broj slučaja, a kod nepostojećeg slučaja ide u „Predlozi” sa napomenom.
- Broj slučaja upisan ili skeniran pri dodeli preparata (Skener, Preparati), fotografija i pri štampi nalepnica
  mora da pripada postojećem slučaju; prikazuje se kako je broj shvaćen („Razumljeno kao slučaj: …”) pre dodele.
- Skener: narudžbenica se zatvara tek kada je preparat zaista dodeljen.
- Brojevi pločica jednog kalupa nastavljaju se od poslednje odštampane pločice iz ranijih štampi; nova opcija
  „Ponovna štampa…” ponavlja isti broj i beleži se kao ponovna štampa (ne računa se u RFZO).
- „MOŽDA pripada slučaju” nudi samo nerazvrstane preparate sa nesigurnim čitanjem tog broja, nikad preparate
  susednih slučajeva.
- Nuklearna medicina: na šemi je označen čvor uputnice povezane sa otvorenim slučajem.
- Makroskopija: vreme neaktivnosti tačno i posle više od 25 dana rada Windows-a.
- Pretraga: redovi i otvoreni slučajevi ostaju upareni i kad je nađeni slučaj u međuvremenu obrisan.
- „Predlozi” fotografija: spisak koji nije mogao da se pročita to i kaže (crveno), a „Nastavi” ostaje isključeno.

**Diktat i nesačuvani nacrti**
- Naučene ispravke diktata više nikad ne menjaju reči strane i smera (levi/desni, gornji/donji, prednji/zadnji),
  negacije i potvrde (nije/jeste, ne/da, bez/sa, negativan/pozitivan), brojeve, jedinice, gradus ni stadijum; takve
  stare ispravke se zanemaruju.
- Dugme „✎ Ispravke” na traci diktata pokazuje koje su naučene ispravke primenjene na diktat i vraća svaku pojedinačno.
- Diktat koji još snima kad se obrazac zatvori ili slučaj napusti se zaustavlja i mikrofon oslobađa; jedan diktat traje
  najviše 10 minuta.
- Snimak diktata koji se ne iskoristi za obuku briše se posle 30 dana; obaveštenje to kaže tačno tako.
- Greška u učenju diktata više ne može da spreči potpisivanje; jedan nečitljiv snimak više ne zaustavlja obuku; dva
  korisnika sa sličnim imenima više ne dele fasciklu modela; program ne pokušava da pristupi internetu za modele.
- Prozori imidžinga, O-RADS, LI-RADS, Ginekologije i štitaste žlezde više ne gube nesačuvan nalaz pri prinudnom
  ažuriranju, zatvaranju sa zaključanog ekrana ili promeni naloga: nacrt se čuva i nudi pri sledećem pokretanju.
- Čuvanje na drugom računaru više ne vraća na početak kartice „Pacijent” i „Radiologija”: izabrani nalaz i mesto
  čitanja ostaju.
- Ranija verzija patološkog nalaza u centru za imidžing ostaje prikazana posle osvežavanja; „Trenutna verzija” vraća
  na važeću.
- Administratorov započet odgovor na prijavu greške ostaje kad neko prijavi novu grešku.

## v0.153.0 — Ispravke iz pregleda celog koda, grupa 1: zajednička šifrovana baza, pozadinski poslovi, prijava i zaključavanje (2026-12-22)

Prva grupa ispravki iz pregleda celog koda verzije 0.152.1 (`pregled-koda/pregled.md`): ono što mora biti ispravljeno
pre probnog rada sa zajedničkom šifrovanom bazom na serveru. Potpisani nalazi se ne menjaju; nema nove šeme baze.

**Zajednička šifrovana baza na serveru**
- Baza radi i preko mrežne putanje oblika `\\SERVER\Folder` i preko mapiranog slova diska: premeštanje baze u deljeni
  folder, povezivanje novog računara kodom za oporavak i „Uvezi lokalnu bazu” više ne padaju na proveri. Isto važi za
  folder čije ime ima #, % ili slova š, đ, č, ć, ž, i za indeks fotografija objavljen na mreži (provera organa) (C1, C1b).
- Tabla „Skener” radi na šifrovanoj bazi (C50).
- Brojanje fragmenata počinje i na šifrovanoj bazi; tabela se pravi pri pokretanju, a razlog zastoja upisuje se jednom
  u dnevnik programa (C58).
- Jedna zajednička definicija „greške baze” za oba drajvera: dodela broja uputnice kada dva računara rade u istom
  trenutku i pozadinski poslovi koji čekaju bazu sada rade i sa šifrovanom bazom (C33).
- Kolone i početni spiskovi koji se dodaju pri svakom pokretanju više ne smetaju kada se svi računari pokrenu u istoj
  sekundi posle prinudnog ažuriranja (C3).
- Pogrešna ili promenjena putanja baze više ne pravi novu praznu bazu: program javlja „Baza slučajeva nije pronađena”;
  noćna kopija i indeksiranje bez prozora tada beleže grešku (C20).
- Neuspelo premeštanje ili šifrovanje baze više ne ostavlja čitljivu kopiju pored baze; privremeni fajlovi stariji od
  jednog dana brišu se pri pokretanju (C6).

**Pozadinski poslovi**
- Greška u pozadinskom poslu (čitanje nalepnica, sličice preparata, fotografije slučaja) više ne može da zatvori
  program: beleži se u sinoptik.log, a poruka se pokazuje iz prozora, jedna po jedna, i ista greška samo jednom (C61, C8).
- Jedan oštećen ili još nedovršen preparat više ne zaustavlja indeksiranje preparata ni objavljivanje indeksa:
  preskače se, beleži i navodi; u prozoru Fotografije/Sken „Prikaži” daje spisak takvih preparata sa razlogom (C53).
- Nečitljiva slika nalepnice više ne blokira red trećeg čitanja (GLM-OCR); prekinuta veza ili neispravan odgovor
  modela se beleže, a čitanje ide dalje (C55).
- Noćna rezervna kopija, indeksiranje bez prozora i obuke beleže svaku neočekivanu grešku u sinoptik.log (C7).
- Nedeljni izvoz izveštaja više ne može da zaustavi rezervnu kopiju šifrovane baze (C15).

**Prijava i zaključavanje**
- **Prijava Windows nalogom** uzima nalog od samog Windows-a, nikad iz promenljive okruženja (USERNAME); nalog upisan
  kao „DOMEN\korisnik” prijavljuje samo u tom domenu (C23).
- **Zaključavanje.** „Zatvori program” na ekranu zaključavanja zatvara i prozore O-RADS, LI-RADS, BI-RADS i
  Ginekologija bez pitanja, uz čuvanje nacrta; ako se nacrt ne može sačuvati, prozor ostaje, a zaključavanje se vraća
  dok se ne upiše lozinka. Prozor se posle toga ponovo zaključava kao i ranije (LOCK1).
- **„Pomoć ▾” i prijava greške** ne rade dok je prozor ili tabla zaključana (HB1).
- **Tabla laboratorije posle zaključavanja**: otvoreni dijalozi se zatvaraju bez čuvanja i bez pitanja, Makroskopija i
  Spoljašnji materijal čekaju istog korisnika (za drugog se zatvaraju), Oglasna tabla, Procedure i Neusaglašenost ne
  otvaraju se; dokument procedure koji je otvorio jedan korisnik ne važi za sledećeg (B5).
- **Lozinka administratora ponovo** pri vraćanju rezervne kopije, novom korisniku, resetovanju lozinke, promeni nivoa
  ili Windows naloga, uključivanju prijave Windows nalogom, objavljivanju verzije i vraćanju prethodne, i povezivanju sa
  drugom bazom. Kod za oporavak ključa ne ostaje u clipboard-u (SD1).
- **Provera i u bazi**: potpis, dodatak, izmena potpisanog, brisanje, preuzimanje uređivanja, „Saopšteno”, podsetnici,
  „Raniji nalazi” i saglasnost ex tempore proveravaju nivo naloga i u bazi, ne samo u prozoru (C24).

## v0.152.1 — „Adekvatan, ograničen” se više ne nudi u citologiji tečnosti i pljuvačnih žlezda (2026-12-22)

Odluka (kartica, 22. dec.): stepen adekvatnosti „Adekvatan, ograničen” više se ne nudi u novim nalazima šablona
pljuvačnih žlezda, urina, seroznih i drugih tečnosti, jer ga nemaju ni Milanski, ni Pariski, ni Međunarodni sistem.

- **Povučene opcije šablona.** Opcija šablona može biti označena kao povučena (`"retired": true`): ne nudi se za nov
  odgovor, a slučaj koji je već ima zadržava je, vidi je u obrascu i štampa kao ranije. Pretraga, druga lektira i izvoz
  je i dalje poznaju; njen id se nikad ne briše. Potpisani nalazi se ne menjaju.
- Ostali šabloni zadržavaju istu verziju (otisak šablona se menja samo kod četiri navedena).

## v0.152.0 — Citološki šabloni grlića, anusa, pljuvačnih žlezda, urina i tečnosti provereni prema literaturi (2026-12-21)

Knjige ovih sistema (Betezda za grlić, Milanski, Pariski i Međunarodni sistem za serozne tečnosti) nisu dostupne, a SZO
nema tom za njih, pa su šabloni provereni prema preglednim radovima samih autora i urednika sistema (oko 45 radova
pročitanih u celini; spisak u smernice/citologija). Nijedan postojeći izbor nije uklonjen; potpisani nalazi se ne
menjaju. Rizik maligniteta i MKB-10 i dalje samo iza podešavanja koja su isključena.

- **Grlić (Betezda).** Endometrijalne ćelije kod žene od 45 godina ili starije sada imaju svoju kategoriju „Drugo”
  (ranije unutar NILM). Dodat HPV 45. Preporuke prema ASCCP 2019 i dopunama do 2025: nezadovoljavajući uzorak što pre, a
  najkasnije za 4 meseca (ranije „2–4 meseca”); AGC sa endometrijalnim ćelijama, AGC-FN i AIS; uslovi za NILM, ASC-US,
  LSIL i HSIL.
- **Anus (Betezda, IANS 2024).** Ćelijski prag: ThinPrep 1–2, SurePath 3–6 ćelija po vidnom polju (ranije 1–2 za sve).
  Razlozi nezadovoljavajućeg uzorka, ograničavajući faktori, HSIL sa odlikama suspektnim na invaziju, LSIL uz ASC-H,
  novi organizmi, grupe rizika i preporuka koja zavisi od rezultata HPV testa.
- **Pljuvačne žlezde (Milano 2023).** SUMP mešovitih osobina, „Suspektno na” i diferencijalna dijagnoza, pravila za
  nedijagnostički uzorak, preporuke prema 2. izdanju.
- **Urin (Pariski sistem 2022).** Rizik karcinoma visokog gradusa po kategoriji iz 2. izdanja (samo uz uključen rizik
  maligniteta); uklonjen nepotkrepljen raspon „10–20 ćelija”; dopunjeni kriterijumi i podkategorije; atipične skvamozne
  ćelije posebno.
- **Serozne i druge tečnosti.** Nedijagnostički nalaz kao kategorija krajnje nužde, sarkom, ispirci, biomarkeri
  mezotelioma, preporuka za AUS; kategorije opšteg šablona nose nazive Međunarodnog sistema, napomena o likvoru.
- Stepen „Adekvatan, ograničen” ostaje, uz napomenu da je naš dodatak (sistemi ga nemaju).

## v0.151.1 — Pouzdaniji test pretrage spiska slučajeva (2026-12-15)

Samo test, program se ne menja. Test „kucanje ide kroz pauzu” (tests/test_list_indexes.py) čekao je tačno 0,7 s da se
spisak osveži; na zauzetom Windows računaru za proveru to nekad nije dovoljno (glavna provera v0.151.0). Sada čeka
dok se spisak ne osveži, najviše 10 s; i dalje proverava da spisak čeka pauzu posle kucanja.

## v0.151.0 — Radno mesto „Ginekologija” sa O-RADS ultrazvukom i šemom materice, jajovoda i jajnika (2026-12-15)

Na zahtev: „Generate me gynaecology environment with orads and uterus diagram”. Bez promene šeme baze, bez procenata
rizika, bez MKB-10. Pravila O-RADS ultrazvuka se ne menjaju; potpisani nalazi se ne menjaju.

- **Prozor „Ginekologija”.** Ginekolog (nivo „Ginekolog”, samo specijalisti – specijalizanti nemaju pristup) se
  prijavljuje u svoj prozor „Ginekologija”: spisak O-RADS ultrazvučnih pregleda, isti O-RADS obrazac i pravila,
  potpisivanje, štampa, uputnice za patologiju (GIN-nnnn/yy) i kartica „Patologija” sa potpisanim nalazom (samo
  čitanje). Administrator ga otvara iz prozora za izveštavanje dugmetom „Ginekologija…”. Radiolozi i dalje pišu O-RADS
  u prozoru Centra za imidžing dijagnostiku, kao do sada.
- **Šema materice, jajovoda i jajnika.** U kartici „Šema” prozora Ginekologija: pogled spreda (desna strana pacijentkinje
  je levo), dno, telo i grlić materice, oba jajovoda, oba jajnika, adneksi i Daglasov prostor. Klik postavlja numerisanu
  oznaku izabrane promene (bez izabrane – nova promena) i predlaže njenu stranu (desno / levo / središnje); oznaka se
  prevlači, Delete je briše (promena ostaje u obrascu). Boja oznake prati kategoriju promene, „P” znači potpisan nalaz
  patologije. Ako se strana u obrascu ne slaže sa mestom na šemi, iznad šeme stoji upozorenje (nikad ne blokira).
- **Čuvanje i štampa.** Mesto oznake čuva se uz samu promenu u O-RADS nalazu (nema nove tabele); radiolog u prozoru
  imidžinga vidi istu promenu na svojoj šemi. Odštampan nalaz i PDF iz prozora Ginekologija imaju šemu sa oznakama i
  legendom („1 – Desni jajnik”); nalaz bez oznaka štampa se kao ranije. Patolog vidi šemu (samo čitanje) i u kartici
  „Radiologija” prozora za izveštavanje. Stariji nalazi sa mestom na šemi imidžinga prikazuju se i na novoj šemi.

## v0.150.0 — CAP šabloni provereni stavku po stavku i citologija usklađena sa knjigama SZO (2026-12-14)

Svih 107 CAP šablona (dojka, ginekologija, urologija, digestivni trakt, glava i vrat, pluća, štitasta žlezda,
hematopatologija, kosti i meka tkiva, koža, CNS, dečji tumori, obdukcija) upoređeno je stavku po stavku sa CAP PDF
protokolom iste verzije, pročitanim u celini (smernice/cap/). Izveštaji: provera-pravila/cap-a.md, cap-b.md, cap-c.md,
citologija.md. **Potpisani izveštaji se ne menjaju.** Bez procenata rizika, bez promene šeme baze.

- **Šabloni.** Ispravljene greške konverzije: pitanja koja je CAP označio kao neobavezna (+) više nisu obavezna;
  pogrešni uslovi prikaza (npr. Gleason 8+ procenti, lokalizacija ekstraprostatičnog širenja, ISH u biomarkerima dojke);
  izgubljena uputstva i fusnote CAP-a vraćeni kao srpski saveti; „Komentar(i)” nije obavezan. Provereni šabloni imaju
  verziju „…-sr2”. Nijedan id pitanja ili odgovora nije uklonjen; zamenjeni odgovori ostaju kao „stari izbor, ne koristiti”.
- **pTNM.** pNX/pTX se više ne štampaju gde CAP kaže „nije dodeljeno” – red pTNM tada izostavlja tu kategoriju.
  Sufiksi (m), (sn), (f), (sn)(i-)/(sn)(i+) i oznake y/r/m sada se štampaju i u CAP šablonima.
- **Otvoreni nacrti.** U urološkim šablonima (bešika, bubreg, penis, prostata, testis, ureter/pijelon, uretra) i nekim
  digestivnim šablonima novo pitanje „… – grupa” bira grupu histološkog tipa / gradusa (u uretri i lokalizaciju i
  proširenost); otvoren nacrt mora da označi grupu pre potpisivanja i tada se raniji odgovor ponovo prikazuje.
  Spojena pitanja o udaljenosti od margine (digestivni, glava i vrat i drugi) traže se ponovo u otvorenim nacrtima.
- **Automatski predlozi (autocalc), ICCR i ICD-O.** Ispravke po tekstu CAP-a (npr. LAMN slepog creva, perihilarni
  karcinom žučnih puteva pT4, sarkomatoidni karcinom penisa pT1b, čisti seminom za pT1a/b, vagina pT1, nadbubreg pN).
- **Konzilijum i stope pozitivnosti.** HER2 ISH iz biomarkera dojke i ginekologije sada se vidi u listi konzilijuma;
  subklonalni aberantni p53 se broji u stopama pozitivnosti.
- **Citologija.** Pluća, pankreas i žučni putevi, limfni čvor, meka tkiva i dojka usklađeni sa knjigama SZO (dojka
  prelazi sa Jokohame na SZO 2026).

## v0.149.0 — Štitasta žlezda: provera prema ATA 2015 za decu, ATA 2026 za trudnoću i Betezda 2023 (2026-12-13)

Tri izvora koja je Bojan poslao pročitana su cela (iz Betezde 2023, koja je stigla kao tekst, nedostaju slike).
**Potpisani izveštaji se ne menjaju** (pravila verzija 9). Bez procenata rizika u izveštaju, bez promene šeme baze.

- **Citologija štitaste žlezde (Betezda 2023).** Ispravan naziv „Visokogradusni neanaplastični karcinom porekla
  folikulskih ćelija (uklj. slabo diferentovani)” umesto „Folikularni karcinom visokog gradusa”; nova opcija „Karcinom
  mešovitih obeležja (navesti)”; napomena o adekvatnosti navodi sve izuzetke (atipija, zapaljenje – limfocitni ili
  granulomatozni tireoiditis, apsces – i obilan koloid); za V i VI „lobektomija ili skoro totalna tireoidektomija”, uz
  napomenu da kod metastaze operacija možda nije indikovana; tabela za decu i ispravna rečenica o NIFTP u napomeni.
- **Dete u citologiji.** Novo polje „Uzrast pacijenta: Mlađi od 18 godina”, popunjeno iz uputa Nuklearne medicine;
  kada je uključen prikaz rizika i preporuke (Administrator), predlog sledi tabelu Betezda 2023 za decu.
- **Nuklearna medicina.** Uz Betezda V i VI rečenica da kod metastaze tumora druge lokalizacije operacija možda nije
  indikovana (i u štampanom redu za raniju citologiju, pravila 9). Na ekranu: u I i II trimestru trudnoće TSH je nizak
  tek ispod 0,1 mU/L (ATA 2026); uz povišen kalcitonin napomena za trudnoću i dojenje (ATA 2026) i za decu (ATA 2015).
  Dete ostaje mlađe od 18 godina.

## v0.148.0 — Odgovori na pitanja iz provere pravila: štitasta žlezda, jetra, jajnik i dojka (2026-12-12)

Bojanovi odgovori na kartice iz provere pravila (v0.147.0). **Potpisani izveštaji se ne menjaju.** Bez procenata
rizika, bez promene šeme baze.

- **Štitasta žlezda (pravila verzija 8).** Topao čvor i na strani ACR TI-RADS dobija „Scintigrafski topao čvor:
  punkcija se ne radi” (osim kod visoko suspektnog izgleda) i ne zauzima mesto za punkciju ili praćenje (ATA 2015,
  ETA 2023); PET-pozitivan čvor dobija preporuku za punkciju **od 10 mm** (ATA 2015 „≥ 1 cm”); uz suspektan limfni čvor
  samo strana EU-TIRADS najsuspektnijeg čvora upućuje na preporuku za limfne čvorove, a ACR TI-RADS zadržava svoju
  preporuku po veličini (ACR 2017).
- **LI-RADS CT/MR.** Gadobenat (MultiHance) kao posebna metoda; osobine hepatobilijarne faze uz gadobenat kad je
  urađena hepatobilijarna faza (1–3 h).
- **O-RADS ultrazvuk.** O-RADS 0 za pojedinačnu leziju čija se obeležja ne mogu pouzdano opisati (ne za ceo pregled);
  nerazjašnjen ascites ili peritonealni noduli podižu lezije O-RADS 3 i 4 na 5; novo polje po strani „Nije prikazan” /
  „Odsutan” sa „O-RADS: ne primenjuje se”; tri dimenzije lezije i **„Preuzmi iz ranijeg nalaza…”** (lezije iz ranijeg
  potpisanog nalaza, ranija veličina sačuvana).
- **BI-RADS.** MR dojke nudi samo kategoriju 4 (bez 4A–4C; mamografija i ultrazvuk ih zadržavaju); upozorenje (ne
  blokira potpis) kada označena preporuka ne odgovara kategoriji po ACR.

## v0.147.0 — Provera pravila po test slučajevima: štitasta žlezda, jetra, jajnik i dojka (2026-12-12)

Sva pravila preporuka u Nuklearnoj medicini (EU-TIRADS, ACR TI-RADS), LI-RADS i biopsiji jetre, O-RADS i BI-RADS
pretvorena su u test preglede (granične veličine, više čvorova/lezija, nedostajuća polja, potpisani izveštaji) prema
smernicama pročitanim u celini (PDF-ovi u `smernice/`). Ispravljene greške programa; **potpisani izveštaji se ne
menjaju**. Bez procenata rizika, bez promene šeme baze.

- **Štitasta žlezda (pravila verzija 7).** Topao čvor koji nije visoko suspektan više nije „najsuspektniji čvor” za
  punkciju uz suspektan limfni čvor (ETA 2023); čvor sa ranijom citologijom ne zauzima jedno od dva mesta za punkciju
  ni četiri za praćenje po ACR TI-RADS; **ranija citologija (Betezda) upisana rukom određuje preporuku za taj čvor** u
  oba sistema (npr. Betezda VI – operacija, Betezda II uz EU-TIRADS 3/4 – kontrola za 3–5 godina, Betezda II uz rast –
  ponoviti punkciju), umesto preporuke po veličini; rast tačno na granici (20 % i 2 mm, 50 % zapremine) se računa.
- **LI-RADS CT/MR i biopsija jetre.** Targetoidna masa je LR-M i kada ispunjava LR-5 kriterijume; dodati izbori
  „LR-3 ili LR-M” i „LR-4 ili LR-M”; distinktivni nodus < 20 mm s pomoćnim obeležjem maligniteta je LR-3; ispiranje ili
  kapsula isključuju LR-1/LR-2; difuzija, T2 i pošteda gvožđa samo na MR; prag rasta najmanje 5 mm; adekvatnost
  iglene biopsije po **ukupnoj** dužini cilindara (RCPath G064), bez minimuma za ciljanu biopsiju lezije.
- **O-RADS i BI-RADS.** Štampana procena BI-RADS bez procenta rizika; kategorija 6 uz drugi nalaz 4/5 se može
  potpisati; dermoid ≤ 3 cm i endometriom dobijaju liniju praćenja za 24 meseca; muralni nodus „veći od 3 mm”;
  ispravljene opcije leksikona BI-RADS v2025 (ultrazvuk bez mase, implant).
- Novi trajni testovi: `test_thyroid_guideline_table.py`, `test_lirads_rules_audit.py`,
  `test_rules_audit_ovary_breast.py`.

## v0.146.0 — Ispravke pravila: PET po čvoru (štitasta žlezda) i pozitivan AFP (LI-RADS UZ praćenje) (2026-12-11)

- **Štitasta žlezda (Nuklearna medicina): PET-CT važi za jedan čvor.** Svaki čvor ima novo polje **„Nakupljanje FDG
  na PET-CT”** (u „Ostalo”). Preporuka ACR TI-RADS „PET-pozitivan čvor veći od 10 mm: punkcija bez obzira na
  kategoriju” daje se samo označenom čvoru (ACR TI-RADS FAQ-111); ostali čvorovi dobijaju redovnu ACR preporuku.
  Ranije je indikacija „Fokalno nakupljanje na PET-CT” davala tu preporuku svakom čvoru većem od 10 mm.
- Uz indikaciju PET-CT izveštaj se ne može potpisati dok se ne označi bar jedan čvor koji odgovara PET nalazu (i u
  starom nepotpisanom izveštaju). **Potpisani izveštaji se ne menjaju** (pravila verzija 6; potpisani po verziji 5
  zadržavaju preporuku kakva je bila).
- **LI-RADS ultrazvučno praćenje v2024: pozitivan AFP.** Novo polje **„AFP po proceni lekara koji je uputio
  pacijenta”** (Pozitivan / Negativan / Nije procenjen) ispod vrednosti AFP. Uz „Pozitivan” i nalaz koji nije US-3
  (US-1, US-2, i uz VIS-C) preporuka je **dijagnostički višefazni MR ili CT jetre**, kako predviđa ACR LI-RADS US
  Surveillance v2024 Core; kategorija ostaje ista. Program sam ne tumači vrednost AFP. Ako je AFP upisan bez procene,
  uz preporuku se dodaje napomena da AFP tumači lekar koji je uputio pacijenta. Bez procenata rizika. Bez promene
  šeme baze.

## v0.145.0 — LI-RADS: uputnica za biopsiju jetre i potpisan nalaz nazad (2026-12-10)

- **„Uputnica za biopsiju…”** na svakoj opservaciji u prozoru **„LI-RADS…”** (CT/MR, ultrazvučno praćenje, odgovor
  na lečenje), i na potpisanom izveštaju. Nacrt izveštaja se prvo čuva; uputnica preuzima segment, veličinu i LI-RADS
  kategoriju opservacije, vrstu i datum pregleda, faktore rizika i AFP kao kliničke podatke (lekar ih može menjati).
- Broj uputnice **IMG-nnnn/yy** – isti niz brojeva kao uputnice Centra za imidžing dijagnostiku i radiološke O-RADS
  uputnice. Piše je samo radiolog specijalista (ili administrator).
- Polja: vrsta biopsije, šta se uzima (opservacija, ili opservacija i posebno pozadinska jetra), navođenje, igla,
  broj cilindara, fiksativ, vreme uzimanja i stavljanja u fiksativ; „Hitno” (patolog ili administrator),
  poništavanje uz razlog, dnevnik uputnice, štampa uputnice (A4, ID pacijenta kao bar-kod) i nalepnice (56 × 30 mm).
- **„Prijem LI-RADS biopsija…”** na tabli laboratorije: tehničar Histolaba upisuje broj slučaja (PH) i potvrđuje
  sopstvenom lozinkom; uputnica se povezuje sa slučajem. Slučaj može imati samo šablon „Jetra – iglena biopsija”,
  CAP protokol hepatocelularnog karcinoma ili CAP protokol intrahepatičnih žučnih vodova.
- **Potpisan nalaz patologije nazad**: kartica „Patologija” u prozoru LI-RADS (samo čitanje), ispod opservacije
  kratka linija „Patologija – PH …: dijagnoza” (dijagnoza slučaja kako je napisana, bez tumačenja) i oznaka „P” na
  markeru šeme jetre (tekst u opisu oznake).
- Kartica „Radiologija” u slučaju patologije prikazuje i LI-RADS uputnice uz potpisan izveštaj („Poveži sa ovim
  slučajem ▾”, „Novi slučaj po uputnici ▾”, „Hitno ▾”).
- Novi histološki šablon **„Jetra – iglena biopsija”**: fokalna lezija (adekvatnost, cilindri, tip tumora i
  gradus, IHH, pozadinska jetra) i netumorska jetra (aktivnost, fibroza sa imenovanim sistemom, steatoza, gvožđe),
  sa predlogom jednolinijske dijagnoze.
- Bez imena pacijenta i broja prijema, bez MKB-10 i bez procenata rizika. Bez promene šeme baze (nove tabele se
  prave pri prvoj upotrebi).

## v0.144.0 — LI-RADS šema jetre sa segmentima po Couinaud-u (2026-12-10)

- U prozoru **„LI-RADS…”** nova kartica **„Šema”** (desno, pored „Izveštaj” i „Nedostaje”): jetra spreda (desni
  režanj pacijenta je levo) sa segmentima I–VIII (IVa i IVb; segment I iza, isprekidano), naš crtež.
- **Klik na šemu** postavlja izabranu opservaciju (bez izabrane dodaje novu) i upisuje njen segment; ako je kliknuti
  segment već označen, ostali označeni segmenti ostaju (opservacija preko više segmenata se samo pomera). Klik na
  oznaku bira opservaciju u obrascu. Dugmad „Postavi klikom” i „Nova opservacija”.
- Oznake su numerisane kao opservacije i obojene prema grupi kategorije (iste boje kao značke); opservacija bez
  kliknutog mesta stoji u svom segmentu. Radi za sva tri izveštaja (CT/MR, ultrazvučno praćenje, odgovor na lečenje);
  „Preuzmi lezije” zadržava mesto.
- **Šema je samo na ekranu i nikad se ne štampa**; mesto se čuva u podacima izveštaja. Potpisan izveštaj: klik samo
  bira opservaciju. Bez promene šeme baze.
## v0.143.0 — O-RADS: uputnica za patologiju i potpisan nalaz nazad (2026-12-10)

- **„Uputnica za patologiju…”** na svakoj promeni u prozoru O-RADS (ultrazvuk i MR) i **„Uputnica za citologiju
  ascitesa…”** kod peritoneuma. Vrste: biopsija jajnika / adneksa (prima Histolab) i tečnost – sadržaj ciste ili
  ascites (prima Citologija). Nalaz se prvo čuva; uputnica preuzima stranu, vrstu, veličinu i O-RADS kategoriju
  promene, menopauzni status i tumorske markere kao kliničke podatke.
- Broj uputnice: **GIN-nnnn/yy** za uputnice napisane na radnom mestu Ginekolog, **IMG-nnnn/yy** za radiologa (isti
  niz brojeva kao uputnice Centra za imidžing dijagnostiku). Uputnicu iz O-RADS MR nalaza piše samo radiolog.
- Polja po vrsti (vrsta biopsije, navođenje, igla, broj uzoraka, fiksativ; tečnost, način uzimanja, količina,
  izgled), vreme uzimanja uzorka i stavljanja u fiksativ, „Hitno” (patolog ili administrator), poništavanje uz
  razlog, dnevnik uputnice, štampa uputnice (A4, ID pacijenta kao bar-kod) i nalepnice za posudu (56 × 30 mm).
- **„Prijem O-RADS uzoraka…”** na tabli laboratorije: tehničar Histolaba prima biopsiju, tehničar Citologije
  tečnost (kartica ide u „Primljeno” na tabli Citologije); upisuje se broj slučaja (PH) i potvrđuje sopstvenom
  lozinkom. Uputnica se povezuje sa slučajem; slučaj može imati samo šablone koje uputnica dozvoljava: za biopsiju
  šablon „Jajnik – biopsija” ili CAP protokol jajnika, jajovoda i peritoneuma, za tečnost citologiju seroznih
  tečnosti ili drugih tečnosti. Administrator može poništiti pogrešan prijem uz razlog.
- **Potpisan nalaz patologije nazad**: kartica „Patologija” u prozoru O-RADS prikazuje ceo potpisan izveštaj
  slučaja povezanog sa uputnicom (samo čitanje, kao kod Centra za imidžing i Nuklearne medicine). Na promeni stoji
  kratka oznaka „Patologija – PH nnnn/yy: …” sa dijagnozom kako je napisana (bez tumačenja), a na šemi oznaka „P”
  uz promenu (dijagnoza u opisu pri prelasku mišem).
- **Novi šablon „Jajnik – biopsija”** (Ginekologija, biopsija; nije resekcija): klinički podaci iz uputa, vrsta i
  mesto uzorka, broj i dužina cilindara, adekvatnost sa razlogom, tumor nađen / nije nađen, ponašanje tumora,
  histološki tip po grupama SZO 2020, gradus samo gde postoji (endometrioidni karcinom, nezreli teratom, tumor
  Sertoli-Lejdigovih ćelija), udeo tumorskih ćelija, imunohistohemija, molekularna ispitivanja, dijagnoza u jednom
  redu (program je predlaže; taj red se vraća u O-RADS prozor). Naša srpska formulacija, bez MKB šifre i bez rizika.
- Kartica „Radiologija” kod patologa prikazuje i uputnice O-RADS nalaza, sa „Poveži sa ovim slučajem”, „Novi slučaj
  po uputnici” i „Hitno”, kao za uputnice Centra za imidžing.
- Bez imena pacijenta i bez matičnog broja prijema na uputnici: samo bolnički ID pacijenta i broj slučaja (PH). Bez
  MKB šifre i bez rizika. Bez promene šeme baze.

## v0.142.0 — LI-RADS odgovor na lečenje (CT/MR TRA v2024) (2026-12-10)

- U prozoru **„LI-RADS…” → „Novi pregled ▾”** i **CT/MR jetre – odgovor na lečenje** po pravilima LI-RADS CT/MR
  TRA v2024 (bez zračenja i posle zračenja; izdanje se čuva u izveštaju; ista tabela, ista prava).
- **„Preuzmi lezije”** uzima lečene lezije iz poslednjeg potpisanog BRPIS LI-RADS izveštaja istog pacijenta: iz
  CT/MR izveštaja opservacije LR-4, LR-5 i LR-M (kategorija, veličina i datum postaju vrednosti pre lečenja), iz
  ranijeg izveštaja o odgovoru na lečenje i vrstu i datum lečenja i raniju veličinu masolikog dela. Bez ranijeg
  izveštaja lezija se upisuje ručno.
- Po lečenoj opservaciji: kategorija i veličina pre lečenja, vrsta lečenja (RFA, MWA, krioablacija, etanol, TAE, TACE,
  DEB-TACE, ivica resekcije, TARE, SBRT) i datum, nalaz u lečenoj zoni (ne može da se proceni sa razlogom, masoliko
  prebojavanje, mesto, veličina), posle zračenja promena prema ranijem pregledu, pomoćne osobine na MR.
- **Program računa kategoriju** (LR-TR Nonevaluable, Nonviable, Equivocal, Nonprogressing, Viable) sa pomoćnim
  osobinama samo na MR i izborom manje sigurnosti; lekar može izabrati drugu uz pisani razlog. Preporuka po kategoriji
  (naš tekst, kvačica za štampu).
- U dijagnostičkom CT/MR izveštaju status „Lečena lezija” sada upućuje na izveštaj o odgovoru na lečenje. Bez promene
  šeme baze.

## v0.141.0 — LI-RADS ultrazvučno praćenje jetre (US v2024) (2026-12-10)

- U prozoru **„LI-RADS…”** dugme **„Novi pregled ▾”** nudi i **ultrazvuk jetre – praćenje** po pravilima LI-RADS US
  v2024 (izdanje se čuva u izveštaju; ista tabela, isti prozor, ista prava: Radiolog i administrator).
- Pregled: starost, razlog visokog rizika, okolnosti pregleda (ambulantno, hospitalizovan, hitno), oznaka kada se
  praćenje ne preporučuje, poređenje, AFP (ručno, bez tumačenja), **prikazivost VIS-A/B/C** sa razlozima ograničenja
  i činiocima rizika da i sledeći pregled bude VIS-C.
- Opservacije: segmenti, najveći promer i ostala dva promera, ehogenost, sigurno benigna promena, „posle dve kontrole i
  dalje manja od 10 mm”, kolor dopler. Jetra i krvni sudovi: parenhimska distorzija, novi tromb (vena porta, hepatična
  vena) sa protokom, protok u veni porti, holedohus, žučna kesa, slezina, ascites.
- **Program računa jednu kategoriju za ceo pregled** (US-1 negativan, US-2 ispod praga, US-3 pozitivan) i daje
  preporuku po kategoriji i VIS (naš tekst, kvačica za štampu); lekar može izabrati drugu kategoriju uz pisani
  razlog. Mlađi od 18 godina ili bez razloga visokog rizika: bez kategorije.
- Potpisan ultrazvučni izveštaj patolozi vide u kartici „Radiologija”, samo za čitanje. Bez promene šeme baze.
## v0.140.0 — O-RADS: šema materice i adneksa u prozoru O-RADS (2026-12-10)

- **Nova kartica „Šema”** u prozoru O-RADS (ultrazvuk i MR): materica sa desnim i levim adneksama, pogled spreda –
  desna strana pacijentkinje je levo, kao na šemi dojke i štitaste žlezde. Sopstveni crtež, boje iz teme (svetla i
  tamna).
- Klik na šemu postavlja izabranu promenu i upisuje njenu stranu: desne adnekse = „Desno”, leve = „Levo”, sredina
  (materica) = „Središnje / nejasno”. Kad nijedna promena nije izabrana, klik dodaje novu. Dugmad „Postavi klikom”
  i „Nova promena”; na svakoj promeni dugme „Na šemi”.
- Oznake su numerisane kao promene i obojene prema kategoriji (iste boje kao oznake O-RADS); klik na oznaku bira
  promenu u obrascu. Promena kojoj je strana promenjena u obrascu prelazi na tu stranu.
- Šema je samo na ekranu: mesto se čuva u nalazu, ali se nikada ne štampa niti ulazi u tekst nalaza. Potpisan nalaz
  se na šemi ne menja. Bez promene šeme baze.

## v0.139.0 — O-RADS MRI: skor magnetne rezonance jajnika i adneksa (2026-12-10)

- **Novi nalaz „O-RADS MR”** u istom prozoru O-RADS („Novi MR pregled”, Ctrl+Shift+N) – samo radiolog i
  administrator; nivo „Ginekolog” ga ne piše i ne vidi. Pravila O-RADS MRI 2020 (rev. 2024), čuvaju se u nalazu;
  naša srpska formulacija.
- Pregled: menopauzni status (samo pre- i postmenopauza), akutni simptomi (skor se tada ne primenjuje), materica,
  snimljene sekvence minimalnog protokola (upozorenje kad neka nedostaje), kontrast (DCE, bez dinamskog snimanja,
  bez kontrasta – tada nema skora), tehnička procena (neadekvatan = 0), ascites i peritonealna bolest (= 5).
- Promena: vrsta, najveći prečnik, solidno tkivo koje se imbibira, signal na T2 i DWI (sve tamno = 2), kriva
  intenzitet/vreme (3/4/5) ili imbibicija 30–40 s prema miometrijumu (4/5), sadržaj i zid ciste, zid jajovoda,
  tkivo u promeni sa mašću, konkretna dijagnoza (po potrebi). Program izračunava skor 0–5; lekar ga menja samo uz
  razlog. Bez materice krive srednjeg i visokog rizika se ne razlikuju – skor 4 ili 5 bira lekar uz razlog.
- Bez ponuđenih rečenica preporuke (ACR ih za MRI nema): jedno polje „Preporuka” slobodnim tekstom. PPV samo na
  ekranu uz administratorov prekidač; ispod 18 godina bez skora.
- Patolog vidi potpisane O-RADS MR nalaze u kartici „Radiologija”. Bez promene šeme baze.

## v0.138.0 — LI-RADS CT/MR jetre (v2018): izveštaj radiologa sa izračunatom kategorijom (2026-12-10)

- **Centar za imidžing → „LI-RADS…”** (samo Radiolog i administrator; specijalizanti nemaju pristup): poseban prozor
  za CT/MR jetre po pravilima **LI-RADS CT/MR v2018** (izdanje se čuva u svakom izveštaju). Pregled: starost, razlog
  za grupu visokog rizika (ciroza, hronični hepatitis B, sadašnji ili raniji HCC), metoda (CT, MR sa ekstracelularnim
  ili hepatobilijarnim sredstvom), urađene faze, kvalitet pregleda, AFP (ručno, referentni opseg postavlja
  administrator, bez tumačenja).
- Po opservaciji: segmenti po Couinaud-u, veličina, glavne osobine, osobine LR-M, tumor u veni, benigne promene i
  pomoćne osobine (tri grupe). **Program računa kategoriju** (LR-NC, LR-1 do LR-5, LR-M, LR-TIV), sa podizanjem i
  spuštanjem po pomoćnim osobinama (nikad do LR-5) i izborom pri nesigurnosti; svaki korak se vidi na ekranu. Lekar
  može izabrati drugu kategoriju samo uz pisani razlog; u izveštaju stoje izračunata i konačna kategorija i razlog.
- Bez kategorije (sa razlogom u izveštaju): mlađi od 18 godina, bez razloga visokog rizika, ciroza zbog kongenitalne
  fibroze ili vaskularnog poremećaja, manje od dve faze posle kontrasta, patohistološki dokazana ili lečena lezija.
- **„Preuzmi lezije”**: opservacije iz poslednjeg potpisanog LI-RADS izveštaja istog pacijenta; prag rasta se računa
  iz nezaokruženih veličina i datuma pregleda (lekar ga može označiti i ručno).
- Preporuka po kategoriji (naš tekst) sa kvačicom za štampu; štampa i PDF kao BI-RADS. Udeli HCC se ne štampaju
  (administratorsko podešavanje ih prikazuje samo na ekranu, podrazumevano isključeno). Bez MKB-10; pacijent samo po
  ID broju bolnice.
- Potpisan izveštaj: radiolog ga može ponovo otvoriti u roku od 3 dana, administrator uvek; svaka izmena ostaje u
  istoriji. Patolozi vide potpisane LI-RADS izveštaje u kartici „Radiologija”, samo za čitanje. Bez promene šeme baze
  (tabele se prave pri prvoj upotrebi).

## v0.137.0 — O-RADS ultrazvuk jajnika i adneksa; novi nivo naloga „Ginekolog” (2026-12-10)

- **Novi izveštaj „O-RADS ultrazvuk”** (pravila O-RADS US v2022; naša srpska formulacija, bez prepisanog ACR teksta):
  menopauzni status, opciono trudnoća, tumorski markeri CA-125 i HE4, tehnika i tehnička procena pregleda, slobodna
  tečnost i peritonealni čvorovi, zatim proizvoljan broj promena (strana, vrsta, najveći prečnik i samo ona obeležja
  koja izabrana vrsta traži).
- **Menopauzni status iz datuma poslednje menstruacije** (mesec i godina dovoljni): manje od 12 meseci premenopauza,
  1 do manje od 5 godina rana, 5 godina i više kasna postmenopauza. Kvačica „Nepoznato / materica uklonjena” prelazi na
  pravilo prema godinama (preko 50 postmenopauza; 51–54 rana, 55 i više kasna; 50 i manje premenopauza). Izvedeni
  status stoji pored polja, štampa se i čuva u potpisanom nalazu.
- Program **izračunava kategoriju O-RADS 0–5** svake promene; ukupna kategorija je najviša. Ascites ili peritonealni
  čvorovi bez drugog objašnjenja daju O-RADS 5 (drugi uzrok se upisuje). Lekar može promeniti kategoriju samo uz
  upisan razlog; čuvaju se, beleže i štampaju i izračunata i izabrana kategorija.
- **Rečenice preporuke** prema kategoriji, menopauznom statusu, veličini i vrsti promene, svaka sa kvačicom.
- **CA-125 i HE4**: upisane vrednosti sa referentnim opsezima koje unosi administrator (Podešavanja ▾ → „Referentni
  opsezi (tumorski markeri)…”, poseban spisak); program ih ne tumači.
- Bez procenata rizika u nalazu (administrator ih može uključiti samo na ekranu), bez MKB-10 šifre; mlađe od 18
  godina: kategorija se ne određuje, štampa se napomena. Pacijent samo kao bolnički ID.
- **Ko piše**: radiolog (dugme „O-RADS ultrazvuk…” u prozoru Centra za imidžing dijagnostiku) i novi nivo naloga
  **„Ginekolog”** sa sopstvenim radnim mestom „Ginekologija”, čiji prozor otvara samo O-RADS. Samo specijalisti i
  administrator pišu, potpisuju i štampaju; specijalizanti nemaju pristup. Potpisivanje lozinkom, ponovno otvaranje
  sopstvenog nalaza u roku od 3 dana uz razlog (administrator uvek). Štampa i PDF kao kod BI-RADS.
- **Patolog** vidi potpisane O-RADS nalaze istog ID pacijenta u kartici „Radiologija” (samo tekst, samo čitanje).
- Bez promene šeme baze (tabele `orads_reports` i `orads_log` se prave pri prvoj upotrebi).

## v0.136.1 — Testovi RFZO šifara posle ponoći (2026-12-11)

- Samo testovi, program se ne menja. Tri testa RFZO šifara (`test_rfzo_labels`, `test_rfzo_pregled`, `test_rfzo_unos`)
  računala su današnji datum kada se fajl učita; izgradnja koja pređe ponoć po UTC-u upisivala je redove pod novim
  danom, a tražila ih pod starim, pa je padala (izgradnja v0.136.0 na grani main, 11.12.2026). Sada se datum čita
  u samom testu.
- Isto za testove istraživačkog izvoza (godina) i stopa pozitivnosti (mesec): godina i mesec se čitaju u testu, pa
  izgradnja koja pređe ponoć 31. decembra ili poslednjeg dana u mesecu ne pada.

## v0.136.0 — Registar izvora uputnica: priprema za O-RADS i LI-RADS (2026-12-11)

- **Bez vidljive promene za korisnika.** Veza uputnice centra i patološkog slučaja do sada je poznavala samo dva
  izvora po imenu (Centar za imidžing dijagnostiku i Nuklearna medicina), na šest mesta u programu. Sada je to jedan
  spisak izvora (`sinoptik/order_sources.py`): tabela uputnica, dnevnik, dozvoljeni protokoli, kartica za ručno
  povezivanje, početak „Novi slučaj po uputnici”, oznaka Hitno, nazivi za uvoz lokalne baze, citološki sto i vremena
  fiksacije. Novi izvori uputnica (O-RADS, LI-RADS) dodaju se jednim unosom, bez menjanja provere pri čuvanju slučaja.
- Imidžing centar i Nuklearna medicina rade potpuno isto kao pre. Bez promene šeme baze.

## v0.135.0 — Praćenje uzoraka: skeniranje po mestima rada, pregled slučaja, „Nije viđeno” (2026-12-10)

- **Mesta rada** (administrator, kartica „Mesta rada”): poređan spisak, na početku Prijem, Makroskopija, Kalupljenje,
  Sečenje, Bojenje i Predato patologu; preimenovanje, redosled, isključivanje. Svaki računar pamti svoje mesto rada.
- **„Praćenje uzoraka…”** na traci table laboratorije (laborant, administrator): neprekidno skeniranje nalepnica
  kaseta, pločica ili koda slučaja; svako skeniranje beleži materijal, mesto rada, vreme, korisnika i računar, uz jasnu
  potvrdu. Nepoznata ili nečitljiva nalepnica daje upozorenje i ništa se ne upisuje. Ručni unos: PH broj i oznaka
  kalupa ili pločice.
- **Pregled slučaja**: svaki kalup i pločica slučaja sa skeniranjima po vremenu i mestom gde je poslednji put viđen.
  Štampa nalepnica, sačuvana makroskopija, završeno bojenje i arhiviranje / izdavanje iz arhive ulaze iz postojećih
  tabela, bez dupliranja. Arhiviranje se računa kao poslednje mesto.
- **„Nije viđeno”**: materijal čije je poslednje skeniranje starije od broja sati koji zadaje administrator (podrazumevano
  48), a nije stigao do poslednjeg mesta rada ni u arhivu. Broj se vidi na traci.
- Patolog i lekar na specijalizaciji vide praćenje samo za čitanje, u kartici „Praćenje uzoraka” prozora „Kalupi i
  pločice u arhivi…”. Skeniranje nije obavezno i ništa ne blokira. Bez imena pacijenata, bez promene šeme baze.

## v0.134.0 — Obdukcija: perinatalna (fetus i novorođenče) i pedijatrijska (2026-12-10)

- **Dva nova šablona u grupi „Obdukcija”**: „Obdukcija – perinatalna (fetus i novorođenče)” (14 odeljaka, 140 stavki)
  i „Obdukcija – pedijatrijska” (11 odeljaka, 103 stavke). Sopstveni šabloni BRPIS-a, napisani prema objavljenim
  smernicama za perinatalnu i pedijatrijsku obdukciju (RCPath i drugi; spisak izvora u projektnim fajlovima).
- **Perinatalna**: klinički i akušerski podaci (gestacijska starost, vreme nastanka smrti antepartalno, intrapartalno
  ili neonatalno, trudnoća i porođaj), fotografisanje i snimanje, spoljašnji pregled sa merama i stepenom maceracije,
  dismorfološki pregled po regijama, unutrašnji pregled po organskim sistemima, mase organa, CNS, posteljica,
  pupčanik i ovojci, dodatna ispitivanja, patohistološki nalaz, zaključak i uzrok smrti (Ia–II), komentari.
- **Pedijatrijska**: anamneza i okolnosti smrti (okruženje spavanja samo za novorođenče i odojče), spoljašnji pregled
  sa merama rasta, unutrašnji pregled, mase organa, CNS i oči, dodatna ispitivanja (skelet, toksikologija,
  mikrobiologija, metabolizam, genetika), patohistološki nalaz, kategorija uzroka smrti (SIDS, SUDI, SUDC…) i uzrok
  smrti, komentari.
- Kao obdukcija odraslih: bez ICD-O predloga, bez provere organa, bez RFZO „Pregled” reda, bez okvira Makroskopski
  opis. Mere celog tela u cm, dužina stopala, pupčanik i posteljica u mm, mase organa u g. Bez polja za ime i bez
  referentnih vrednosti – percentile i procenu rasta upisuje patolog, program ništa ne računa. Bez promene šeme baze.

## v0.133.0 — Dnevnik specijalizanta: broj slučajeva po organu i vrsti i izmene specijaliste (2026-12-10)

- **Korisnički meni (ime · nivo ▾) → „Dnevnik specijalizanta…”**: lekar na specijalizaciji vidi samo svoj dnevnik;
  patolog i administrator biraju bilo kog specijalizanta (i bivše specijalizante, po slučajevima koje su pripremili).
  Ostali nivoi ga ne vide.
- **Broj slučajeva** koje je specijalizant pripremio, za izabrani period (po datumu potpisivanja, nepotpisan po datumu
  unosa), po organskom sistemu i vrsti: resekcija, biopsija, biomarkeri, obdukcija, citologija, ex tempore i kolona
  „Makroskopski opis” (slučajevi u kojima je specijalizant pisao makroskopski opis; već su u ukupnom broju). Klik na
  broj prikazuje te slučajeve (PH broj); dvoklik otvara slučaj po uobičajenom pravilu ko sme da ga otvori.
- **„Izmene specijaliste”**: za svaki slučaj koji je specijalizant pripremio a specijalista potpisao – poslednja
  sačuvana verzija specijalizanta pre predaje prema potpisanoj verziji: broj izmenjenih sinoptičkih stavki od
  odgovorenih, da li je izmenjena dijagnoza i približan udeo izmenjenog teksta. „Izmene…” prikazuje stavku po stavku,
  vrednost specijalizanta pored potpisane. Računa se iz postojeće istorije slučaja, pa važi i za stare slučajeve;
  ništa novo se ne čuva.
- **Sažetak** za period: broj slučajeva, izmenjenih stavki po slučaju (medijana), udeo potpisanih bez izmena. Bez
  poređenja specijalizanata i bez ičega o specijalistima (potpisnik se nigde ne prikazuje).
- **Excel** (specijalizant može da izveze svoj dnevnik) i **strana za specijalizantsku knjižicu** (specijalizant,
  period, broj slučajeva po organu i vrsti, linija za potpis mentora) – štampa i PDF samo za nivoe koji štampaju.
  Bez imena pacijenata. Indeks istorije pravi se tek kada se dnevnik prvi put otvori, ne pri pokretanju programa.
  Bez promene šeme baze.

## v0.132.0 — Nastavna zbirka: anonimni nastavni slučajevi sa fotografijama i preparatima (2026-12-10)

- **„Nastavna zbirka ▾” → „Dodaj u nastavnu zbirku…”** (patolog, administrator): otvoren, sačuvan slučaj (i
  nepotpisan) dodaje se u zbirku odeljenja sa naslovom, dijagnozom (unapred popunjena iz sačuvanog izveštaja, može se
  menjati), organskim sistemom (iz šablona), slobodnim oznakama, nastavnom napomenom i izabranim makroskopskim
  fotografijama i skeniranim preparatima slučaja. Slike ostaju gde jesu – ništa se ne kopira i ništa ne napušta mrežu
  bolnice. Isti slučaj može biti u zbirci više puta.
- **Prozor „Nastavna zbirka…”** (patolog, lekar na specijalizaciji, administrator): pretraga po dijagnozi ili
  naslovu (bez obzira na velika slova i kvačice), organskom sistemu i oznaci. Izabran unos se vidi samo za čitanje:
  napomena, fotografije i preparati; dvoklik otvara sliku (uvećanje, okretanje).
- **Anonimno**: u zbirci se ne vide PH broj, ID pacijenta ni datumi. Izvorni slučaj (i „Otvori izvorni slučaj”) vide
  samo patolog koji je dodao unos i administrator. Naslov, dijagnoza, oznake i napomena sa brojem slučaja ili ID-om
  pacijenta se ne čuvaju. Preparati se prikazuju bez nalepnice – samo sken tkiva; „Otvori u SlideViewer-u (puna
  rezolucija)” ostaje, uz napomenu da SlideViewer prikazuje i nalepnicu. Fotografije se ne menjaju, pa pri izboru
  stoji upozorenje da se biraju fotografije na kojima se ne čita pločica sa brojem.
- **Kviz**: „Sakrij dijagnozu” krije naslov, dijagnozu i napomenu svih unosa dok se ne pritisne „Prikaži dijagnozu”.
- Slika ili preparat koji više nije dostupan (premešten, obrisan, računar isključen) označen je „nije više dostupno”,
  bez greške. Unos menja i uklanja patolog koji ga je dodao ili administrator; lekar na specijalizaciji samo gleda,
  ostali nivoi ne vide zbirku. Promene vide i ostali računari (osvežavanje uživo); dodavanje, izmena i uklanjanje
  upisuju se u istoriju izvornog slučaja. Bez promene šeme baze.
## v0.131.0 — Izvoz za istraživanje: anonimni strukturisani podaci potpisanih slučajeva u Excel (2026-12-10)

- **Izvoz ▾ → „Izvoz za istraživanje…”**: potpisani slučajevi grupe protokola (organskog sistema) ili jednog
  protokola, potpisani u izabranom periodu; po želji samo slučajevi sa rezultatom za jedan marker (markeri „Stopa
  pozitivnosti”) i samo sa jednom vrednošću jednog polja protokola.
- Excel: jedan list po protokolu, jedan red po slučaju – nasumična šifra studije (nova pri svakom izvozu), godina
  potpisivanja, verzija protokola, svi odgovori protokola (višestruki izbor spojen sa „; ”, brojevi ostaju brojevi),
  potpisani dodaci sa biomarkerima, pTNM i po jedna kolona za svako antitelo imunohistohemije. List „Opis”: filteri,
  datum izvoza, broj redova i verzije protokola.
- Anonimnost: bez broja protokola i ID pacijenta, datumi samo kao godina. Slobodan tekst (tekst izveštaja, komentari,
  makroskopski opis, napomene) je isključen; „Uključi slobodan tekst” ga dodaje posle upozorenja, a broj protokola i ID
  pacijenta se i tada uklanjaju iz teksta.
- Ključ „šifra – PH broj” čuva samo administrator, u posebnoj datoteci (podrazumevano isključeno).
- Ko izvozi: administrator uvek; patolog samo kada ga administrator označi („Patolozi sa pravom izvoza…”). Svaki izvoz
  se beleži (ko, kada, filteri, broj redova, slobodan tekst, ključ) i u istoriji svakog izvezenog slučaja. Bez promene
  šeme baze.

## v0.130.1 — Traka sa alatkama u dva reda umesto » (2026-12-10)

- Kada dugmad gornje trake ne staju u širinu prozora, prelaze u **drugi red** (treći samo u vrlo uskom prozoru) umesto
  da se sakriju iza dugmeta », čiji se meni zatvarao čim miš izađe iz njega. Dugme » se više ne prikazuje.
- Po širini prozora, ne po nivou naloga: administrator ima dva reda, a traka koja staje u jedan red (patolog, lekar na
  specijalizaciji) izgleda kao ranije. Redosled dugmadi, meniji (▾), opisi i prečice su isti; redovi se ponovo slažu
  pri promeni veličine prozora i kada se opcije pokažu ili sakriju.
- Isto važi za traku prozora laboratorije.

## v0.130.0 — Drugo mišljenje: kolega patolog pregleda slučaj, obavezno drugo čitanje (2026-12-10)

- **Traži drugo mišljenje…** („Drugo mišljenje ▾”): na sačuvanom, nepotpisanom slučaju patolog kome je slučaj dodeljen
  (ili administrator) bira kolegu sa nivoom patologa, vrstu („Konsultacija” ili „Obavezno drugo čitanje”) i, po želji,
  pitanje. Zahtev koji još nije odgovoren može da se povuče.
- **Za drugo mišljenje (N)…**: kolega na traci alata vidi broj zahteva koji čekaju odgovor (osvežava se odmah). Slučaj
  otvara samo za čitanje u prozoru „Pregled slučaja”: sačuvani tekst izveštaja, makroskopske fotografije i skenirani
  preparati (SlideViewer). Odgovor: „Saglasan”, „Delimično saglasan” ili „Nisam saglasan”, uz komentar (obavezan ako
  nije potpuno saglasan).
- Na slučaju traka sa zahtevima i odgovorima; posle odgovora „Završna napomena…” (kako je razmimoilaženje razrešeno).
- **Obavezno drugo čitanje** (administrator): pravila po grupi protokola ili po protokolu, po želji i po vrednosti
  jednog polja; lista je prazna dok je administrator ne popuni. Kada pravilo važi, a odgovor na „Obavezno drugo
  čitanje” nije zabeležen, potpis traži upisan razlog (čuva se); podešavanjem potpis može i da se ne dozvoli.
- Na izveštaju se ništa ne štampa, osim ako administrator uključi red „Slučaj je pregledao i drugi patolog” sa imenom
  kolege; potpisani izveštaji se nikada ne menjaju.
- Podešavanja → **„Druga mišljenja…”**: svi zahtevi u periodu (vrsta, oba lekara, saglasnost, završna napomena), izvoz
  u Excel. Lekar na specijalizaciji ne traži i ne daje drugo mišljenje. Bez imena pacijenata, bez promene šeme baze.

## v0.129.0 — Arhiva kalupa i pločica: mesta čuvanja, arhiviranje, izdavanje i povraćaj (2026-12-10)

- **Mesta čuvanja** (administrator, kartica „Mesta čuvanja”): stablo prostorija, ormara, fioka i kutija. Mesto u kome
  je nešto arhivirano ne može da se ukine.
- **Arhiviranje** (laborant, administrator): izbor mesta, pa skeniranje nalepnica kalupa i pločica jedno za drugim, ili
  ručni unos PH broja i oznake. Premeštanje na drugo mesto se beleži; izdat materijal ne može da se arhivira dok se ne
  vrati.
- **Pretraga**: po PH broju ili skeniranjem nalepnice – svaki kalup i pločica slučaja sa mestom i stanjem („U arhivi”,
  „Izdato”, „Izdato – rok je prošao”, „Ne vraća se”, „Nije u arhivi”) i istorijom.
- **Izdavanje**: primalac, razlog (drugo mišljenje, zahtev pacijenta, istraživanje, molekularna analiza, sudski
  postupak, ostalo), datum i rok vraćanja; „Revers” za štampu ili PDF (samo PH brojevi, mesta za potpis). Kartica
  „Izdato”: povraćaj skeniranjem ili izborom, „Ne vraća se” uz napomenu. Na tabli laboratorije broj izdatog materijala
  kome je prošao rok.
- Patolog i lekar na specijalizaciji samo gledaju: desni klik na slučaj → „Kalupi i pločice u arhivi…”. Sve promene
  upisuju se u dnevnik arhive i u istoriju slučaja; ostali računari ih vide odmah. Bez imena pacijenata, bez promene
  šeme baze.

## v0.128.0 — Konzilijum: lista za konzilijum i zaključak konzilijuma (2026-12-10)

- **Konzilijumi** (Podešavanja → „Konzilijumi…”, administrator): nazivi konzilijuma odeljenja (npr. dojka,
  digestivni, ginekološki), slobodan tekst, nijedan nije unapred upisan. Ukinut konzilijum ne prima nove slučajeve, a
  njegovi raniji sastanci ostaju.
- **„Konzilijum ▾” → „Za konzilijum…”** (patolog, administrator): otvoren, sačuvan slučaj se prijavljuje za
  konzilijum i datum sastanka, uz pitanje ili napomenu po želji. Slučaj može biti na više konzilijuma i sastanaka.
- **Prozor „Konzilijum…”**: izbor konzilijuma i datuma (i spisak sastanaka sa slučajevima); slučajevi sastanka sa
  organom, dijagnozom, pTNM / stadijumom, ključnim markerima, pitanjem i zaključkom. Dodavanje po PH broju,
  uklanjanje, redosled (Gore / Dole), pitanje, „Zaključak…”; dvoklik otvara slučaj (po uobičajenom pravilu ko sme da
  ga otvori). „Štampaj listu…” i „Sačuvaj PDF…” – „Lista za konzilijum”.
- **Lista za konzilijum**: PH broj, hospitalni ID pacijenta, organ, dijagnoza, pTNM / FIGO stadijum i ključni markeri
  (ER, PR, HER2, HER2 ISH, Ki-67, MMR, PD-L1, p16 iz sinoptičkog izveštaja i biomarkerskih dodataka, inače iz
  imunohistohemije; i ostali markeri koje prate „Stope pozitivnosti”), samo iz sačuvanih vrednosti – gde šablon nema
  polje, ostaje prazno. Nepotpisani slučajevi su označeni „nije potpisano”. Bez imena pacijenata.
- **Zaključak konzilijuma** se upisuje po slučaju i sastanku i vidi se na slučaju (traka ispod ranijih nalaza) i na
  listi. Potpisani izveštaj se ne menja i zaključak se ne štampa na njemu. Slučaj sa upisanim zaključkom ne uklanja se
  sa sastanka dok se zaključak ne obriše.
- Lekar na specijalizaciji vidi konzilijume i zaključke, ništa ne menja i ne štampa; ostali nivoi ne vide ništa.
  Promene vide i ostali računari (osvežavanje uživo); prijava, uklanjanje, pitanje i zaključak upisuju se u istoriju
  slučaja. Bez promene šeme baze.

## v0.127.0 — Nuklearna medicina: trudnoća, ranija citologija, položaj čvora (2026-12-09)

Treće čitanje smernica (ETA, ESMO, ASCO, ATA, uključujući ATA 2026 za trudnoću). Sva nova polja su neobavezna i ne
sprečavaju potpisivanje; potpisani izveštaji se ne menjaju (pravila verzija 5).

- **Trudnoća i dojenje** (1. Indikacija): štiklovi „Trudnoća” (uz izbor trimestra) i „Dojenje”; štampaju se jednim
  redom samo kada su označeni. U trudnoći: napomena za nizak TSH kaže da je scintigrafija kontraindikovana i da važe
  vrednosti za trimestar; preporuke posle citologije ne pominju molekularno testiranje (nije validirano u trudnoći);
  kod Betezda V/VI operacija se može odložiti do posle porođaja; uz punkciju se navodi da se vreme punkcije dogovara
  s pacijentkinjom. Dojenje: pravila prekida dojenja posle scintigrafije (ATA 2026).
- **Ranija citologija (Betezda)** po čvoru, upisuje se ručno iz ranije dokumentacije i prenosi na sledeći pregled.
  Kod Betezda IV, V ili VI i rasta čvora za 3 mm ili više: indikovano hirurško lečenje (ATA 2025; ESMO 2019).
- **Položaj i žarišta** po čvoru („Uz traheju ili povratni nerv”, „Više žarišta”): posle Betezda V/VI aktivno
  praćenje se tada ne nudi i navodi se zašto.
- **Nizak TSH**: napomena dodaje „ponoviti određivanje”.

## v0.126.0 — Nuklearna medicina: druga provera prema smernicama (2026-12-09)

Druga, nezavisna provera pravila za štitastu žlezdu prema smernicama (EU-TIRADS 2017, ETA 2023, ACR TI-RADS 2017,
ATA 2015, Betezda 2023). Potpisani izveštaji se ne menjaju (pravila verzija 4).

- **Rast čvora** se računa iz nezaokruženih zapremina: mali čvorovi su ranije pogrešno ocenjivani (npr.
  5 × 5 × 5 → 6 × 6 × 6 mm, +73 %, nije bio „značajan rast”).
- **Dokazan rast menja preporuku EU-TIRADS** za čvor koji do sada nije punktiran: EU-TIRADS 5 do 10 mm – indikovana
  punkcija; EU-TIRADS 2–4 – „razmotriti punkciju”.
- **Topao čvor** visoko suspektnog izgleda (EU-TIRADS 5 ili sumnja na ekstratireoidno širenje): „razmotriti
  punkciju” (ETA 2023); ostali topli čvorovi kao ranije.
- **Posle citologije (samo na ekranu)**: drugi nedijagnostički nalaz (Betezda I) i drugi nalaz Betezda III daju
  sledeći korak prema kategoriji EU-TIRADS; Betezda II uz EU-TIRADS 3 ili 4 – kontrolni ultrazvuk za 3–5 godina.
- **Suspektan limfni čvor**: najsuspektniji čvor naveden u preporuci za limfne čvorove više nema liniju praćenja,
  već „Punkcija – videti preporuku za limfne čvorove”; kod povišenog kalcitonina ispirak igle je za kalcitonin.
- **Anehogen** se bira samo kod cističnog ili spongiformnog čvora; **izrazito hipoehogen** mešovit, pretežno solidan
  čvor je EU-TIRADS 4 (EU-TIRADS 2017: „samo solidan”).
- **PET-CT**: linija navodi uslov ACR (očekivano normalno trajanje života).
- **Deca**: dve nove linije za izbor – Betezda V ili VI (hirurško lečenje) i benigni solidan čvor veći od 40 mm.
- **Citološki šabloni**: napomene („ⓘ Napomena B”) ne prikazuju rizik maligniteta dok je podešavanje
  administratora „rizik maligniteta” isključeno (podrazumevano); uključeno – kao ranije.

## v0.125.0 — Nuklearna medicina: provera prema najnovijim smernicama ETA, ATA i ACR (2026-12-07)

Provera svih pravila prema najnovijim izdanjima (decembar 2026): EU-TIRADS 2017 i ETA 2023 i dalje važe (nema
EU-TIRADS 2.0), ACR TI-RADS 2017 nije menjan, ATA 2015 je i dalje smernica ATA za čvorove (ATA 2025 je samo za
karcinom). Ispravke i dopune:

- **ACR: 3 boda za ivicu samo kod očigledne invazije** okolnih struktura („Definite extra-thyroidal extension”);
  sumnja (izbočenje, prekid, naleganje) zadržava bodove same ivice. EU-TIRADS se ne menja (punkcija bez obzira na
  kategoriju).
- **EU-TIRADS 5, čvor 5–10 mm uz traheju**: „Punkciju razmotriti” i kada čvor naleže na traheju (ETA 2023).
- **Posle citologije (samo na ekranu)**: kod čvora 5–10 mm uz Betezda V/VI, bez suspektnih limfnih čvorova i bez
  ekstratireoidnog širenja, i uz Betezda IV kod EU-TIRADS 5, navodi se i mogućnost aktivnog praćenja (ETA 2023);
  dva benigna nalaza istog čvora: „ponovna punkcija nije potrebna”; ACR TI-RADS za punktiran čvor upućuje na
  citološki nalaz.
- **ATA 2015 na ekranu**: obrazac suspektnosti (visoka, srednja, niska, vrlo niska, benigni) i granica za punkciju
  iz istih štiklova – samo na ekranu, ne boduje se i ne štampa; kada štiklovi ne odgovaraju jasno obrascu, red se
  ne prikazuje.
- **Laboratorijski nalazi, napomene na ekranu**: TSH ispod referentnog opsega bez scintigrafije – „scintigrafija pre
  punkcije”; povišen kalcitonin – niska kategorija TIRADS ne isključuje medularni karcinom, vrednost potvrditi
  (ETA 2026). Bez graničnih vrednosti u pg/mL; ništa se ne štampa.
- **Indikacija „Fokalno nakupljanje na PET-CT”**: čvor veći od 10 mm – punkcija bez obzira na kategoriju (ACR).
- Dopunjena objašnjenja polja (najsumnjivija ivica, spongiforman sastav, rep komete u solidnom tkivu, speckle).

Nalazi potpisani po ranijim pravilima računaju se kao pri potpisu (verzija pravila 3). Bez promene šeme baze.

## v0.124.0 — Nuklearna medicina: više delova žlezde, zapremina čvora, laboratorijski nalazi (2026-12-07)

Ultrazvuk štitaste žlezde, četiri dopune koje je tražio Bojan:

- **Više trećina i režnjeva za jedan čvor**: „Režanj” i „Trećina režnja” su sada polja za štikliranje – čvor može
  zauzeti dve trećine, ceo režanj ili celu žlezdu. Štampa spaja delove: „Desni režanj, srednja i donja trećina”,
  „Ceo desni režanj”, „Desni režanj, donja trećina, i istmus”, „Cela štitasta žlezda”. Šema boji svaki zauzeti
  deo; Ctrl + klik na šemi dodaje (ili uklanja) deo izabranom čvoru. Stari nalazi s jednom vrednošću otvaraju se s
  tim jednim poljem štikliranim i štampaju se kao ranije.
- **Položaj u bilo kojoj kombinaciji** (prednji, zadnji, lateralni, medijalni), štampa „prednji i lateralni deo”.
  Nijedno pravilo ne čita položaj (naleganje na traheju je posebno polje), pa se preporuke ne menjaju.
- **Zapremina čvora** iz tri promera (elipsoid, π/6 × AP × T × L) u ml i mm³, npr. „1,13 ml (1 131 mm³)”: na
  ekranu ispod veličine i u štampi uz veličinu; isto za prethodni pregled, s promenom zapremine u procentima. I
  zapremina režnjeva i ukupna zapremina prikazuju se u ml i mm³. Jedna formula u programu (i za pravilo rasta).
- **Laboratorijski nalazi (po potrebi)**: TSH, fT4, fT3, tireoglobulin, kalcitonin, anti-TPO, anti-Tg, TRAb –
  vrednost, jedinica, datum. Administrator u „Referentni opsezi…” (traka Nuklearne medicine) upisuje opsege svoje
  laboratorije (granica može ostati prazna; program ne izmišlja granice), dodaje, preimenuje, isključuje i ređa
  analite. Vrednost van opsega označava se sama („iznad/ispod referentnog opsega”, u štampi ↑/↓); bez opsega
  lekar štiklira „van referentnog opsega” i može upisati opseg kao tekst. Prihvataju se decimalni zarez i
  „<0,01” / „>1000”. Jedinica i opseg čuvaju se u nalazu, pa kasnija promena opsega ne menja sačuvan ni potpisan
  nalaz. Vrednosti ne menjaju kategoriju ni preporuku. Prazni redovi se ne štampaju.

Potpisani nalazi se ne menjaju. Bez promene šeme baze.

## v0.123.0 — Sva pravila ACR TI-RADS i EU-TIRADS (2026-12-07)

Nuklearna medicina, ultrazvuk štitaste žlezde: dodato sve što izvori (EU-TIRADS 2017, ETA 2023, ETA 2013,
ACR TI-RADS 2017) definišu, a program do sada nije imao. Bez procenata rizika i bez šifara MKB-10, kao i do sada.

- **Oblik „Viši nego duži”**: kada je AP promer veći od longitudinalnog (AP/L > 1), red „Oblik” predlaže
  „Viši nego duži” – obeležje visokog rizika samo za EU-TIRADS; ACR TI-RADS ga ne boduje (boduje samo „Viši nego
  širi” na poprečnom preseku). Predlog „Viši nego širi” (AP/T > 1) ima prednost. Ništa se ne štiklira samo; šema
  poprečnog preseka pokazuje i AP/L.
- **Ekstratireoidno širenje je posebno polje** (Ne / Sumnja – izbočenje, prekid ili naleganje na kapsulu /
  Očigledna invazija): nepravilna ivica uz širenje ostaje obeležje visokog rizika za EU-TIRADS, ACR boduje ivicu 3,
  punkcija se preporučuje bez obzira na kategoriju. Stari nalazi sa „Ekstratireoidno širenje” kao ivicom čitaju se
  kao ranije.
- **Prethodne kategorije**: „Preuzmi čvorove iz prethodnog pregleda” prenosi i prethodnu kategoriju EU-TIRADS i
  nivo ACR TI-RADS; ako je nivo ACR sada viši: „sledeći ultrazvuk za godinu dana” (ACR).
- **Novo u obrascu**: „Može se ponovljivo meriti na kontrolama” (čvor TR5 od 5–9 mm), „Tireoglosalni kanal”,
  oznaka „Nivoi II–VI pregledani, bez suspektnih limfnih čvorova” – uz čvor EU-TIRADS 4 ili 5 kod odraslih pregled
  limfnih čvorova je obavezan (lista „Nedostaje” ga traži).
- **Samo na ekranu**: savet posle potpisane citologije pod oznakom Betezda (npr. EU-TIRADS 5 i benigna citologija:
  ponoviti punkciju u roku od 3 meseca), uz svaki red izvor; obeležja koja kod EU-TIRADS 4 smanjuju ili povećavaju
  rizik (kategorija se ne menja). Ne štampa se.
- **Dopune izračuna**: potpuno kalcifikovan čvor (makrokalcifikacija) = EU-TIRADS 3; tačkasti fokusi u pretežno
  spongiformnom čvoru nisu mikrokalcifikacije; limfni čvor sa hilusom, ali okrugao, procenjuje lekar; preporuka za
  suspektan limfni čvor navodi „citologija i tireoglobulin iz ispirka igle”; mali čvor EU-TIRADS 5: posle 2 godine
  bez promena kontrole mogu biti ređe. Nova objašnjenja uz ivicu, ehogenost, elastografiju i izbor čvorova za opis.
- **Potpisani nalazi se ne menjaju**: nalaz potpisan pre ove verzije zadržava svoj izračun i tekst. Bez promene
  šeme baze.

## v0.122.9 — Brže otvaranje obrasca slučaja (2026-12-07)

- **Sledeći slučaj istog protokola otvara se odmah**: obrazac koji je već napravljen koristi se ponovo, umesto da
  se pravi iz početka. Pre učitavanja novog slučaja svako polje se vraća tačno u stanje novog obrasca (odgovori,
  brojevi raspona, imunohistohemija, prikaz, zaključano ili ne, predlozi, upozorenja, oznake, diktat, poništavanje
  izmena, pomeranje i kursor), tako da ništa od prethodnog pacijenta ne može ostati. Na probnom računaru: dojka
  (breast_bmk) 1,5 s → 0,13 s, obdukcija (autopsy_adult) 5,0 s → 0,3 s. Čuvaju se obrasci poslednja tri protokola,
  pa je i povratak na prethodni protokol oko tri puta brži.
- **I prvo otvaranje je oko 35 % brže**: jedan filter događaja za ceo program umesto posebnih za zaključavanje
  posle neaktivnosti, nožnu pedalu, skener koda slučaja i Ctrl+Shift+G (rade isto kao do sada).
- Obrazac sa diktatom u toku se ne koristi ponovo, a ako ponovna upotreba iz bilo kog razloga ne uspe, pravi se nov
  obrazac kao ranije i to se upisuje u sinoptik.log. Bez promene šeme baze.

## v0.122.8 — Ažuriranje na računarima u dva dela (2026-12-07)

- **Nova verzija se na računaru raspakuje oko deset puta manje**: Python i Tesseract (oko 765 MB od 791 MB) se na
  svakom računaru raspakuju samo jednom, u `verzije\_runtime\`, a svaka sledeća verzija sa istim delovima ih
  koristi preko čvrstih veza (hard link) i raspakuje samo sam program. Na pravim zip-ovima v0.122.3 i v0.122.4:
  druga verzija upisuje 73 MB umesto 791 MB, raspakivanje traje 0,9 s umesto 5,5 s, a dve verzije na disku zauzimaju
  865 MB umesto 1.583 MB. Zip na GitHub-u i na serveru je isti kao do sada; računar ga i dalje kopira i proverava ceo.
- **Bezbedno kao i do sada**: zajednički deo se pre svake upotrebe proverava (svi fajlovi, iste veličine) i raspakuje
  ponovo ako nešto fali ili je promenjeno; gde veze nisu moguće (npr. disk koji nije NTFS), verzija se raspakuje cela
  kao ranije. Prelazak na novu verziju i vraćanje na prethodnu rade isto; starije verzije programa i `Sinoptik.bat`
  vide potpun folder. Brisanje stare verzije nikad ne dira zajednički deo; deo koji nijedna verzija više ne koristi
  se briše.
- **Nova verzija se priprema unapred**: kada administrator objavi novu verziju (bez prinudnog prelaska), program koji
  radi je tiho instalira u pozadini, sa niskim prioritetom, pa sledeće pokretanje samo pređe na nju. Prinudni
  prelazak radi kao i do sada.
- Prekinuta instalacija (program zatvoren usred kopiranja) više ne blokira sledeću instalaciju 15 minuta.

## v0.122.7 — Manji dnevnik promena slučajeva (2026-12-07)

- **Dnevnik promena (audit) zauzima oko tri puta manje mesta**: svako čuvanje slučaja upisuje u dnevnik ceo sadržaj
  obrasca, pa je dnevnik bio veći od samih slučajeva. Od ove verzije se novi zapisi čuvaju sažeto (zlib), u istoj
  koloni, bez promene šeme baze. Na probnoj bazi od 5.000 slučajeva (po dva čuvanja) dnevnik je sa 40,1 MB pao na
  12,6 MB. Manja baza znači bržu noćnu rezervnu kopiju i povraćaj.
- **Stari zapisi se nikad ne menjaju**: sve što je upisano ranije ostaje bajt po bajt kako je bilo i čita se kao i do
  sada. Kratki zapisi (npr. „saopšteno”) ostaju običan tekst.
- „Istorija izveštaja” čita stare i nove zapise na isti način. Zapis koji ne može da se pročita i dalje se prikazuje,
  sa datumom i korisnikom, uz oznaku „nečitljiv zapis”, i beleži se u dnevnik programa; nikad se ne sakriva.
- „Uvezi lokalnu bazu…” prenosi zapise dnevnika nepromenjene, u kom god obliku da su.

## v0.122.6 — Ispravljen test sličica fotografija (2026-12-07)

- Samo test, bez promene programa: test sličica makroskopskih fotografija iz v0.122.5 je na sporom Windows računaru
  nastavljao pre nego što su sličice stigle (smatrao je ikonu „fajl” sličicom), pa je jednom pao i zip za v0.122.5
  nije napravljen. Test sada čeka pravu sličicu fotografije. v0.122.6 ima isti program kao v0.122.5.

## v0.122.5 — Sličice makroskopskih fotografija na ovom računaru (2026-12-07)

- **Sličice fotografija se čuvaju na ovom računaru**: fotografija koja je jednom prikazana više se ne preuzima sa
  deljenog foldera kada se slučaj ponovo otvori (ni posle ponovnog pokretanja programa, ni na „Osveži”). Zamenjena ili
  izmenjena fotografija (druga veličina ili vreme) sama dobija novu sličicu. Sličice su u lokalnom kešu programa
  (pored sličica preparata), imena fajlova nisu brojevi slučajeva; ništa se ne piše na deljeni folder.
- **Promena fotografija na drugom računaru**: spisak fotografija otvorenog slučaja ostaje na ekranu (i izabrana
  fotografija i položaj), preuzimaju se samo nove ili izmenjene fotografije, a uklonjene nestaju. Kada se promena ne
  tiče otvorenog slučaja, spisak se ne dira. Dodele, upozorenja provere organa i oznaka crteža „✎” vide se odmah.
- Pregled fotografije u punoj veličini i dalje otvara originalni fajl.
- Keš ne raste bez granice: pri pokretanju se brišu sličice koje nisu korišćene 90 dana, a ako ih je i dalje više od
  200 MB, brišu se najstarije dok ne ostane 150 MB. Bez promene šeme baze.

## v0.122.4 — Manje mrežnog saobraćaja pri objavljivanju indeksa preparata (2026-12-07)

- **Prolaz bez promena**: kada prolaz indeksiranja ništa ne promeni u fajlu indeksa, računar koji indeksira više ne
  pravi kopiju indeksa niti računa njegov kontrolni zbir; samo upisuje da je proverio (vreme provere se i dalje vidi).
- **Serija skeniranih preparata**: dok stižu novi preparati, indeks preparata se objavljuje ostalim računarima
  najviše jednom u 10 minuta, a odmah čim prolaz ne nađe ništa novo (serija je gotova). Novi preparat se na ostalim
  računarima i dalje pojavi sam, najkasnije oko 12 minuta posle skeniranja. Prolaz zatražen sa drugog računara
  („Indeksiraj ponovo”) i ponovno čitanje nalepnica objavljuju se odmah. Indeksiranje se **ne pauzira**.
  Fotografije se objavljuju kao i do sada.
- **Bez ponovnog čitanja preko mreže**: objavljena kopija se više ne čita nazad (proverava se samo njena veličina).
  Svaki računar proverava kontrolni zbir (SHA-256) onoga što preuzme i nikad ne stavlja oštećenu kopiju – zadržava
  indeks koji ima. Računar koji dva puta zaredom nađe isti oštećen objavljeni fajl traži da se indeks objavi ponovo,
  i računar koji indeksira to uradi pri sledećem pogledu.
- Provera organa (obuka) koristi objavljeni indeks fotografija samo kada odgovara svom pečatu, inače indeks ovog
  računara. Bez promene šeme baze.

## v0.122.3 — Pozadinski poslovi ustupaju mesto radu ljudi (2026-12-07)

- **Računar za skenirane preparate (Storage PC)**: čitanje nalepnica preparata koristi dva jezgra procesora umesto
  svih, a program bez prozora (indeksiranje) radi u pozadinskom režimu Windows-a (niži prioritet procesora, diska i
  memorije); u otvorenom programu nit koja čita nalepnice radi isto tako, a Tesseract se pokreće ispod normalnog
  prioriteta, kao GLM-OCR. SlideViewer tako brže dobija preparate sa tog računara. Indeksiranje se **ne pauzira** i
  radi u svako doba kao i do sada. U `sinoptik.log` posle svakog prolaza stoji koliko sekundi traje jedan preparat.
- **Diktiranje**: modeli za diktiranje (oko 2,5 GB memorije) učitavaju se tek kada se uđe u polje sa diktiranjem ili
  pritisne „Diktiraj”, a ne pri svakom otvaranju slučaja, i oslobađaju memoriju posle 20 minuta bez diktiranja. Prvo
  diktiranje posle učitavanja ne gubi prve reči: snimanje teče dok se model učitava. Prikaz teksta uživo koristi pola
  jezgara procesora; konačni prepis je isti kao do sada.
- **Podsetnici** se upisuju u bazu jednom po slučaju i pravilu, a ne pri svakoj pauzi u kucanju.
- **Rezervna kopija na početku dana** pravi se u pozadini: prozor ostaje upotrebljiv, a baza se kopira u delovima
  da bi drugi računari mogli da čuvaju za to vreme (ako drugi računari stalno upisuju, kopija se završi u jednom
  koraku kao ranije). Provera kopije je ista kao do sada; neuspela kopija se javlja u statusnoj traci kao ranije.
  Kopija prekinuta zatvaranjem programa ili gašenjem računara nikada ne izgleda kao ispravna kopija. Rezervna kopija
  pri zatvaranju programa i noćna kopija rade kao ranije. Bez promene šeme baze.

## v0.122.2 — Brži spisak slučajeva i tabla laboratorije na deljenoj bazi (2026-12-06)

- **Spisak slučajeva** i brojevi radnih lista čitaju novi indeks umesto cele tabele slučajeva: na bazi od 60.000
  slučajeva jedno osvežavanje spiska čita 0,2 MB umesto 615 MB (administrator), odnosno 0,8 MB umesto 62 MB (patolog);
  brojevi radnih lista 6,5 MB umesto 62 MB. Na deljenoj bazi to je saobraćaj mreže pri svakom osvežavanju. Spisak je
  isti kao ranije (slučajevi istog vremena izmene uvek u istom redu).
- Polje za pretragu spiska čeka kratku pauzu u kucanju (0,3 s) pre nego što pretraži; tekst koji postavi program
  (sačuvana lista, skener) pretražuje odmah.
- Spisak se više ne čita ponovo svakog minuta: osvežava se kao i do sada pri svakoj izmeni na bilo kom računaru, a
  minutna provera ga čita samo kada istekne zaključavanje računara koji je ostao bez mreže.
- **Tabla laboratorije**: kolona „Završeno” za jedan dan čita samo kartice tog dana (0,6 MB umesto 71 MB); pretraga po
  celom PH broju pamti nađene kartice dok se u registru nešto ne promeni.
- Prozori imidžinga i nuklearne medicine proveravaju izmene bez čitanja cele tabele.
- Indeksi se prave sami pri prvom pokretanju ove verzije (na bazi od 60.000 slučajeva jednom pročita oko 660 MB);
  bez promene šeme baze. Izgled i rad programa se ne menjaju.

## v0.122.1 — Program za instalaciju (.exe) za završenu verziju, na zahtev (2026-12-06)

- Kada se neka verzija proglasi **završenom**, u njen Release se pored zip-a može dodati
  `BRPIS-<verzija>-setup-win64.exe`: GitHub → Actions → „Windows .exe” → polje „verzija”. Obične verzije i dalje imaju
  samo zip; zip, njegovo ime i folder `BRPIS\` u njemu se ne menjaju.
- `.exe` se pravi od već objavljenog zip-a te verzije (isti fajlovi, bez modela za diktiranje) i pre otpremanja se na
  GitHub-u proba: instalacija, provera instalirane verzije, nadogradnja preko istog foldera, deinstalacija.
- Na računaru: bez administratorskih prava, folder `C:\BRPIS` ili stari folder programa. Ostaju `modeli\`,
  `sinoptik.ini`, `diktiranje_recnik.txt`, `diktiranje_uzorci\` i `verzije\`; baza, ključ, dnevnici i indeksi su van
  foldera programa i ne diraju se. Otvoren BRPIS se ne gasi (traži se da se zatvori). Prečica BRPIS na Desktop-u i u
  Start meniju. Nije potpisan: SmartScreen → „Više informacija” → „Ipak pokreni”. Uputstvo: `tools/exe/README.md`.
- Program se ne menja.

## v0.122.0 — Uvoz stare lokalne baze u bazu odeljenja (2026-12-06)

- **Podešavanje servera… → „Uvezi lokalnu bazu…”** (administrator): slučajevi sa računara koji su pre zajedničke baze
  radili svaki na svojoj prenose se u bazu odeljenja. Šifrovana stara baza otvara se ključem odeljenja, ključem pored
  nje ili svojim kodom za oporavak.
- Prvo **provera**: koliko slučajeva je novih, koliko ih već postoji isto (preskaču se) i koliko ih je u sukobu (isti
  broj sa drugačijim sadržajem ili broj unutar raspona). Ništa se ne upisuje dok se ne pritisne „Uvezi”.
- Na „Uvezi”: proverena rezervna kopija baze odeljenja, pa samo novi slučajevi sa svim zapisima (verzije izveštaja,
  dopune, istorija, nalozi laboratorije sa antitelima i rezultatima IHC, saopštenja, zadržavanja, RFZO, nalepnice,
  crteži na fotografijama), svaki slučaj u celosti ili nikako. Slučajevi u sukobu se ne upisuju ni ne menjaju – spisak
  („Sačuvaj spisak sukoba…”) se rešava ručno.
- Autor bez naloga dobija isključen nalog; postojeći nalozi se ne menjaju. Podešavanja, zalihe, registri, snimci
  diktata i uputi imidžinga/nuklearne medicine se ne uvoze (provera ih navodi).
- Stara datoteka se ne menja (radi se na privremenoj kopiji, i nadogradnja starije baze); ponovni uvoz ne menja ništa.
  Bez promene šeme baze. Uputstvo: `docs/PILOT.md`, odeljak 3a.

## v0.121.0 — Server baze: šifrovanje čuva snimke diktata, druga kopija, vraćanje sa kodom, „Podešavanje servera…” (2026-12-06)

**Premeštanje i šifrovanje baze**
- „Premesti bazu u deljeni folder” i „Šifruj bazu” sada prenose i ono što je pored baze: snimke diktata (ponovo
  šifrovane novim ključem i proverene **pre** nego što se baza premesti – ako nešto ne prođe, sve ostaje kakvo je
  bilo), model provere organa (`modeli\organi\`) i modele diktata (`diktat_modeli\`). Ranije su posle šifrovanja
  postojeći snimci diktata postajali nečitljivi. Snimak koji je čekao na drugom računaru otvara se i čuva novim
  ključem kad stigne na server.
- Stara nešifrovana datoteka `*_premestena_*.db` i stari folderi brišu se sami posle **14 dana**, pri pokretanju
  administratora na tom računaru (zapis u logu); datum piše u poruci posle premeštanja.
- Kopije pred nadogradnju pored baze: ostaju najnovije 3, nijedna mlađa od 14 dana se ne briše.

**Rezervne kopije**
- **Drugi folder za kopije** (Rezervne kopije → „Drugi folder…”, npr. deljeni folder na drugom računaru): svaka
  proverena kopija se kopira i tamo i proverava. Neuspeh ne zaustavlja rad – administrator dobija upozorenje pri
  sledećem pokretanju, a noćna kopija red `UPOZORENJE` u logu.
- Šifrovana baza više ne piše nedeljni izvoz izveštaja kao običan tekst: izvoz ide šifrovan u rezervnu kopiju
  (`izvestaji.sifrovano`). Nešifrovan izvoz je samo ručna radnja administratora („Izvezi čitljive izveštaje…”, uz
  upozorenje). Nešifrovana baza radi kao ranije.
- **Vraćanje sa kodom za oporavak:** prvo pokretanje → „Vrati bazu iz rezervne kopije” (novi ili zamenjen računar),
  a za administratora „Vrati iz datoteke…” (bilo koji .zip, npr. sa USB-a). Postojeća baza se uvek prvo sačuva.

**Podešavanje servera**
- Podešavanja → **„Podešavanje servera…”**: svi koraci (baza na serveru, šifrovanje, kod odštampan i zaključan,
  kopije na drugom disku, noćni zadatak, drugi folder, provera mreže, nadogradnja u toku) sa stanjem sada; dugme
  „Odštampaj kod…” i dugmad koja otvaraju postojeće prozore. Uputstvo: `docs/PILOT.md`, odeljak 3a.

## v0.120.2 — Windows testovi na GitHub-u u četiri dela istovremeno (2026-12-06)

- GitHub Actions (Windows): testovi se dele po fajlovima u 4 dela koji rade istovremeno, svaki na svom runner-u;
  posle njih se proverava da je svaki test pokrenut tačno jednom, pa se pravi i proverava zip. Cela Windows provera
  sa zip-om trajala je 30,5 minuta (ranije samo testovi 90 do 120 minuta: disk runner-a uspori kad se dugo piše).
- Posao sa zip-om sme da traje 240 minuta (bilo 150). Program se ne menja.

## v0.120.1 — Brži Windows testovi na GitHub-u (2026-12-06)

- GitHub Actions (Windows): privremeni fajlovi testova (test baze, SQLite) idu na disk D: runner-a umesto na C:.
  Na C: je svaki upis u bazu bio oko 18 puta sporiji, pa su Windows testovi za v0.117.0 trajali 116 minuta
  (na Linux-u 6). Isti 262 testa: 11,8 minuta na C:, 3,2 minuta na D:. Program se ne menja.

## v0.120.0 — Punkcija dojke samo u citologiju dojke, korelacija citologija – histologija (2026-12-06)

**Punkcija dojke sa uputnice centra za snimanje**
- Uputnica za punkciju dojke (FNA) povezuje se samo sa šablonom **Citologija dojke** (Jokohama sistem); „Otvori
  slučaj po uputnici” odmah bira taj šablon, a centar za snimanje na uputnici za FNA ne nudi drugi protokol.
- Slučaj koji je pre ove verzije povezan sa uputnicom za FNA, a ima drugi šablon, nikad se ne blokira.

**Korelacija citologija – histologija**
- Pri potpisu histološkog slučaja BRPIS nudi potpisane citološke nalaze istog pacijenta (samo po ID-u pacijenta) i
  istog organa, potpisane najviše 12 meseci pre otvaranja slučaja. Spisak organa je u `sinoptik/data/cyto_histo.json`;
  serozne i druge tečnosti se ne uparuju same.
- Ocene: Saglasno, Manja razlika, Veća razlika, Nije uporedivo; za razlike je razlog obavezan. Ništa nije unapred
  izabrano.
- „Kasnije” potpisuje bez ocene i par ostaje „Čeka”; ocenjuje se pri sledećem potpisu ili dugmetom „Oceni
  korelaciju…” na slučaju. Red sa ocenom vidi se na oba slučaja i ne štampa se.
- Administrator: Podešavanja → „Citologija – histologija…” (spisak sa ukupnim brojem i izvoz u Excel).
- Bez promene šeme (ostaje 22).
## v0.117.0 — Rotacija reagenasa, provera pravopisa, crtanje na fotografijama i registar hemikalija (2026-12-05)

- **Rotacija reagenasa procesora** („Rotacija reagenasa…”, administrator i Histolab): stanice svakog procesora
  tkiva (aparat sa stanicama iz „Aparati…”), granice po broju ciklusa, kaseta ili dana, dnevnik ciklusa i zamena koji
  se ne briše (otkazivanje je novi red), predlog rotacije po grupi stanica (prva se baca, ostale se pomeraju napred,
  poslednja je sveža), broj kaseta dana iz odštampanih nalepnica i izvoz u Excel.
- **Provera pravopisa bez interneta**: talasasto podvlačenje pogrešno napisanih reči u dugim poljima slobodnog
  teksta, u dodatku i u rezultatu ex tempore analize; desni klik daje predloge (prvo iz naših lista, zatim iz rečnika,
  meni se otvara odmah), „Dodaj u rečnik” (za celo odeljenje) i „Zanemari”. Rečnici: srpski latinica (LibreOffice,
  MPL-2.0) i engleski (SCOWL), uz reči šablona, spisak latinskih i medicinskih izraza i rečnik diktiranja. Tri
  prekidača: administrator (za sve), ovaj računar (za slabiji računar) i korisnik („Provera pravopisa” u meniju
  korisnika). Rečnici (oko 250 MB memorije) se učitavaju tek kad korisnik prvi put uđe u proveravano polje.
  Podešavanja → **„Rečnik odeljenja…”**: pregled, uklanjanje, uvoz i izvoz Excel-a. Ništa ne izlazi sa računara.
- **Crtanje na fotografijama makroskopije**: dvoklik na fotografiju otvara prozor za crtanje (linija, strelica,
  slobodna linija, pravougaonik, elipsa, tekst, oznaka kasete, lenjir u mm sa razmerom); crtež se čuva odvojeno od
  fotografije (fajl fotografije se nikad ne menja), „Sačuvaj kopiju sa crtežom…”.
- **Nožna pedala** („Nožna pedala…” u meniju korisnika, po računaru, isključena dok se ne podesi): jedan naučeni
  taster pokreće i zaustavlja diktiranje. Nije isprobano sa pravom pedalom.
- **Registar opasnih hemikalija** („Hemikalije…”, Laboratorija): hemikalije sa CAS brojem, GHS piktogramima, H i P
  oznakama (zvanični tekstovi Pravilnika), bezbednosni listovi (PDF) sa starošću, prijem, otvaranje, utrošak i
  predaja otpada (kategorije iz Kataloga otpada), lotovi i rokovi, brojač onoga što traži pažnju, izvoz u Excel.
  Merodavan je bezbednosni list dobavljača.
## v0.114.0 — Procedure (SOP) sa potpisom, verzije šablona i spoljašnja kontrola kvaliteta (EQA) (2026-12-06)

### Procedure (SOP): verzije i potvrda čitanja potpisom

- **„Procedure (N)”** na traci alata prozora koji program otvori: N je broj procedura čiju važeću verziju korisnik
  još treba da pročita i potpiše (dugme je upozoravajuće boje dok je N veće od nule). Kad prozor ima dugme
  „Pomoć ▾”, i u njegovom meniju je „Procedure (SOP)…”. Broj se osvežava sam, i kad se verzija doda ili potpiše na
  drugom računaru.
- Procedura ima šifru, naziv i oblast (prijem, makroskopija, histologija, IHH, citologija, ex tempore, bezbednost,
  opšte) i verzije. Verzija ima broj, datum „važi od”, dokument (PDF ili DOCX, čuva se u bazi odeljenja, šifrovan
  zajedno sa bazom), kratko „šta je novo” i publiku koja mora da je pročita (izabrani nivoi naloga i/ili radna mesta
  računara; ništa izabrano = svi).
- Procedure i verzije dodaje samo administrator. Nova verzija čini prethodnu **„zamenjenom”**; starije verzije
  ostaju u arhivi i uvek se mogu otvoriti, a ništa se ne menja i ne briše (to odbija i sama baza).
- Korisnik otvara dokument (privremena kopija, samo za čitanje, u programu računara za PDF/DOCX), pa pritiska
  **„Pročitao/la sam i razumeo/la”** i ponovo unosi svoju BRPIS lozinku; upisuju se korisnik, verzija i vreme.
- Administrator vidi za svaku verziju ko je potpisao, a ko nije („Ko je potpisao…”), za svakog korisnika šta nije
  potpisao („Po korisnicima…”) i sve to izvozi u Excel.
- Posle prijave nemodalni prozorčić navodi procedure za potpis („Otvori procedure” / „Kasnije”); ništa ne sprečava
  rad ni potpisivanje nalaza. Nema podataka o pacijentima.

### Verzije šablona: verzija svakog šablona i slučaja, potpisan izveštaj se ne menja

- Svaki šablon izveštaja dobija svoju verziju (izdanje iz šablona i otisak njegovog sadržaja: naslovi, odeljci,
  pitanja, odgovori, tekst, jedinice, šifre). BRPIS sam beleži svaku novu verziju (kada je prvi put viđena, verzija
  programa, računar) i čuva je, pa se bilo koje dve verzije mogu uporediti.
- Za svaki slučaj se pamti verzija šablona na početku rada i pri potpisu. Kad se otvori nepotpisan slučaj čiji je
  šablon u međuvremenu izmenjen, prikazuje se tiha napomena „Šablon je izmenjen od početka rada…” i dugme
  „Šta je promenjeno…”; ništa se ne briše i ništa ne sprečava rad.
- Pregled i „Kopiraj” potpisanog slučaja koriste sačuvan potpisan tekst kad se šablon promenio posle potpisa.
- Podešavanja ▸ „Verzije šablona…” (administrator): važeća verzija po šablonu, nepotpisani slučajevi na starijoj
  verziji, poređenje dve verzije i izvoz u Excel. U štampanom i kopiranom izveštaju nema novog teksta.

### Spoljašnja kontrola kvaliteta (EQA): registar šema i kola

- **„EQA…”** na traci table laboratorije (pored „Aparati…”); piše „EQA (N)…” kad N neposlatih kola ima rok u
  narednim danima (podešava administrator, podrazumevano 14) ili je rok prošao.
- Šeme (unapred upisano 9 čestih: NordiQC, UK NEQAS, QuIP, ESP, EMQN, GenQA, nacionalna šema – neaktivne dok ih
  administrator ne uključi) i kola: šifra kola, marker ili tema, datumi prijema, roka, slanja i rezultata, ocena
  (optimalno, dobro, granično, nezadovoljavajuće, bez ocene), komentar ocenjivača, protokol (antitelo, klon,
  razblaženje, platforma), odgovorna osoba i dokumenti.
- Kolo sa ocenom granično ili nezadovoljavajuće zatvara se tek sa uzrokom i korektivnom merom. Istorija promena
  se ne menja i ne briše.
- Registar sa filterima, spiskom kola kojima ističe rok, zbirom po godini i markeru i izvozom u Excel. Uređuju
  administrator i tehničari koje on odredi; nema podataka o pacijentima.
- Neusaglašenost otvorena iz kola EQA upisuje se sa izvorom **„EQA”**; spisak neusaglašenosti dobija filter
  „Izvor:” (stari upisi ostaju kakvi su bili).

- Bez promene šeme baze (nove tabele se prave same).
## v0.111.1 — Windows provera sme da traje 150 minuta (2026-12-06)

- GitHub Actions (Windows): posao sa testovima, prenosivom verzijom i proverom zip-a sme da traje **150 minuta**
  (bilo 90). Na main-u za v0.108.0 sami testovi su trajali 81 minut, pa bi sledeće verzije, sa još testova,
  bile prekinute pre zip-a.
- Testovi: prozori koje test ostavi otvorene skrivaju se odmah posle testa i brišu kad prođe 20 sekundi. Do sada
  su ostajali do kraja rada (do 2.676 prozora i 173.000 elemenata po radniku), pa je svaki sledeći test bio sporiji.
  Program se ne menja.

## v0.111.0 — Skeniranje nalepnice otvara slučaj, raniji nalazi pri potpisu, zalihe potrošnog materijala (2026-12-06)

Tri već testirane novine u jednoj verziji.

**Skeniranje nalepnice kasetice ili pločice (P9)**
- Kod sa nalepnice kasetice ili pločice (DataMatrix, štampa se od v0.37: broj slučaja, kalup i pločica) sada
  otvara slučaj čitačem u režimu tastature, bez klika u neko polje. Nalepnice se ne menjaju; stare nalepnice
  rade odmah.
- Polje **„Skeniraj ili upiši broj”** desno u statusnoj traci prozora za izveštavanje, table laboratorije i
  table Skenera; **Ctrl+K** stavlja kursor u njega, Enter otvara (npr. 1234/26, 1234/26-2 = kalup 2).
- **Izveštavanje:** slučaj se otvara kao kad se upiše broj (ista prava, pitanje posle skorašnjeg rada,
  nesačuvane izmene se čuvaju), pa se u listi **Preparati** izabere preparat skeniranog kalupa.
  **Makroskopija:** kursor ide na red tog kalupa u „Ključ kaseta”. **Tabla laboratorije i Citologija:**
  kartice tog slučaja i kalupa se uokvire i prikažu. **Skener:** uokviri se narudžbenica čije čitanje nalepnice
  ima taj broj; skeniranje nikad ne dodeljuje broj.
- Nepoznat kod ili slučaj koji korisnik ne može da otvori: samo jedan red „Nije pronađen slučaj za …”.
- Kod slučaja sa lista makroskopije radi kao do sada (v0.42).

**Raniji nalazi pri potpisu (P12)**
- Ispod „ID pacijenta” traka sa ranijim **potpisanim** slučajevima istog pacijenta (samo po ID-u pacijenta
  bolnice): PH broj, datum, protokol, dijagnoza; klik ih prikazuje samo za čitanje u kartici „Pacijent”.
  Tehničari je ne vide.
- Pri potpisu, posle saglasnosti ex tempore: vrednosti koje se ne slažu sa ranijim slučajem istog organa ili
  mesta (dojka biopsija/resekcija: tip, gradus, ER, PR, HER2, Ki-67; DCIS nuklearni gradus; citologija štitaste
  žlezde Betezda II/VI prema histologiji; benigno/maligno na istom mestu) navode se jednom; patolog može da
  štiklira „Provereno” sa kratkom napomenom. Potpis se nikad ne blokira.
- Administrator: Podešavanja → „Raniji nalazi – provereno…”: zapisi perioda sa izvozom u Excel i svako pravilo
  uključeno ili isključeno.

**Zalihe potrošnog materijala (L7)**
- Na tabli laboratorije **„Zalihe…”**: sav potrošni materijal, ne samo antitela – kategorija, jedinica, minimum,
  dobavljač, kataloški broj, mesto, lot i rok. Prijem, utrošak, otpis i popis; svako kretanje pamti ko i kada.
  Rad laboratorije se nikad ne blokira kad nečega nema.
- Spisak **„Ispod minimuma / ističe uskoro”** (rok koji podešava Administrator, podrazumevano 30 dana), uz
  upozorenja za antitela; brojač „Zalihe (N)…”. Izvoz zaliha i predlog narudžbine u Excel.
- Automatsko skidanje sa zaliha (IHC pločice, nalepnice poslate na štampač) je prekidač Administratora,
  podrazumevano isključen. Početni spisak: 12 kategorija i 41 stavka, sa količinom nula.

Nema promene šeme baze (ostaje 22).

## v0.108.0 — Oglasna tabla, stope pozitivnosti sa HER2-ultralow, podsetnici (druga grupa) i fiksacija tkiva dojke (2026-12-05)

### Oglasna tabla: obaveštenja odeljenja sa potvrdom čitanja

- **„Oglasna tabla (N)”** na traci alata prozora koji program otvori: N je broj nepročitanih obaveštenja; dugme je
  upozoravajuće boje dok je među njima neko obavezno. Kad prozor ima dugme „Pomoć ▾”, i u njegovom meniju je
  „Oglasna tabla…”. Broj se osvežava sam (i kad se obaveštenje objavi ili pročita na drugom računaru).
- Obaveštenje ima naslov, tekst, autora, vreme, publiku (svi, ili izabrani nivoi naloga i/ili radna mesta računara),
  rok „Važi do” (nije obavezan) i oznaku **„Obavezno pročitati”**. Piše administrator; čita svako kome je namenjeno.
- **„Pročitao/la sam”** upisuje ko je i kada pročitao. Autor i administrator vide ko je pročitao, a ko nije
  („Ko je pročitao…”), sa izvozom u Excel.
- Posle prijave nemodalni prozorčić navodi nepročitana obavezna obaveštenja („Otvori oglasnu tablu” / „Kasnije”);
  ništa ne sprečava rad ni potpis.
- Obaveštenje se posle objave ne menja: autor ga **povlači** (ostaje u arhivi, sa razlogom) ili objavljuje
  **ispravku**, koja povlači staro. Povučena i istekla obaveštenja ostaju u arhivi i ne broje se kao nepročitana.
- Arhiva sa pretragom po reči i filterima Nepročitana / Obavezno pročitati / Moja. U uređivaču stoji napomena da se
  ne upisuju ime pacijenta ni broj istorije, samo PH broj.

### Stope pozitivnosti IHH markera i HER2-ultralow

- **„Stope pozitivnosti…”** (dugme u prozoru narudžbenica Laboratorije; administrator i patolozi): udeo pozitivnih
  rezultata prediktivnih i prognostičkih markera, samo za potpisane slučajeve. Rezultat se uzima iz odgovora
  protokola (i dodataka sa biomarkerima), pa iz redova imunohistohemije po nazivu antitela; jedan rezultat po slučaju
  i markeru, odgovor protokola ima prednost.
- Markeri: ER i PR, Ki-67 u opsezima od 5 % (dojka, NET, limfomi), gradus NET, MMR (svaki protein i bilo koji
  gubitak), HER2 (dojka, želudac, ostalo; kategorije low, ultralow, pozitivan), PD-L1 TPS i CPS, ALK, ROS1, pan-TRK,
  BRAF V600E, klaudin 18.2, FRα, c-MET, CD20, CD30, SSTR2, ER/PR endometrijum, p53, p16, MYC+BCL2, IDH1, H3 K27M,
  ATRX, BAP1, SDHB, INI1.
- Filteri: period (mesec, kvartal, godina, po izboru) i lokalizacija ili protokol; trend za 12 perioda; izvoz u Excel
  (Pregled, Kategorije, Trend). Nema brojeva po osobi.
- Administrator uključuje i isključuje markere (podrazumevano svi), zadaje očekivani opseg (period van opsega se samo
  označi) i dodatne nazive antitela.
- **HER2-ultralow**: u protokolima dojke „0+” se sada zove „Negativan (skor 0, ultranizak – HER2-ultralow)”, a obična
  0 „… bez bojenja” (stari sačuvani odgovori se čitaju isto). Red HER2 u „Imunofenotipu” slučaja dojke dobija
  neobavezan HER2 skor (0, 0 ultranizak, 1+, 2+, 3+) koji se štampa u redu izveštaja.

### Podsetnici, druga grupa

- 12 novih pravila u `sinoptik/data/podsetnici.json`, sva **isporučena isključena**; administrator uključuje svako
  posebno (Podešavanja ▸ Podsetnici…): HER2 IHH granični → ISH; DCIS → ER; NSCLC → PD-L1; neskvamozni NSCLC → ALK i
  ROS1; adenokarcinom želuca / ezofagogastričnog spoja → MMR i PD-L1; serozni karcinom ili karcinosarkom endometrijuma
  → HER2; melanom ≥ pT3b ili pozitivni limfni čvorovi → BRAF V600E; NET (želudac, pankreas, duodenum/ampula,
  jejunum/ileum, apendiks, kolorektum) → Ki-67; HGSC jajnika → BRCA; endometrioidni / svetloćelijski karcinom jajnika
  → MMR; GIST (nije SDH-deficijentan) → PDGFRA/KIT; anaplastični karcinom štitaste žlezde → BRAF V600E.
- Šest novih panela antitela upisuje se jednom.

### Fiksacija tkiva dojke (ASCO/CAP)

- Protokoli dojke (biopsija i resekcija invazivnog karcinoma, DCIS, biomarkeri): polje iznad obrasca za vreme
  vađenja tkiva, stavljanja u formalin i vađenja iz formalina („Sada” za svako); upisuje svako ko sme da menja slučaj
  (i tehničar na makroskopiji). Prva dva vremena dolaze iz povezane uputnice Centra za imidžing dok se ne upišu u
  slučaju.
- Hladna ishemija (do 60 min) i trajanje fiksacije (6–72 h) prema ASCO/CAP; administrator uključuje proveru i menja
  granice. Vreme koje nedostaje, nije ispravno ili je van granica: red u traci podsetnika i rečenica u upozorenju pri
  potpisu; potpis se nikad ne sprečava.
- Rečenica o fiksaciji je deo potpisanog izveštaja samo kad su upisana sva tri vremena; napomena o ER/PR/HER2 samo
  kad je vreme van granica.

- Bez promene šeme baze (šema ostaje 22; nove tabele se prave same).
## v0.105.0 — Laboratorija: temperature, verifikacija lotova antitela i neusaglašenosti (2026-12-05)

### Temperature (L4)

- **„Temperature…”** na tabli laboratorije: jedan prozor sa današnjim mernim mestima radnog mesta korisnika
  (frižideri, zamrzivači, termostat za parafin, vodeno kupatilo, prostorije) i po jednim poljem za broj. Vreme i
  korisnik se čuvaju sami. Današnje merenje može da se ispravi; prethodna vrednost ostaje zapisana.
- Vrednost van dozvoljenog opsega se boji bojom upozorenja i traži kratku **„Preduzeta mera”** (spisak koji uređuje
  administrator, ili slobodan tekst). Ništa drugo ne blokira.
- Na traci table **„Temperature: N nije upisano”** dok današnja merenja nisu upisana (bez iskačućih prozora).
- Administrator: **„Merna mesta…”** – naziv ili aparat sa spiska „Aparati…”, vrsta, radno mesto (Histolab,
  Imunolab, Citologija, Makroskopija), dozvoljeni opseg u °C (za prostoriju i vlažnost u %), merenje radnim danima,
  svaki dan ili jednom nedeljno, povlačenje iz upotrebe. Merenje pamti opseg koji je tada važio.
- **Mesečni list** po mernom mestu ili po radnom mestu: dani i vrednosti, redovi van opsega sa merom, dani bez
  upisa, ispravke; štampa, PDF, izvoz u Excel i potpis **„Pregledao/la”** (administrator).

### Verifikacija lotova antitela (L2)

- Novi lot antitela (Podaci antitela, uvoz iz Excela ili novo polje „Novi lot” pri prijemu u „Potrošnja antitela”)
  počinje kao **„Nije verifikovan”**; lotovi koji su već bili u upotrebi kada ova verzija prvi put otvori bazu su
  **„Ranije u upotrebi”** (bez upozorenja).
- Zapis po lotu: datum, kontrolno tkivo / blok, poređenje sa prethodnim lotom (da/ne), rezultat (zadovoljava / ne
  zadovoljava), razblaženje i protokol, ko je radio, komentar. Upisuje Imunolab ili administrator → **„Čeka
  potvrdu”**; potvrđuje patolog ili administrator koji nije upisao → **„Verifikovan”**. „Ne zadovoljava” →
  **„Ne koristiti”** odmah.
- Administrator za svako antitelo bira „Zahteva verifikaciju lota” (podrazumevano uključeno za sva).
- Upozorenja, nikad ne blokiraju: redovi u „Na bojenju…”, IHC kartica, **„Verifikacija lotova: n”** na tabli
  Imunolaba, red ispod reda imunohistohemije kod patologa. Patolog u meniju Laboratorija vidi **„Verifikacija
  lotova (n)…”** samo dok nešto čeka njega.
- Prozor **„Verifikacija lotova…”**: spisak za period i izvoz u Excel (red po lotu, pločice obojene njime i koliko
  pre potvrde).

### Neusaglašenosti (L5)

- Nova evidencija **Neusaglašenosti** (L5): vrsta, gde se desilo (Imunolab, Histolab, Citologija, Makroskopija,
  Prijem materijala, Spoljašnji materijal, Drugo), PH broj, blok i pločica (bez imena pacijenta i matičnog broja),
  kratak opis i šta je odmah preduzeto; kasnije uzrok i korektivna mera; status otvoreno / zatvoreno; ko je upisao i
  kada, ko je zatvorio i kada.
- Brz upis tamo gde se radi: **desni klik na karticu** table laboratorije, dugme **„Upiši kao neusaglašenost…”** na
  kartici „Nije moguće” (razlog se prepisuje), **„Neusaglašenost…”** u prozoru makroskopije i u prijemu
  spoljašnjeg materijala. Polja su popunjena iz onoga na čemu se radi; klik na vrstu odmah upisuje (dva klika).
  Upis nikada ne zaustavlja rad.
- **„Neusaglašenosti…”** na tabli laboratorije (administrator vidi broj otvorenih) i u meniju Laboratorija:
  filteri po periodu, vrsti, mestu i statusu, otvorene prve; tehničar vidi svoje radno mesto i zajednička mesta,
  administrator sve. Uzrok i korektivnu meru upisuje laboratorija, zatvara administrator.
- Statistika po vrsti, po mestu i po mesecima za izabranu vrstu, izvoz u Excel (spisak i zbirovi). Nikakva
  statistika po osobi – ovo je evidencija grešaka u procesu, ne ocena rada.
- Spisak vrsta uređuje administrator (dodaj, preimenuj, obavezan razlog, van upotrebe, redosled).

Bez promene šeme baze: nove tabele (`temp_points`, `temp_readings`, `temp_signoffs`, `ab_lot_checks`,
`nonconformances`, `nc_kinds`) prave se same pri pokretanju.

## v0.102.0 — Broj fragmenata na preparatu, izmenjeni izveštaj „Prethodno izvešteno kao” i RFZO šifra pregleda (2026-12-05)

**Broj fragmenata na preparatu (I2)**
- Računar koji indeksira preparate prebroji komade tkiva na skenu male uvećanja svakog novog preparata (nikad puna
  rezolucija, jedan preparat odjednom). Broj se poredi sa makroskopskim opisom: po kalupu iz „Ključ kaseta”
  („1 – 3 fragmenta”, „K2: 2 isečka”, A1…An), inače „Broj delova tkiva” ili jedan jasan broj u opisu kad broj ima
  jedan kalup; raspon brojeva koristi opis svog broja.
- Ispod preparata u „Preparati” i u pregledu preparata: **„Fragmenti: opis 3, preparat 2”**, u boji upozorenja samo
  kad je na preparatu manje fragmenata nego u opisu. Umnožak (više preseka) je u redu, više je samo informacija.
  Nejasan opis („multipli”, „nekoliko”, „do 3”), ex tempore i nesiguran kalup se ne porede. Ništa se ne blokira.
- Administrator: **Podešavanja ▸ Broj fragmenata na preparatima…** (uključeno, najmanji fragment u mm², upozorenje i
  kad je više, stari preparati, ponovno brojanje). Broje se preparati skenirani od prvog dana brojanja.

**Izmenjeni izveštaj (P4)**
- Potpis izmenjene verzije koja se razlikuje od poslednje potpisane traži **vrstu izmene**: Izmena dijagnoze,
  Ispravka podataka, Dopuna, Ispravka teksta (za prve dve obavezan kratak razlog). „Odustani od potpisa” ostavlja
  slučaj nepotpisan.
- Izveštaj pod redom „IZMENJENI IZVEŠTAJ” štampa „Vrsta izmene: … · datum · potpisnik”, a za izmenu dijagnoze
  **„Prethodno izvešteno kao: …”** iz sačuvane prethodne verzije (inače „Izmenjeni delovi: …”). Isti tekst vide
  centar za imidžing i Nuklearna medicina.
- Administrator: **Podešavanja ▸ Izmenjeni izveštaji…** (period, zbir po vrsti, izvoz u Excel, isključivanje reda
  „Prethodno izvešteno kao”). Dodaci su nepromenjeni.

**RFZO šifra pregleda (4c)**
- Traka **„RFZO pregled”** ispod zaglavlja slučaja: jedna ili više šifara pregleda za svaki PH broj („Potvrdi
  predlog”, „Dodaj šifru…”, „Ukloni ▾”). Izbor iz svih 361 RFZO šifre, pretraga po bilo kojoj reči ili delu reči bez
  obzira na velika slova i kvačice; predlozi (★) iz šablona, procedure, mesta i vrste uzorka, oznake na posudi,
  makroskopskog opisa i ranijih izbora za isti šablon. Raspon brojeva: red za ceo raspon unosi se jednom.
- Šifre pregleda ulaze u list „RFZO usluge” i u „RFZO unos” (šifra + količina); list pokazuje brojeve „bez šifre
  pregleda”, dvoklik otvara izbor. Novo RFZO radno mesto „Patohistološki pregled”; citološke šifre ostaju Citologiji.
- Administrator: kartica „Predlozi pregleda” (reči za organe, šabloni, dodela šifara). Ništa ne blokira potpis.

Bez promene šeme (nove tabele slide_fragments, report_amendments i rfzo_pregled, CREATE TABLE IF NOT EXISTS).


## v0.99.0 — Radne liste i „Na čekanju”, Biblioteka fraza, Prijavi grešku, bez PDF-a na štampi (2026-12-05)

**Radne liste i status „Na čekanju”**
- Iznad liste slučajeva **„Radne liste:”** sa brojem slučajeva u svakoj: Čeka imunohistohemiju, Nacrti stariji od
  N dana (svaki korisnik bira svoj N, podrazumevano 7), Hitno (otvorene hitne narudžbenice laboratoriji i hitne
  narudžbenice za skener čija nalepnica glasi na broj slučaja), Čeka spoljašnju konsultaciju, Na čekanju, Moji
  slučajevi. Liste uvek ostaju u okviru slučajeva koje korisnik inače vidi.
- Meni **⋯**: „Sačuvaj kao radnu listu…” (izabrana lista + tekst pretrage), Preimenuj, Obriši. Sačuvane liste vidi
  samo onaj ko ih je napravio.
- **„Na čekanju…”** u traci alata: patolog, lekar na specijalizaciji i administrator stavljaju sačuvan, nepotpisan
  slučaj na čekanje uz razlog sa spiska (za „drugo” obavezna napomena) i skidaju ga. Oznaka NA ČEKANJU pored broja
  slučaja i ⏸ u listi; istorija se čuva. Potpisivanje nikad nije blokirano: slučaj se pri potpisu sam skida sa
  čekanja („automatski pri potpisivanju”). Administrator uređuje razloge u Podešavanja → „Razlozi za „Na čekanju”…”.

**Biblioteka fraza**
- Sopstvene i zajedničke fraze (Moje, Grupa organa, Odeljenje) u Makroskopskom i Mikroskopskom opisu: kartica
  „Fraze” u „✎ Predlog…”, umetanje na mesto kursora, desni klik „Sačuvaj kao frazu…”.
- Predloge za grupu organa i odeljenje odobrava administrator (Podešavanja → „Biblioteka fraza…”); uvoz i izvoz u
  Excel.

**Prijavi grešku**
- **Pomoć ▾** u svakom prozoru i **Ctrl+Shift+G**: „Prijavi grešku…” sa opisom, slikom prozora (može se isključiti)
  i podacima koje program sam dodaje (verzija, radno mesto, korisnik, računar, vreme, poslednji redovi dnevnika).
  Ništa se ne šalje van bolnice; slika ostaje u bazi odeljenja.
- „Moje prijave grešaka…” za korisnika; administrator: „Prijave grešaka…” sa statusom, napomenom i izvozom.

**Štampa**
- Nalepnice, uputnica za biopsiju (imidžing) i uputnica za FNA (nuklearna medicina) više se ne čuvaju kao PDF;
  uklonjeno „Štampaj makroskopski opis…”; „Štampa ▾” se ne prikazuje kada nema stavki.

Bez promene šeme baze (ostaje 22; nove tabele se same prave).


## v0.97.0 — Citologija: svi preostali citološki šabloni i veza sa ginekološkim protokolima (2026-12-05)

- Grupa **„Citologija”** u izboru protokola sada ima svih 12 šablona. Novih 10:
  - **grlić materice** i **anus** (Betezda sistem 2014: NILM, ASC-US, ASC-H, LSIL, HSIL, karcinom; kod grlića i
    glandularne kategorije AGC, AIS, adenokarcinom);
  - **urin** (Pariski sistem 2022), **pljuvačne žlezde** (Milanski sistem 2023, I–VI sa IVA/IVB);
  - **dojka** (Jokohama sistem 2020) i **limfni čvor, slezina i timus** (SZO 2024);
  - **pluća** i **pankreas i žučni putevi** (SZO 2022), **meka tkiva** (SZO 2026);
  - **druge tečnosti i likvor** (nedijagnostički, negativno, atipično, suspektno, maligno).
- Kao i do sada: kategorija je obavezna, podkategorije se pojavljuju samo uz svoju kategoriju, nalaz ne sadrži
  rizik maligniteta ni MKB-10 šifre (dve postavke administratora ostaju podrazumevano isključene).
- **„Preuzmi iz citologije”** u CAP protokolima jajnika/jajovoda/peritoneuma, materice i sarkoma materice: dugme
  pored pitanja o peritonealnoj tečnosti (ispirku) uzima rezultat citološkog nalaza seroznih tečnosti istog
  pacijenta i nudi ga kao predlog. Polje se menja tek kada ga patolog prihvati; ništa se ne upisuje samo.
- **Nuklearna medicina, deca, Betezda III/IV:** preporuke prema ETA (2022) i prema ATA (2015) su sada dva
  odvojena reda za štikliranje; lekar bira jednu ili obe (ništa nije unapred štiklirano). Obe zajedno se štampaju
  kao u v0.93.1, naslov jednom i dva reda ispod. Nalazi sačuvani u v0.93.1 ostaju kakvi su.
- Bez promene baze.


## v0.95.0 — RFZO unos u BIRPIS jedna po jedna i kalupi i pločice iz odštampanih nalepnica (2026-12-05)

- **„RFZO unos”** (dugme u prozoru „RFZO usluge…”): mali prozor koji stoji iznad BIRPIS-a. Za svaki slučaj stavlja
  na klipbord šifru, pa količinu, pa sledeću šifru; tehničar u BIRPIS-u samo ponavlja Ctrl+V. Šifra se skida sa liste
  tek kada je zaista nalepljena u prozor BIRPIS-a; nalepljena negde drugde ostaje, a prozor to kaže. „Preskoči”,
  „Vrati poslednju” i F8 („Kopiraj sledeću”). Kada je lista slučaja prazna, slučaj se označava kao uneto u BIRPIS.
  Administrator u „RFZO šifre…” → „BIRPIS” upisuje tekst iz naslova prozora BIRPIS-a (podrazumevano „BIRPIS”),
  po želji i ime programa, i bira da li se posle šifre lepi i količina.
- **Kalupi i pločice iz odštampanih nalepnica:** svaka kasetica odštampana u BRPIS-u daje L025555 (Makroskopija),
  svaka HE pločica L026534 i svako specijalno bojenje svoju šifru (Histolab). Ponovna štampa iste nalepnice se ne
  broji dva puta. Nalepnice odštampane pre ove verzije se ne broje; lista kaže od kog dana su brojevi potpuni.
- Narudžbenice „n nivoa” i „nastaviti niz” više nemaju svoju šifru (pločice se broje preko nalepnica), osim ako im
  administrator ne da šifru.

## v0.94.0 — RFZO usluge: šifre po radnim mestima i lista za unos u BIRPIS (2026-12-05)

- Novi prozor **„RFZO usluge…”** (Laboratorija; tehničar i administrator): za izabrano radno mesto i dan ili period,
  po PH broju i ID-u pacijenta, RFZO L-šifre i količine za unos u BIRPIS. Bez cena. Izvoz u Excel i štampa.
- Šifre se računaju iz onoga što BRPIS već beleži: svaka linija antitela završene IHC narudžbenice (ER, PR, HER2,
  PD-L1, Ki-67, ALK, ROS1 i četiri MMR antitela L025179, ostala L029587), Prekalupljivanje L025620 po kalupu,
  ex tempore L026542, spoljašnji materijal (Revizija L010888, Konsultacija i Drugo mišljenje L026567 sa kalupima,
  L026559 samo sa pločicama).
- **„Označi kao uneto u BIRPIS”** pamti ko je i kada uneo šifre slučaja; kasnija promena (novo antitelo, otkazana
  narudžbenica) pojavljuje se među **ispravkama**.
- Administrator u **Podešavanja → „RFZO šifre…”** bira koje šifre koristi svako radno mesto (Makroskopija,
  Histolab, Imunolab, Citologija, Ex tempore, Spoljašnji materijal, Obdukcije i nova koja doda) i menja šifru svakog
  događaja. Spisak od 361 šifre je RFZO cenovnik laboratorijskih usluga, oblast X, bez cena.


## v0.93.1 — Nuklearna medicina: kod dece obe preporuke za Betezda III/IV (2026-12-05)

- Kod pacijenta mlađeg od 18 godina red preporuke **„Neodređena citologija (Betezda III ili IV)”** sada daje obe
  preporuke, jednu ispod druge, svaku sa izvorom: **prema ETA (2022)** ponovljena FNA posle 6 meseci, a ako je nalaz
  ponovo neodređen, dalji postupak dogovoriti na multidisciplinarnom konzilijumu; **prema ATA (2015)** kod većine
  čvorova prednost ima hirurgija (lobektomija sa istmusektomijom) u odnosu na ponovljenu FNA. Isto u spisku za
  štikliranje, u tekstu izveštaja, na štampi i u PDF-u. Nema podešavanja koje bira jednu od njih.
- Punoletstvo ostaje od navršenih 18 godina. Kod odraslih se ništa ne menja.

## v0.93.0 — BRPIS i u imenu foldera u zip-u (2026-12-05)

- Folder **u zip-u** prenosive verzije sada se zove **BRPIS** (ranije Sinoptik). Ime samog zip fajla ostaje
  `Sinoptik-<verzija>-portable-win64.zip`, pa svi računari i dalje sami primaju nove verzije (starter folder u
  zip-u nalazi po sadržaju, ne po imenu).
- **Ko raspakuje zip ručno:** novi folder se zove BRPIS; iz starog foldera se prenose isti fajlovi kao i do sada
  (modeli\, sinoptik.ini, diktiranje_recnik.txt, diktiranje_uzorci\). Postojeći folder (npr. Desktop\Sinoptik),
  prečica, Sinoptik.bat i zakazani zadaci ostaju kako jesu.
- „Objavi ovu verziju” pakuje u isti folder BRPIS. GitHub Release se zove **„BRPIS <verzija>”**.

## v0.92.0 — Histolab: kontrole specijalnih bojenja i dnevna HE kontrola (2026-12-05)

- **„Kontrole bojenja…”** sada ima i Histolab: specijalna bojenja (npr. PAS, Giemsa) idu u turu bojenja kada
  se završe; kontrola po bojenju (pozitivna, negativna, komentar), „Ponoviti” na kartici kada kontrola ne prođe.
- Administrator u „Analize…” uključuje ili isključuje kontrolu za svako bojenje (kolona „Kontrola bojenja”).
- **Kartica „HE kontrola”**: dnevna HE kontrola po stainer aparatu (u redu / nije u redu, komentar), istorija
  i izvoz u Excel. Tehničar koji ima obe laboratorije bira laboratoriju u prozoru.
- Bez promene šeme baze (nove tabele se same prave).

## v0.91.0 — Imunohistohemija: ture bojenja i kontrole (2026-12-05)

- **„Kontrole bojenja…”** na tabli Imunolaba: **tura bojenja** = dan + stainer + tura; pločice ulaze u turu na
  „Na bojenju…”, a klon i lot antitela se u tom trenutku pamte uz pločicu.
- **Kontrole samo za ER, PR, HER2 i PD-L1**: pozitivna i negativna kontrola, kontrolno tkivo i komentar;
  dugme **„Sve kontrole u redu”**.
- **Neuspela kontrola**: „Ponoviti” na kartici i u prozoru; „Na bojenju ponovo” vezuje novu turu za staru.
- Patolog vidi stanje kontrole na redu imunohistohemije (samo na ekranu, nikada ne blokira potpisivanje).
- Izvoz u Excel: „Kontrole bojenja” i „Pločice po lotu”; pretraga po lotu.
- Bez promene šeme baze (nove tabele se same prave).

## v0.90.0 — Podsetnici: dodatne analize koje dijagnoza traži (2026-12-04)

- Traka **„Podsetnik”** iznad obrasca: kada odgovori u obrascu ispune pravilo (npr. karcinom kolona → MMR,
  karcinom dojke → ER, PR, HER2, Ki-67, karcinom želuca → HER2, orofarinks → p16), lekar vidi šta se preporučuje i
  izvor preporuke. Dugmad: **„Naruči”** (popunjava traku „Dodatna obrada materijala” imunohistohemijom i antitelima
  panela; narudžbenica se šalje kao i do sada), **„Već urađeno”** i **„Nije potrebno”** (kratak razlog).
- Pre prikaza se gledaju narudžbenice ovog slučaja i drugih slučajeva istog pacijenta: ako je analiza već
  naručena ili urađena (npr. na ranijoj biopsiji), podsetnik to kaže („već urađeno na <PH broj>”) i ne traži klik.
- Pri potpisu: neodgovoreni podsetnici u jednom upozorenju; **nikad ne blokiraju** potpis.
- Administrator (Podešavanja ▸ Podsetnici…): svako pravilo uključeno ili isključeno za odeljenje i paneli antitela
  (MMR = MLH1, PMS2, MSH2, MSH6 itd.). Pravila su u `sinoptik/data/podsetnici.json`.
- Nove tabele (`ab_panels`, `case_reminders`) prave se same pri pokretanju; verzija šeme baze se ne menja.

## v0.89.0 — Nuklearna medicina, deo 4: Betezda citologija štitaste žlezde po uputnici (2026-12-04)

- Kartica **„Nuklearna medicina”** desno u prozoru za izveštavanje: uputnice za punkciju pacijenta i potpisani
  nalazi štitaste žlezde sa dijagramom (patolog i administrator; kao „Radiologija”). **„Novi slučaj po uputnici”**
  otvara slučaj **Štitasta žlezda – citologija (Betezda 2023)** sa brojem (PH) upisanim pri prijemu na Citologiji
  i popunjava vrstu uzorka (punkcija pod ultrazvukom ili palpacijom), režanj, najveći prečnik, nalaz ultrazvuka i
  kliničke podatke. Nikad procenat rizika (ROM) ni MKB-10 šifru.
- U prozoru Nuklearne medicine: faza slučaja pod karticom čvora, **kategorija Betezda** kao oznaka na kartici čvora
  i u spisku pregleda, a posle potpisa (Finalizuj) ceo potpisani nalaz u kartici **„Citologija”** (samo za čitanje).
  Pre potpisa se nalaz ne vidi.
- Bez ROM-a i bez MKB šifara.

## v0.88.1 — Tekstovi licenci u prenosivoj verziji (2026-12-04)

- **Folder `licence\` u zip-u**: tekstovi licenci delova programa koje su napisali drugi, preuzeti od samih autora
  bez izmena: Qt (LGPL-3.0, GPL-2.0, GPL-3.0), Mesa llvmpipe, FFmpeg i biblioteke u paketu av (x264, x265, dav1d,
  Opus, libvpx, SVT-AV1, libvmaf, libvpl, libwebp, zlib, GCC runtime, winpthreads), CTranslate2 sa NVIDIA cuDNN i
  Intel OpenMP, SQLCipher, SQLite, OpenSSL, tokenizers, FlatBuffers i Python. `MODELI.txt` navodi modele koji se
  preuzimaju posebno, njihove licence i skupove podataka. Licence iz samih Python paketa kopiraju se u
  `licence\paketi\`, a `licence\SADRZAJ.txt` (pravi se pri svakom build-u) navodi deo programa, verziju, licencu i
  fajl. U programu se ništa ne prikazuje (bez ekrana „Izvori i licence”). Provera prenosive verzije proverava folder.

## v0.88.0 — Ex tempore i definitivna dijagnoza: ocena saglasnosti (2026-12-04)

- Pri potpisu redovnog slučaja povezanog sa ex tempore slučajem patolog bira ocenu: **Saglasno** (jedan klik,
  unapred izabrano), **Odloženo**, **Manja razlika** ili **Veća razlika** (za razlike je obavezan razlog).
  „Odustani od potpisa” vraća slučaj bez potpisa. Ocena se upisuje tek kad je slučaj potpisan.
- Ex tempore bez redovne obrade zatvara se dugmetom **„Bez daljeg materijala”**; ako materijal ipak dobije redovan
  broj, ocena pri potpisu tog slučaja zamenjuje zatvaranje.
- Ocena se vidi na oba slučaja; svaki upis ide u istoriju izmena oba slučaja. Nalaz se ne potpisuje ponovo.
- Administrator (Podešavanja ▸ Ex tempore – saglasnost…): spisak za period, zbir po ocenama i izvoz u Excel
  (list „Zbir”). Zapis je za kvalitet rada odeljenja (akreditacija), nije drugo mišljenje.
- Bez promene šeme baze (nova tabela se pravi sama).

## v0.87.0 — „Saopšteno”: kome je, kada i kako saopšten nalaz (2026-12-04)

- **„Saopšteno…”** na traci alata i kartica **„Saopšteno (n)”** desno: patolog ili specijalizant upisuje kome je
  nalaz saopšten (ime i uloga, padajući spisak najčešćih), način (telefon, lično, drugo), vreme, da li je
  ponovljeno („read-back”) i da li je osoba dobijena. Vrste: hitan, neočekivan, ex tempore, drugo. Zapisi se ne
  menjaju i ne brišu; svaki upis ide u istoriju izmena. Revizija nalaza se ne menja.
- Oznaka **„Hitan/neočekivan nalaz”** na slučaju: pri potpisu takvog slučaja bez saopštenja program pita
  „Upiši saopštenje / Potpiši bez toga / Odustani” (nikad ne blokira). Posle potpisa ex tempore nalaza nudi upis.
- U pregledu i kopiranom nalazu (ne u bazi) red **„Nalaz saopšten: kome, datum i vreme, način”** – administrator
  ga uključuje i bira vrste (Podešavanja ▸ Saopštenja nalaza…).
- Administrator: spisak saopštenja za period i izvoz u Excel.
- Bez promene šeme baze (nove tabele se prave same).

## v0.86.1 — Windows provera sme da traje 90 minuta (2026-12-04)

- GitHub Actions (Windows): posao sa testovima, prenosivom verzijom i proverom zip-a sme da traje **90 minuta**
  (bilo 50). Na sporom runner-u testovi traju i 46 minuta, pa je provera v0.86.0 prekinuta tokom provere zip-a
  i Release je čekao ponovno pokretanje. Program se ne menja.

## v0.86.0 — Nuklearna medicina, deo 3: uputnica za punkciju (FNA) i prijem na Citologiji (2026-12-04)

- **„Uputnica za punkciju (FNA)…”** na kartici čvora u prozoru Nuklearne medicine (specijalista i administrator;
  specijalizant ne): broj **NM-nnnn/yy** po godini, vođenje, igla, broj prolaza, razmazi i fiksacija, ispirak /
  tečna citologija / ćelijski blok, izgled aspirata, vreme punkcije i klinički podaci preuzeti iz čvora (oba
  sistema, bez procenta rizika). Protokol patologije je stalan: **Štitasta žlezda – citologija (Betezda 2023)**.
- **Štampa**: A4 uputnica sa bar kodom ID pacijenta i nalepnica 56 × 30 mm za kutiju sa razmazima; PDF.
- Pod karticom čvora: faza uputnice (Popunjeno – čeka punkciju, Punktirano – čeka prijem, Primljeno) i šta
  citologija ima. **Hitno** stavlja i skida samo patolog ili administrator.
- **Prijem samo na Citologiji**: „Prijem razmaza NM…” na tabli Citologije – skeniran ID ili broj NM-…, broj
  razmaza, **broj slučaja (PH)** i lozinka tehničara. Uputnica se povezuje sa slučajem (slučaj sme biti samo
  Betezda citologija štitaste žlezde), a razmazi dobijaju karticu u „Primljeno”. Administrator može poništiti
  pogrešan prijem (i vezu).
- Bez ROM-a i bez MKB šifara.

## v0.85.0 — Raspon brojeva, deo 4: fotografije i preparati po broju (2026-12-04)

- **Fotografije i preparati slučaja sa rasponom** (npr. 11123-11128/26) prikazani su pod svakim brojem: naslov
  broja iznad sličica, brojevi raspona u zaglavlju. Starije fotografije bez broja stoje pod **„Ceo raspon”**.
- **PC za makroskopiju**: dok je otvoreno polje opisa jednog broja, nova fotografija sa stola ide samo tom broju.
- Bez promene šeme baze slučajeva (broj se beleži samo u bazi fotografija odeljenja, sama se dopunjuje).
- Test „Hitno” više ne pada kada se pokrene preko ponoći (dan zamrznut za ceo test).

## v0.84.0 — Citologija: treća laboratorija (2026-12-04)

- **Nova laboratorija „Citologija”** pored Imunolaba i Histolaba: nalog tehničara citologije, sopstvena tabla sa
  kolonama **Primljeno**, **Bojenje – u radu** i **Predato patologu** (iste kartice i dugmad kao u drugim
  laboratorijama). Administrator ima izbor „Sve laboratorije”; tehničar „Imunolab i Histolab” ne vidi citologiju.
- **„Prijem citološkog uzorka…”** na tabli: PH broj, odakle (Nuklearna medicina, Centar za imidžing dijagnostiku,
  drugo odeljenje), materijal, broj razmaza, broj uputnice – kartica odmah ide u „Primljeno”.
- **Aspiracija tankom iglom iz Centra za imidžing dijagnostiku**, primljena na „Prijem biopsija…” sa PH brojem,
  sama dobija karticu u Citologiji; hitna uputnica daje hitnu karticu.
- Analize za lekare (npr. ćelijski blok) laboratorija dodaje sama u „Analize…”; na narudžbenici i kartici takve
  analize piše **„Razmaz”** umesto „Kalup”.
- Bez promene šeme baze.

## v0.83.0 — Raspon brojeva, deo 3: broj iz raspona na narudžbenicama laboratorije (2026-12-04)

- **Narudžbenica za slučaj sa rasponom** (npr. 11123-11128/26) bira **broj** na koji se odnosi: u traci
  „Dodatna obrada materijala”, na papirnoj uputnici i na nalepnici; podrazumevan je prvi broj.
- **Kalup je jedinstven po broju**: A1 broja 11123/26 i A1 broja 11124/26 su različiti kalupi.
- Broj se vidi na kartici laboratorije, u pretrazi table i u imunohistohemiji („A1 (11124/26)”).
- **Šema baze 22** (kolona lab_orders.num); starija baza se sama dopunjuje pri pokretanju.

## v0.82.0 — Raspon brojeva, deo 2: diktiranje, Predlog i makroskopski list po broju (2026-12-03)

- **Svaki broj raspona** (npr. 11123-11128/26) ima u Makroskopskom opisu svoje polje sa **diktiranjem** i
  **„✎ Predlog…”**. Slučaj sa jednim brojem ostaje isti.
- **Učenje**: diktat i potpisani tekst svakog polja uče se posebno, za svoj broj (bez promene šeme).
- **„Štampaj makroskopski opis…”**: za raspon po jedan list za svaki broj, u jednoj štampi, svaki sa kodom svog
  broja; Fiksacija, Uradio/la i elementi protokola na svakom listu.
- **Izvoz** (JSON, HL7, NAACCR): makroskopski opis svakog broja, sa njegovim brojem.

## v0.81.0 — Nuklearna medicina, deo 2c: limfni čvorovi, šema, štampa i PDF, deca (2026-12-03)

- **Limfni čvorovi vrata**: nivo, strana, veličina i izgled sa sličicama; procena se računa po ETA 2013 (lekar može
  izabrati drugu). Suspektan limfni čvor daje jednu preporuku (punkcija limfnog čvora i najsuspektnijeg čvora).
- **Kartica „Šema”**: crtež štitaste žlezde i crtež vrata; „Postavi klikom” postavlja izabrani čvor (režanj, trećina)
  ili limfni čvor (nivo, strana), klik na oznaku ga bira, „Prikaži na šemi” na svakoj kartici; poprečni presek čvora.
- **Štampa i PDF** za specijalistu i administratora (specijalizant ih ne vidi).
- **Deca (mlađi od 18 godina)**: napomena na vrhu, kategorije samo kao opis, preporuke P1–P9 za štikliranje, ništa
  unapred štiklirano.
- **„Preuzmi čvorove iz prethodnog pregleda”**: isti brojevi i mesta iz poslednjeg potpisanog izveštaja pacijenta,
  prethodna veličina za procenu rasta; obeležja se opisuju iznova.

## v0.80.0 — Nuklearna medicina, deo 2b: nivo naloga, radno mesto i prozor (2026-12-03)

- **Novi nivo naloga „Lekar nuklearne medicine”** i nova uloga računara **Nuklearna medicina (ultrazvuk štitaste
  žlezde)**. Lekar nuklearne medicine posle prijave dobija samo prozor Nuklearne medicine; specijalizant ga dobija
  na računaru sa tom ulogom. Administrator ga otvara iz prozora za izveštaje („Nuklearna medicina…”).
- Prozor je kao BI-RADS prozor: levo pregledi (pretraga po ID pacijenta), u sredini izveštaj (ID pacijenta, datum,
  lekar, sistem koji se štampa) i obrazac čvorova, svako polje sa svojim komentarom, svaka opcija sa sličicom i ACR
  bodovima; desno tekst izveštaja i šta još nedostaje.
- Specijalizant piše nacrt, potpisuje samo specijalista ili administrator; specijalizant ne štampa. Izveštaj
  štampa EU-TIRADS, ACR TI-RADS se računa i prikazuje pored. Bez procenta rizika i bez MKB šifre.
- Limfni čvorovi vrata, crteži, štampa i PDF, delovi obrasca za decu i preuzimanje čvorova iz prethodnog pregleda
  dolaze u sledećem delu.

## v0.79.0 — Nuklearna medicina, deo 2a: sličice, crteži štitaste žlezde i vrata (2026-12-03)

- **Gradivni delovi prozora Nuklearne medicine** (sam prozor dolazi u sledećem delu): male sopstvene sličice uz svaku
  opciju obrasca (sastav, ehogenost, oblik, ivica, ehogeni fokusi, limfni čvor), nacrtane iz boja teme, bez slika i
  bez ičega preuzetog iz ACR ili EU-TIRADS tablica.
- Crtež štitaste žlezde spreda (desni režanj pacijenta levo, istmus, trećine režnja): klik postavlja čvor, oznake su
  numerisane, veličine po najvećem prečniku i obojene po kategoriji sistema koji se štampa. Crtež vrata sa nivoima
  limfnih čvorova I–VI na obe strane. Poprečni presek čvora (širina i AP) pokazuje proveru „viši nego širi“.
- Štampa: preporuka sistema koji se ne štampa (npr. ACR linija na izveštaju samo sa EU-TIRADS) štampa se bez oznake
  sistema, a sačuvana linija oznaku zadržava. Štampaju samo specijalista i administrator (specijalizant ne štampa).
- Nove boje teme za sličice (svetla i tamna tema), sa proverom kontrasta.

## v0.78.0 — Potpisan izveštaj patologije vidljiv u Centru za imidžing dijagnostiku (2026-12-03)

- **Centar za imidžing dijagnostiku vidi ceo potpisan izveštaj patologije** slučaja povezanog sa njegovom uputnicom
  (Bojan, 2. decembar: „vidi naš ceo izveštaj kada uradimo Finalizuj”). Pod uputnicom je deo „Patologija – potpisan
  izveštaj (samo čitanje)”, sa svim potpisanim dodacima i dugmetom za kopiranje teksta. Nacrt se nikada ne prikazuje;
  dok se izveštaj ne potpiše, piše zašto ga još nema. Ostali slučajevi pacijenta ostaju skriveni.
- Dok se izveštaj menja, vidi se poslednja potpisana verzija. Izveštaj otvoren radi dopune se pre toga čuva (tabela
  `released_reports`), pa objavljen rezultat nikada ne nestaje; „Ranije verzije ▾” pokazuje zamenjene potpisane verzije.
- Vide ga radiolog i administrator (opcija „Patologija” u prozoru Centra za imidžing dijagnostiku).
- **„Novi slučaj po uputnici ▾”** u kartici Radiologija: novi slučaj počinje protokolom koji je predložio radiolog
  (biopsija dojke bez predloga počinje kao biopsija invazivnog karcinoma) i povezuje se sa uputnicom pri čuvanju.
- Bez promene baze: tabela `released_reports` se pravi pri prvoj upotrebi.

## v0.77.0 — Veza uputnice sa slučajem: biopsije dojke samo po CAP protokolima biopsije dojke (2026-12-03)

- **Uputnica Centra za imidžing dijagnostiku se povezuje sa slučajem koji na nju odgovara.** Veza se pravi na
  prijemu u laboratoriji (upisan broj slučaja PH; ako slučaj još nije unet, veza čeka prvo čuvanje slučaja sa tim
  brojem) ili iz prozora za izveštavanje, u kartici Radiologija („Poveži sa ovim slučajem ▾”).
- **Biopsija dojke (core, vakuum, hirurška) se izveštava samo po dva CAP protokola biopsije dojke** (Bojan,
  2. decembar). Core limfnog čvora: CAP protokoli biopsije dojke ili obrazac limfnog čvora. Punkcija (FNA) dojke za
  sada bez ograničenja, dok šablon citologije dojke (Yokohama) ne bude u programu.
- Ograničenje važi pri svakom čuvanju slučaja, u svakom prozoru i na svakom računaru: slučaj povezan sa takvom
  uputnicom ne može da se sačuva sa drugim protokolom. Slučaj sa više uputnica mora da odgovara svakoj od njih.
- Na uputnici se predlog protokola patologije za biopsiju dojke ograničava na iste protokole.
- Bez promene baze: tabela `order_cases` se pravi pri prvoj upotrebi.

## v0.76.0 — Nalepnice preparata: šest čitanja (original i crno-belo) (2026-12-03)

- **Sva tri programa čitaju i originalnu i crno-belu sliku nalepnice** (RapidOCR, Tesseract i GLM-OCR): šest čitanja
  po nalepnici. Crno-bela slika je ista obrada kao od v0.66 (redovi nalepnice očišćeni od mrlja, koda i ivica),
  sada je čitaju sva tri programa, ne samo Tesseract.
- **Novo pravilo odluke:** broj se prihvata kada ga pročitaju bar dva različita programa i kada je ispred svakog
  drugog broja – prvo po broju programa koji su ga pročitali, pa po broju čitanja. Dva čitanja istog programa
  (original + crno-belo) nikad nisu dovoljna. Neodlučeno (nijedan broj sa dva programa, ili dva broja jednaka) ide u
  Nerazvrstane; desni klik nudi prvo najverovatniji broj („Dodeli slučaju … (najviše čitanja)”), a dodeljuje ga osoba.
- RapidOCR i Tesseract čitaju odmah (četiri čitanja; preparat se razvrstava ako to pravilo već prođe), GLM-OCR čita
  obe slike kasnije u pozadini, kao i do sada, sa istim podešavanjima gde i kada radi. **Preparat razvrstan posle
  prva četiri čitanja GLM-OCR nikad ne premešta**; ako se šest čitanja ne slaže, preparat ostaje na slučaju sa
  oznakom ZA PROVERU (kada je jedan program na obe slike pročitao drugi broj).
- Svih šest čitanja se vidi u opisu preparata: „RapidOCR: 10926/26 Kalup 2 (c-b: 10926/26 Kalup 2) · …”.
- Ranije pročitane nalepnice se ne čitaju ponovo (ostaju po pravilu dva od tri); nove nalepnice i „Pročitaj ponovo”
  dobijaju šest čitanja. Isečci sa fotografija makroskopije ostaju na pravilu dva od tri.
- Izmereno na 102 probne nalepnice: brza čitanja 0,8 s → 1,3 s po nalepnici; 98/98 štampanih tačno, 0 pogrešnih.
- Bez promene baze: nove kolone u lokalnom indeksu preparata i u redu čekanja GLM-OCR dodaju se same.

## v0.75.0 — Nuklearna medicina, deo 1: EU-TIRADS i ACR TI-RADS (proračun i čuvanje) (2026-12-03)

- **Prvi deo novog radnog mesta Nuklearna medicina** (ultrazvuk štitaste žlezde): obrazac, proračun i čuvanje
  nalaza, bez prozora (prozor, uput za laboratoriju i veza sa citologijom štitaste žlezde dolaze u sledećim delovima).
- Jedan nalaz je jedan pregled cele štitaste žlezde, sa bilo kojim brojem čvorova i limfnih čvorova vrata. Jedan
  skup oznaka po čvoru daje oba sistema: **ACR TI-RADS** (bodovi, TR1–TR5) i **EU-TIRADS** (kategorija 1–5), sa
  preporukama za punkciju i kontrolu prema EU-TIRADS 2017, ETA 2023 i ACR TI-RADS 2017. Lekar potvrđuje kategoriju,
  a menja je samo uz pisani razlog (obe vrednosti ostaju u dnevniku).
- Suspektan limfni čvor daje jednu preporuku na nivou nalaza: punkcija limfnog čvora i najsuspektnijeg čvora.
- Deca (mlađi od 18 godina): napomena i preporuke prema smernicama ETA 2022 i ATA 2015, bez pragova za odrasle.
- **Bez rizika maligniteta i bez MKB-10 šifara** (Bojan, 2. decembar). Samo ID pacijenta iz bolnice, bez imena.
- Bez promene baze: tabele `nm_reports` i `nm_log` se prave pri prvoj upotrebi.

## v0.74.0 — Provera organa na fotografijama, deo 3: automatska ponovna obuka (2026-12-03)

- **Automatska obuka na Jakom računaru:** „Zakazi obuku provere organa.bat” (jednom, kao administrator) pravi zadatak
  „Sinoptik\Obuka provere organa” koji svako veče u 23:30 (posle obuke diktata u 22:00) obučava kada je na redu. U
  prozoru Provera organa: samo ručno / jednom nedeljno / na 14 dana (podrazumevano) / jednom mesečno, i „Zatraži obuku
  na Jakom računaru” sa bilo kog računara administratora. Dnevnik: `C:\ProgramData\Sinoptik\obuka_provere_organa.log`.
- Ponovna obuka ne može da pogorša proveru: svaka grupa ponovo prolazi ista pravila (dovoljno slučajeva i fotografija,
  najviše 2 % lažnih upozorenja); grupa koja više ne prolazi se isključi. Dnevnik i prozor kažu koje su grupe
  uključene ili isključene u odnosu na prethodni klasifikator.
- Prethodni klasifikator se čuva (`modeli\organi\organi.prethodni.json`); „Vrati prethodni klasifikator” ga vraća
  (i isto dugme vraća taj korak). Obuka koja ne uspe ili se prekine ostavlja klasifikator kakav je bio.
- Bez promene baze: samo podešavanja (`organ_check_interval_days`, `organ_check_last`, `organ_check_request`).

## v0.73.2 — SNOMED CT uklonjen iz programa (2026-12-03)

- **SNOMED CT više nije u programu.** Srbija nije članica SNOMED International-a, pa bi puna upotreba tražila
  godišnju licencu. Uklonjene su sve SNOMED šifre (77) iz netumorskih šablona, polje „SNOMED CT” iz sekcije šifara
  (sada „Šifre (MKB-10)”) i provera SNOMED identifikatora. **MKB-10 šifre i tekstovi dijagnoza ostaju isti.**
- Stari slučajevi: SNOMED vrednost sačuvana u ranijim verzijama ostaje u bazi netaknuta, ali se više ne prikazuje,
  ne štampa i ne izvozi (JSON, HL7); takav slučaj se otvara i čuva kao i ranije.
- Bez promene baze.
## v0.73.1 — „Betezda” umesto „Bethesda” (2026-12-03)

- U citološkom šablonu za štitastu žlezdu piše **Betezda**: naziv šablona u izboru protokola, naslov nalaza
  („CITOLOŠKI NALAZ: ŠTITASTA ŽLEZDA (BETEZDA 2023)”), naslovi sekcija i red sa rizikom maligniteta (kada ga
  administrator uključi). Isto i u napomeni uz biopsiju debelog creva („po Betezda kriterijumima”).
- Originalni engleski naziv knjige u redu „Prema:” ostaje „The Bethesda System for Reporting Thyroid
  Cytopathology”. Već potpisani nalazi se ne menjaju.
- Bez promene baze.

## v0.73.0 — Citološki nalazi: štitasta žlezda (Bethesda 2023) i serozne tečnosti (2026-12-03)

- **Nova grupa „Citologija”** u izboru protokola, sa prva dva šablona: **štitasta žlezda** (The Bethesda System for
  Reporting Thyroid Cytopathology, 3. izdanje, 2023, kategorije I–VI) i **serozne tečnosti** (Međunarodni sistem za
  izveštavanje citologije seroznih tečnosti, 2020: ND, NFM, AUS, SFM, MAL). Kategorija je obavezna; podkategorije se
  pojavljuju samo uz svoju kategoriju, kao pitanja u sinoptičkim protokolima.
- **Makroskopski opis za citologiju:** fiksacija razmaza (na vazduhu, alkohol, sprej, tečni medijum, sveža tečnost),
  oznaka na posudi, opis primljenog uzorka i ko je primio. Podaci o uzorku su u sekciji „Preparat”.
- **Bez rizika maligniteta i bez MKB-10 šifara u nalazu.** Vrednosti su u programu, iza dve zajedničke postavke
  administratora koje su podrazumevano isključene.
- Ostali citološki sistemi (cerviks i anus, urin, pljuvačne žlezde, dojka, limfni čvor, pluća, pankreas i žučni
  putevi, meka tkiva, ostale tečnosti) i veza seroznih tečnosti sa ginekološkim protokolima dolaze u sledećim
  verzijama.
- Bez promene baze.

## v0.72.0 — Provera organa na fotografijama, deo 2: upozorenja (2026-12-03)

- **Upozorenja:** posle svakog indeksiranja računar koji indeksira fotografije proverava fotografije iz poslednjih
  45 dana koje su dodeljene slučaju ili mu predložene, ali samo za grupe organa koje je obuka uključila. Fotografija
  koja ne liči na organ svog slučaja dobija upozorenje „Ne liči na fotografiju dojke, proveriti (više liči na:
  debelo crevo i rektum)”.
- Upozorenje se vidi na dva mesta: u **Predlozima fotografija** (crveno; „Potvrdi slučaj” ostavlja fotografiju u
  slučaju i gasi upozorenje, „Dodeli slučaju…” i „Ne pripada nijednom slučaju” kao i do sada) i na kartici
  **Fotografije** slučaja (crveno, sa tekstom ispod fotografije).
- Program samo upozorava: nijednu fotografiju ne premešta, ne skida sa slučaja i ništa ne piše u folder fotografija.
  Fotografija o kojoj je osoba već odlučila više se ne proverava. Obavezno dodeljivanje fotografija ne broji upozorenja.
- Administrator u prozoru Provera organa može da isključi upozorenja za sve računare („Prikazuj upozorenja …”,
  uključeno ako se ne promeni).
- Računaru koji indeksira fotografije treba isti model (`Preuzmi model za proveru organa.bat`); bez modela,
  klasifikatora ili uključene grupe provera se ne radi. Najviše oko 20 s provere po prolazu indeksiranja.
- Bez promene baze (šema ostaje 20): dve nove kolone samo u lokalnom indeksu fotografija i jedno podešavanje.
## v0.71.1 — Ispravka testova koji padaju kad prođu ponoć (2026-12-03)

- **Samo testovi, program se ne menja.** Testovi slanja materijala na stranu (`test_lab_sendout.py`,
  `test_lab_sendout_ui.py`) računali su „danas” jednom, pri učitavanju fajla. Kada je pokretanje prešlo ponoć,
  test je poredio jučerašnji datum sa današnjim koji program upiše i padao. Sada se datum računa u trenutku
  kada se test izvršava. Ostali testovi provereni, nijedan drugi nema isti obrazac.
- Bez promene baze.

## v0.71.0 — Novo ime: BRPIS – Patološki informacioni sistem (2026-12-03)

- **Program se sada zove BRPIS – Patološki informacioni sistem.** Od alata za sinoptičke nalaze o tumorima postao je
  informacioni sistem celog odeljenja (prijem, makroskopija, laboratorije, preparati i fotografije, Centar za
  imidžing, nalazi). Novo ime je u naslovima svih prozora, u prijavi i potpisu („BRPIS lozinka”), u meniju sa
  imenom korisnika („BRPIS 0.x – Patološki informacioni sistem”), u porukama, na odštampanoj narudžbenici
  („BRPIS · narudžbenica br.”), u nalepnicama (PDF i ime posla štampe), u izveštaju provere baze i u PROCITAJ.txt.
- **Netumorski nalazi:** red „Prema:” na novim nalazima glasi „BRPIS – šablon za netumorski nalaz”. Već potpisani
  nalazi se ne menjaju.
- **Izvoz HL7 / registar:** pošiljalac (MSH-3, BHS-3) je `BRPIS` umesto `SINOPTIK`.
- **Ništa se ne menja na računarima:** folder programa, `Sinoptik.bat`, `sinoptik.ini`, `C:\ProgramData\Sinoptik\`,
  `%APPDATA%\IOV\Sinoptik\`, deljeni folder baze, kopije, zakazani zadaci i ime zip-a u folderu za ažuriranje
  ostaju ista, jer ih čita program koji je na svakom računaru. Ažuriranje radi kao i do sada.
- Bez promene baze.
## v0.70.0 — „Hitno” i na Skeneru, u Centru za imidžing i u Spoljašnjem materijalu (2026-12-02)

- **Skener:** patolog ili administrator na kartici narudžbenice za skener ima dugme „Označi kao hitno / Ukloni oznaku
  hitno” (i kada je prijavljen na računaru Skener). Hitna kartica je crvena, sa oznakom **HITNO**, i stoji na vrhu
  table na svakom računaru Skener. Ko je i kada promenio oznaku, upisuje se.
- **Centar za imidžing dijagnostiku:** uputnica za biopsiju koja još čeka laboratoriju može da bude hitna. Označava je
  administrator („Još ▾” na kartici table „Praćenje biopsija”) ili patolog (dugme „Hitno ▾” u kartici „Radiologija”
  slučaja). Hitna uputnica je crvena i na vrhu table, a u „Prijemu biopsija” laboratorije stoji prva, sa oznakom
  HITNO. Promena se upisuje u istoriju uputnice.
- **Spoljašnji materijal:** spisak danas primljenih slučajeva ima kolonu „Hitno” (prva) i stavlja na vrh slučaj čiju
  je karticu u Histolabu patolog označio kao hitnu, dok je kartica otvorena. Oznaka se uvek čita sa kartice.

## v0.69.0 — raspon brojeva: poseban „Makroskopski opis” za svaki broj (2026-12-02)

- **Novo:** kada je broj slučaja raspon (npr. `11123-11128/26`), deo „Makroskopski opis” se ponavlja za svaki broj u
  rasponu, a iznad svakog okvira automatski stoji njegov broj (`11123/26`, `11124/26`, …). „Fiksacija” i „Uradio/la”
  unose se jednom za ceo raspon.
- **Izveštaj i list makroskopije:** makroskopski opisi se štampaju jedan za drugim, svaki ispod svog broja. Slučajevi sa
  jednim brojem i ex tempore izgledaju kao ranije.
- **Postojeći slučajevi sa rasponom:** dosadašnji makroskopski opis ostaje u okviru prvog broja.
- **Sužavanje raspona:** ako se iz raspona izbaci broj čiji makroskopski opis je već unet, program ne čuva slučaj i
  javlja koji je to broj; prvo vratite broj u raspon ili obrišite taj opis.
- Laborant i dalje može da unosi makroskopiju za sve brojeve iz raspona. Diktiranje, predlozi teksta, kalupi, nalepnice
  i narudžbenice po broju dolaze u sledećim verzijama.

## v0.68.1 — kartice „U radu” prelaze iz žute u zelenu (2026-12-02)

- **Izgled:** svaka kartica u koloni „U radu” na tabli Histolaba i Imunolaba sada ima prelaz boje sleva nadesno, od
  žute boje kolone „Naručene” do zelene boje kolone „Završeni” (iste boje teme, svetla i tamna). Hitne kartice ostaju
  crvene, a „Nije moguće” sive (v0.68.0).

## v0.68.0 — „Hitno”: hitne narudžbenice su crvene i na vrhu svih spiskova; „Nije moguće” je sivo (2026-12-02)

- **Novo:** narudžbenica može da bude **hitna**. Oznaku stavlja samo **patolog ili administrator**: polje „Hitno” pored
  dugmeta za slanje u traci „Dodatna obrada materijala”, a kasnije na svakoj otvorenoj narudžbenici (i onoj koju je
  laboratorija upisala sa papirne uputnice, i predlogu specijalizanta): desni klik na red narudžbenice slučaja, dugme
  „Označi kao hitno / Ukloni oznaku hitno” u prozoru „Laboratorija”, ili „Još ▾” na kartici table. Svaka promena se
  upisuje u istoriju narudžbenice (ko i kada). Specijalizanti i tehničari oznaku vide, ali je ne menjaju.
- **Svi koji dobijaju narudžbenice vide je crvenu i na vrhu:** otvorena hitna kartica na tabli Histolaba i Imunolaba je
  crvena, sa oznakom **HITNO**, i stoji na vrhu svoje kolone (Naručene, U radu, Završeni); isto u prozoru
  „Laboratorija” (kolona „Hitno” je prva) i u narudžbenicama slučaja. Unutar hitnih i ostalih redosled ostaje kao
  do sada. Završena narudžbenica zadržava oznaku, ali više ne ide na vrh i nije crvena. Odštampana narudžbenica
  počinje rečju HITNO.
- **Crveno je samo za „Hitno”:** kartice „Nije moguće” su sada **sive** (svetli i tamni izgled).
- Promena baze: **šema 21** (kolona `hitno` u narudžbenicama laboratorije, Centra za imidžing, Skenera i
  Spoljašnjeg materijala). Oznaka na karticama Skenera, Centra za imidžing i Spoljašnjeg materijala dolazi u
  sledećem delu.

## v0.67.0 — Provera organa na fotografijama, deo 1: obuka i tabela rezultata (2026-12-02)

- **Novo, samo za administratora:** Podešavanja → Provera organa na fotografijama… Program uči kako izgledaju organi
  na fotografijama makroskopije iz vaše arhive: svaka fotografija dodeljena slučaju sa poznatim protokolom (po imenu,
  kodu, aktivnom slučaju ili potvrdi osobe) je primer, niko ništa ne označava ručno. 18 grubih grupa organa (dojka,
  debelo crevo i rektum, … koža) i „ostalo”; biopsije, biomarkeri, obdukcije i hematologija se ne koriste.
- Uči na 80 % slučajeva, a proverava na ostalih 20 % (celi slučajevi, uvek isti). Tabela po grupi: slučajeva,
  fotografija, tačnost, lažna upozorenja, prepoznaje pogrešne, uključena da/ne. Grupa se uključuje tek sa najmanje 50
  slučajeva i 150 fotografija i ako bi lažno upozorila na najviše 2 % svojih fotografija; grupe sa premalo podataka
  ostaju isključene dok se ne skupi dovoljno fotografija.
- **U ovoj verziji nema upozorenja** („ne liči na …” dolazi u delu 2, u Predlozima i na kartici fotografija slučaja).
- Obuka radi na Jakom računaru. Model slike DINOv2-small (~89 MB) nije u zip-u: „Preuzmi model za proveru
  organa.bat” ga preuzima jednom u `modeli\organi` i proverava kontrolni zbir. Bez modela provera je isključena.
- Klasifikator se čuva pored baze (`modeli\organi\organi.json`, sa kontrolnim zbirom); „Uvezi klasifikator…” i
  „Sačuvaj kopiju…” za USB. Fotografije ne napuštaju bolničku mrežu; obuka je potpuno lokalna.
- Bez promene baze (šema ostaje 20). Novi paketi nisu potrebni (onnxruntime, Pillow i numpy su već u zip-u).

## v0.66.3 — Preparat se otvara u SlideViewer-u jednom po dvokliku; vreme pokretanja u dnevniku (2026-12-02)

- **Jedan dvoklik je pokretao SlideViewer dva puta** na istom preparatu (lista Preparati), pa su oba čitala isti
  preparat sa računara za skladište u isto vreme. Qt na jedan dvoklik šalje dva signala, a oba su bila povezana.
  Isto je bilo sa fotografijama (otvarale su se dva puta) i sa uputnicama u Centru za imidžing (posle zatvaranja
  uputnica se otvarala još jednom). Sada liste otvaraju samo na jedan signal (dvoklik i Enter), a isti preparat ili
  fotografija se ne pokreće ponovo u roku od 2 sekunde, kako god da je zatražen (lista, meni, prozor pregleda).
- Svako otvaranje preparata upisuje u `C:\ProgramData\Sinoptik\sinoptik.log` koliko je trajalo od klika do
  pokretanja SlideViewer-a (samo ime datoteke preparata), da bi se sporo otvaranje moglo izmeriti.
- Bez promene baze (šema ostaje 20) i izgleda programa.

## v0.66.2 — PR koji menja pakete pravi i proverava zip pre spajanja (2026-12-02)

- Samo za proveru koda (CI), program se ne menja. Zip prenosive verzije i njegova provera (Python iz zip-a) do sada
  su se radili tek na `main`-u, posle spajanja, pa se greška iz v0.63.0 (pylibdmtx bez `distutils`) videla tek
  posle sedam verzija. Sada PR koji menja `requirements*.txt`, `tools/portable/`, proveru verzije Python-a ili
  `.github/workflows/windows.yml` na Windows-u pravi i proverava zip pre kartice za spajanje (bez artefakta).

## v0.66.1 — Ponovo se pravi zip prenosive verzije; libdmtx radi u zip-u (2026-12-02)

- **Zip i GitHub Release od v0.63.0 do v0.66.0 nisu napravljeni**: provera gotove prenosive verzije je padala,
  pa je poslednji zip ostao v0.62.0. Uzrok: pylibdmtx (drugi čitač DataMatrix koda na fotografijama makroskopije,
  v0.63) traži modul `distutils`, koga u Python-u nema od verzije 3.12, a Python u zip-u nema ni setuptools koji
  ga zamenjuje. U programu iz zip-a libdmtx bi zato bio tiho isključen (čitao bi samo zxing-cpp).
- Sinoptik sada sam postavlja malu zamenu za `distutils.version` kada ga nema; pravi `distutils` se ne dira.
  Provera zip-a i dalje traži da libdmtx zaista pročita DataMatrix. Novi test proverava zamenu bez `distutils`.
- Ova verzija donosi u zip i sve iz v0.63.0–v0.66.0 (fotografije po kodu, Potrošnja antitela, roze Skener,
  izvoz u izgledu Plave sveske, Centar za imidžing dijagnostiku, više foldera fotografija i preparata).

## v0.66.0 — Više foldera fotografija i preparata, svaki sa svojim računarom; crno-belo čitanje nalepnica (2026-11-30)

- **Podešavanja → „Folderi fotografija…” i „Folderi preparata…”** (Administrator, Bojan 29. nov): umesto jednog
  foldera, spisak foldera. Svaki folder ima **naziv**, **putanju** (može i mrežna, `\\SERVER\Makroskopija`) i
  **jedan računar koji ga indeksira** – bez računara folder ne može da se doda. Dugmad: Dodaj…, Preimenuj…,
  Računar…, Gore/Dole, Ukloni…, a kod fotografija i **Glavni folder**.
- **Folderi koji se preklapaju ne mogu da se dodaju**: jedan unutar drugog, ili isti deljeni folder pod dva naziva
  (velika/mala slova, kosa crta na kraju, mapirani disk `Z:` i njegov mrežni naziv, `\\SERVER.bolnica.local`,
  deljeni folder ovog računara i njegov lokalni folder). Fotografije i preparati nikada ne dele folder.
- **Kolona „Stanje”**: *dostupan*, **nedostupan** (računar ili server je isključen) ili **„indeksiranje kasni (PC …)”**
  kada računar foldera nije indeksirao folder 7 dana – tada Administrator bira drugi računar (Računar…).
  Privremeno preuzimanje indeksiranja na 7 dana (v0.53) i kvačica „Ovaj računar indeksira” više ne postoje:
  računar foldera je jedini koji prolazi kroz folder i objavljuje indeks, ostali ga samo preuzimaju.
- **Svaki folder ima svoj indeks** (`fotografije-3.db`, `preparati-5.db`) i objavljuje se isto kao do sada u
  `indeksi` pored baze. Folder koji nije dostupan se preskače i piše se „nedostupan”; iz indeksa se ništa ne briše.
- **Fotografije, Preparati, Predlozi, Nerazvrstani, Za proveru, tabla Skenera i treće čitanje (GLM-OCR)** rade preko
  svih foldera. Ista fotografija u dva foldera (isto ime, veličina i vreme) i isti preparat (isto ime i vreme
  skeniranja) prikazuju se jednom, iz foldera koji je više u spisku. Kada ima više foldera, uz sliku piše iz
  kog je.
- **Glavni folder fotografija**: u njega aparat za makroskopiju snima nove fotografije; samo za njega važe aktivan
  slučaj, nizovi snimaka i sat kamere. Fotografije u ostalim folderima dobijaju slučaj po imenu, kodu ili tekstu.
- **Uklanjanje je meko**: uklonjen folder se ne prikazuje i niko ga ne indeksira; ako se isti folder doda ponovo,
  vraća se sa svojim indeksom i svim odlukama.
- **Prelaz (šema baze 20)**: dosadašnji folder postaje prvi folder spiska („Fotografije”, glavni; „Skener”), sa
  računarom koji ga je do sada indeksirao (preuzimanje, pa radno mesto, pa računar poslednjeg objavljenog
  indeksa; ako nijednog nema, računar koji je prvi otvorio novu verziju). Sve dodele, predlozi, narudžbenice
  Skenera i red za treće čitanje prelaze na taj folder; svaki računar jednom preuzima svoj stari indeks bez
  ponovnog čitanja. Folder podešen samo na jednom računaru i dalje važi na tom računaru, samo za taj prvi folder.
- **Crno-belo čitanje nalepnica (Tesseract)**: pored originalnog isečka Tesseract čita i očišćen crno-beli isečak
  (samo cifre, „/” i EXT). Glas Tesseracta ostaje čitanje originala; samo kada original promaši broj koji je
  pročitao RapidOCR, a crno-beli isečak pročita baš taj broj, glas je crno-beli. Pravilo dva od tri se ne menja,
  crno-beli isečak nikada sam ne zavodi broj, a rukom pisane nalepnice ostaju ručne.

## v0.65.1 — Windows testovi kreću i kada se PR označi „spreman” odmah posle guranja (2026-11-30)

- Samo za proveru koda (CI), program se ne menja. Kada se guranje i „Ready for review” dese u istih nekoliko
  sekundi, GitHub napravi samo jedno pokretanje, za guranje, a u njemu PR još piše kao nacrt, pa Windows testovi
  nisu krenuli (30. nov, PR 59 i PR 63). Novi kratki posao „spreman” pita GitHub da li je PR **sada** nacrt.
  PR u nacrtu i dalje ne troši Windows minute.

## v0.65.0 — Centar za imidžing dijagnostiku: BI-RADS izveštaj, šema dojke, uputnica za biopsiju, kartica „Radiologija” (2026-11-30)

- **Novi nivo naloga „Radiolog”** (Bojan, 29. nov): program se otvara samo u prozoru **Centar za imidžing
  dijagnostiku**. Radiolog vidi sve izveštaje centra i nijedan slučaj patologije. Administrator otvara isti prozor
  dugmetom **„Imidžing…”** u prozoru za izveštavanje.
- **Novo radno mesto računara „Imidžing”**: ovde se prijavljuje samo radiolog (i administrator); radiolog na drugim
  radnim mestima dobija poruku gde da se prijavi.
- **BI-RADS izveštaj (ACR BI-RADS® v2025)** za mamografiju, ultrazvuk i MR dojki (CEM je prikazan sivo, dodaje se
  kasnije), redom kao u izveštaju: indikacija, poređenje, tehnika, sastav dojke, nalazi, procena, preporuka.
  **Svako polje ima svoj komentar**, koji ide u izveštaj u zagradi. Nalaz ima vrstu (masa, kalcifikacije,
  asimetrija, nemasena lezija / NME, limfni čvor …), položaj (sat, kvadrant, dubina, udaljenost od bradavice u mm),
  veličinu u tri promera (mm) i svoju kategoriju; „Kopiraj nalaz”, „Ukloni”, „Bez značajnih nalaza (BI-RADS 1)”.
- **Jedan izveštaj = jedna dojka**: „Izveštaj za drugu dojku” pravi izveštaj druge dojke istog pregleda (isti
  pacijent, metoda i datum; indikacija, poređenje i tehnika se prepisuju), sa svojim nalazima i kategorijom; dva
  izveštaja su povezana.
- **Pre potpisa** program traži sve obavezno (spisak „Nedostaje”, polja označena u obrascu); konačna kategorija ne
  može biti niža od najsuspektnijeg nalaza. „Finalizuj” traži Sinoptik lozinku. Potpisan izveštaj menja radiolog
  koji ga je potpisao (do 3 dana) ili administrator, uz razlog; potpisana verzija ostaje u istoriji.
- **Šema dojke**: pogled spreda kako radiolog gleda pacijenta (desna dojka ima aksilu levo, leva desno), brojčanik,
  krugovi na 20, 40 i 60 mm, kvadranti GSK/GUK/DSK/DUK, aksila I–III, supraklavikularni i unutrašnji mamarni čvorovi,
  bočni pogled za dubinu. Oznake su numerisane kao nalazi, oblik po vrsti, boja po kategoriji (svetli i tamni
  izgled). „Postavi nalaz klikom”: klik upisuje sat, udaljenost i kvadrant izabranog nalaza (za limfni čvor regiju);
  klik na oznaku bira nalaz. Promena strane prepisuje kvadrant po satu.
- Štampa izveštaja i PDF (crno na belom); „Kopiraj izveštaj”.
- **ID pacijenta**: samo cifre, 1 do 999999 – isti broj u patologiji, radiologiji i BirPIS-u; bez imena.
- Izveštaji su u zajedničkoj bazi u tabelama `imaging_reports` i `imaging_log`, koje se prave pri prvom korišćenju
  (šema baze ostaje 19).

**Uputnica za biopsiju, prijem u laboratoriji, praćenje**

- **Uputnica za biopsiju – patologija** (dugme „Uputnica za biopsiju…”, Ctrl+B, i kartica „Uputnice” u prozoru
  centra): radiolog (ili administrator) pravi uputnicu za **jedan nalaz** sačuvanog BI-RADS izveštaja. Nalaz,
  lokalizacija, veličina i kategorija prenose se iz izveštaja; vrsta biopsije (iglena / core, vakuumska, biopsija
  limfnog čvora, aspiracija tankom iglom, hirurška), navođenje, igla, broj cilindara, kalcifikati na radiografiji
  uzoraka, klips. **Protokol bira patolog** (šalje se samo predlog; za aspiraciju „Citologija (bez CAP protokola)”).
- **Broj uputnice IMG-nnnn/gg**, brojanje od 1 svake godine; poništena uputnica zadržava svoj broj.
- **Vreme uzimanja uzorka i vreme stavljanja u formalin**, sa hladnom ishemijom (do 60 min je u redu, duže je
  označeno). **Aspiracija tankom iglom** umesto formalina ima broj prolaza, broj razmaza, fiksaciju razmaza, ispirak
  igle / tečnu citologiju / ćelijski blok i izgled aspirata.
- **Štampa**: uputnica na A4 sa **bar kodom ID pacijenta (Code 128)** gore desno i **nalepnica za posudu 56 × 30 mm**
  (bar kod, broj uputnice, strana, nalaz, broj cilindara, vreme); i PDF uputnice. Bez imena pacijenta.
- **Prijem biopsija** na tabli laboratorije (tehničar i administrator): skenirajte kod pacijenta ili upišite ID (ili
  broj uputnice), izaberite uputnicu, upišite broj primljenih posuda / cilindara, i **potvrdite svojom lozinkom za
  prijavu** – zapisuje se ko je i kada primio uzorak. Primljena uputnica se više ne menja.
- **Praćenje biopsija – samo administrator** (Laboratorija ▾ → „Biopsije iz Centra za imidžing…”): kolone
  Popunjene – čeka biopsiju / Biopsirane – čeka prijem u laboratoriji / Primljene u laboratoriji (po danu, ili po ID
  pacijenta / broju uputnice), koraci Popunjeno → Biopsirano → Primljeno u lab. (sledeći koraci se dodaju kasnije),
  „U formalinu od … · koliko dugo”, poništavanje uputnice i prijema uz razlog, istorija. Radiolozi tablu ne vide.

**Kartica „Radiologija”**

- **Nova kartica „Radiologija (n)”** desno u prozoru za izveštavanje, za administratora, patologa i lekara na
  specijalizaciji (Bojan, 29. nov): **potpisani** BI-RADS izveštaji Centra za imidžing dijagnostiku za ID pacijenta
  otvorenog slučaja, samo za čitanje – izbor pregleda (metoda, dojka, datum, radiolog, kategorija), uputnice tog
  izveštaja (biopsija, vremena, hladna ishemija, ko je primio u laboratoriji), šema dojke sa nalazima, tekst
  izveštaja i dugme **„Kopiraj nalaz radiologa”**. Nacrti radiologa se ne prikazuju; ništa se ovde ne menja.
- Kartica je na radnim mestima „Patolog” i „Makroskopija”; tehničar i radiolog je ne vide.
- Uputnice su u tabelama `imaging_orders` i `imaging_order_log`, koje se takođe prave pri prvom korišćenju – **bez
  promene šeme baze** (ostaje 19).
## v0.64.3 — Imunolab: izvoz potrošnje izgleda kao „Plava sveska” (2026-11-30)

- „Izvoz u Excel…” u prozoru „Potrošnja antitela” sada pravi svesku istog izgleda i sa istim mogućnostima kao
  „Plava sveska” Imunolaba:
  - list sa imenom godine (period kroz dve godine: „2025-2026”): **Datum · ph Broj protokola · ID pacijenta ·
    Antitelo**, jedna pločica u redu. Prvi red ture nosi datum („30. 11. 2026.”, druga tura „30. 11. 2026. II”,
    prema turi koju je laborant upisao za taj dan), prvi red slučaja je žut sa PH brojem i ID pacijenta, ostala
    antitela slučaja idu ispod. Isti fontovi, boje, okviri, širine kolona i zamrznut prvi red; Ventana HER2 zeleno.
    Kolona E: površina kada pločica nije cela (2/3 ili 1/3). Antitelo se bira sa liste „Antitela”.
  - „Podaci-količine”: Antitelo, Broj pločica (COUNTIF, pa broji i redove koje laboratorija doda ručno), ROK (rok
    lota), lekari (lista „Doktori”), Zalihe (µl preostalo), pa pločice po površini i utrošeni µl u periodu.
  - „Chart1”: grafikon broja pločica po antitelu.
- Zlatna boja iz sveske se ne prenosi (Bojan: ostaje za ručno označavanje).

## v0.64.2 — Roze izgled za računar Skener (2026-11-30)

- **Računar Skener je roze**: na računaru čije je radno mesto „Skener” program je roze za svakoga ko se tu
  prijavi, i prozor za prijavu, u svetlom i u tamnom izgledu. Roze su traka sa alatima, glavna dugmad („Dodeli”,
  „Prijavi se”), izabrani red, okvir polja u koje se kuca i podvlaka otvorene kartice; pozadina je nežno roze
  (u tamnom izgledu tamno ljubičasto-siva).
- **Značenja boja ostaju ista**: zelena, narandžasta i crvena upozorenja, stanja narudžbenica i žute kartice
  izgledaju isto kao na svakom drugom računaru. Sav tekst ima dovoljan kontrast (WCAG AA).
- Ostali računari izgledaju tačno kao pre.

## v0.64.1 — Za razvoj: provera mrežnog foldera u testovima ide sama (2026-11-30)

- Samo za razvoj (CI), program se ne menja. Test provere mrežnog foldera meri brzinu upisa u SQLite prema
  granicama programa (medijana ≤ 200 ms, najsporiji ≤ 2 s). Na Windows-u je dva puta javio „upozorenje”
  jer su ga usporavali testovi koji su paralelno radili na istom računaru. Sada ide sam, posle paralelnih
  testova; provere u njemu su iste, a kada padne ispiše izveštaj (koja provera i koje vreme).
  Rezultati testova se proveravaju jednom skriptom za Linux i Windows (`tools/ci/check_results.py`).

## v0.64.0 — Imunolab: potrošnja antitela, zaliha i predlozi (šema 19)

- **Površina pločice**: u „Na bojenju…” uz svako antitelo bira se koliko pločice pokriva tkivo – **cela pločica**
  (podrazumevano), **2/3** ili **1/3**; na završenoj kartici menja se dugmetom „Površina…”.
- **Količina po pločici**: Imunolab (i administrator) upisuje za svako antitelo koliko µl troši cela pločica i koliki
  deo toga troše 1/3 i 2/3 pločice (sopstveni procenti; dok se ne upišu 33 % i 67 %). Pri „Završeno i predato”
  svaka pločica zadržava svoju količinu, pa kasnija promena podešavanja ne menja istoriju.
- **Zaliha**: „Stanje” (prebrojano, ukupno) i „Prijem” (stiglo još), sa napomenom, ko i kada. Preostalo = poslednje
  stanje + prijemi posle njega − utrošeno posle njega. Stara oznaka dostupno / pri kraju / nije dostupno i rok
  trajanja ostaju kao do sada.
- **Prozor „Potrošnja antitela…”** na tabli Imunolaba: za svako antitelo pločice i µl u poslednjih 1, 3, 6 i 12 meseci,
  poređeno sa prethodnim periodom iste dužine, promena u procentima, p vrednost, zaliha i „dovoljno za” (prema
  potrošnji u poslednja 3 meseca).
- **Predlozi**: antitelo se ističe kada je potrošnja porasla za više od 10 % (oba perioda bar 5 pločica) ili
  statistički značajno, p < 0,05 (jednostrani egzaktni uslovni binomni test dva broja pločica, dani perioda kao
  izloženost; zajedno bar 10 pločica), uz rečenicu na srpskom.
- **Izvoz u Excel** izabranog perioda: „export za period dd.mm.gggg-dd.mm.gggg.xlsx” (zbir po antitelu i spisak
  pločica). Izgled je privremeno jednostavan, dok ne stigne popunjen šablon.
- Novo pravo `lab_usage` (tehničar Imunolaba i administrator), opcija `lab_usage` na radnim mestima Makroskop i Ostali
  računar laboratorije. Šema 19: tabela `lab_stock_moves`, nove kolone u `lab_antibodies` i `lab_order_antibodies`.

## v0.63.0 — Fotografije makroskopije se razvrstavaju i bez broja u imenu (2026-11-29)

- **Pored imena fajla i foldera** (to i dalje važi prvo, kao do sada) Sinoptik fotografiju pripisuje slučaju i
  po drugim tragovima, a svaka fotografija pamti izvor i stanje (razvrstana / predlog / sukob / bez slučaja):
  - **kod na fotografiji**: štampani kod slučaja (Code 128 ili QR sa lista makroskopije, nova *oznaka za
    fotografiju*) ili DataMatrix sa nalepnice kalupa bilo gde na snimku, u bilo kom položaju. Čitaju ga zxing-cpp
    i, samo za DataMatrix kad zxing ništa ne nađe, libdmtx (oba su u prenosivoj verziji). Fotografija sa kodom
    razvrstava i ostale fotografije istog niza (snimljene jedna za drugom, razmak do 3 min);
  - **aktivan slučaj**: na računaru sa radnim mestom *Makroskopija* beleži se koji je slučaj otvoren (otvoren ili
    prvi put sačuvan, bilo koji korisnik), do drugog slučaja, zatvaranja prozora ili 20 min bez unosa na
    računaru. Fotografija snimljena za to vreme ide tom slučaju – ali samo kad je razlika sata kamere i računara
    izmerena i stabilna (najmanje 5 fotografija sa poznatim brojem u 14 dana, 90 % se slaže); inače je predlog.
    Bez podešenih radnih mesta ovo se ne koristi;
  - **vreme i redosled** (samo predlog): niz bez ikakvog traga između nizova dva poznata broja istog dana, brojevi
    rastu → predlažu se brojevi između („po vremenu, između 1234/26 i 1236/26”). Ex tempore slučaj otvoren u to
    vreme (±15 min) predlaže se umesto broja iz niza.
- **„Fotografije/Sken ▾ → Predlozi fotografija…”**: lista sa sličicom, razlogom i predloženim slučajem; Potvrdi /
  Dodeli slučaju… / Ne pripada nijednom slučaju za fotografiju ili ceo niz. Odluka važi odmah na svim računarima i ponovno indeksiranje je ne
  poništava. Nepotvrđene fotografije se **ne prikazuju u slučaju**. Kad ime kaže jedan broj a kod drugi (*sukob*),
  fotografija ostaje pod brojem iz imena i stoji u listi dok neko ne izabere. Prava: ko sme da indeksira
  fotografije (bez novih prava).
- **Dodela fotografija slučaju ručno** (Bojan 29. nov): lista sada sadrži i fotografije bez ikakvog traga.
  *Dodeli slučaju…* (broj se upiše ili skenira kod slučaja ili nalepnica) i *Ne pripada nijednom slučaju* za
  fotografiju ili ceo niz; u panelu fotografija otvorenog slučaja *Dodaj fotografije ovom slučaju…* (prve su one
  koje mu verovatno pripadaju). Lista je u zajedničkoj bazi (piše je računar koji indeksira fotografije), pa je
  ista na svakom računaru, i na Makroskopu. Pravo: ko piše makroskopski opis (patolog, specijalizant, tehničar,
  administrator), na radnim mestima Makroskopija, Makroskop i Patolog; radno mesto Makroskop sada prikazuje i
  fotografije.
- **Obavezno dodeljivanje fotografija** (Podešavanja, administrator; podrazumevano isključeno): od uključivanja
  svaka fotografija bez slučaja (najviše 45 dana unazad) obaveza je radnih mesta **Makroskop** i **Makroskopija**.
  Tamo dugme *Fotografije bez slučaja: N* otvara listu, a pre prelaska na drugi slučaj, novog slučaja,
  zatvaranja prozora ili predaje table sledećem tehničaru prozor traži da se sve dodele ili označe da ne
  pripadaju nijednom slučaju (prve su fotografije snimljene dok je slučaj tog korisnika bio otvoren).
  *Odustani* ostavlja slučaj otvoren. Prinudno ponovno pokretanje zbog nove verzije se nikad ne zaustavlja.
- **Oznaka za fotografiju** („Štampa ▾ → Štampaj oznaku za fotografiju…”, tehničar i administrator, kao kod
  slučaja): veliki broj slučaja i kod slučaja (isti sadržaj i vrsta koda kao svuda), bez podataka o pacijentu;
  A6, A5 ili nalepnica 60 × 40 mm; za ex tempore par po jedna za svaki broj. Stavlja se pored uzorka kad se
  fotografiše (papir za jednokratnu upotrebu). Veličina kvadratića koda: Podešavanja → *Veličina oznake za
  fotografiju…* (podrazumevano 1,5 mm na A6; pretpostavka: ceo uzorak na kadru širine oko 40 cm sa najmanje
  4000 tačaka). USB čitač koda otvara slučaj sa oznake isto kao sa lista makroskopije.
- **Tekst na fotografiji** (broj sa oznake za fotografiju kad kod ne može da se pročita, nalepnica kalupa ili
  pločice na snimku), samo za fotografije bez broja u imenu i bez pročitanog koda, poslednjih 45 dana, do 60 s
  po prolazu na računaru koji indeksira fotografije. Ista pravila kao za nalepnice preparata: svaki deo snimka sa
  tekstom se **prvo okrene uspravno** (orient.py; ništa pročitano sa neorijentisanog dela se ne računa), čitaju
  ga RapidOCR i Tesseract, a GLM-OCR treći put preko istog zajedničkog reda (računari sa modelom, uspravno, po
  istom uglu); broj važi kad se slože dva od tri, nikad samo RapidOCR ili samo GLM-OCR. Kad se RapidOCR i
  Tesseract slože a GLM-OCR pročita drugi broj, fotografija ide osobi. Dva različita broja na istoj fotografiji:
  osoba. Izvor u listi: „tekst nalepnice”. Ništa ne napušta bolničku mrežu.
- **Indeksiranje → kartica „Predlozi”** (pored Fotografije i Sken): ista lista kao *Predlozi fotografija…*, sa
  brojem fotografija koje čekaju. Korisnik bez prava na makroskopiju listu samo gleda.
- **Jedno čitanje kodova za ceo program** (`casecode.case_of_code`, `casecode.read_image_codes`): kod slučaja,
  oznaka za fotografiju i nalepnice kalupa i pločica čitaju se istim funkcijama. Odštampane nalepnice se ne
  menjaju.
- **Šema baze 18**: tabele `gross_activity` (aktivan slučaj na makroskopiji), `photo_assign` (odluke ljudi) i `photo_pending` (fotografije bez slučaja, piše ih računar koji indeksira).
  Indeks fotografija na računaru dobija kolone za vreme snimanja (EXIF DateTimeOriginal, inače vreme fajla),
  pročitane kodove, pročitan tekst i ishod razvrstavanja; kopija indeksa ih nosi drugim računarima. Kodovi se čitaju za
  fotografije poslednjih 45 dana (do 60 s po prolazu, najnovije prve), stara arhiva se ne čita.

## v0.62.0 — Radno mesto Skener: narudžbenice za nerazvrstane preparate (2026-11-30)

- **Novo radno mesto „Skener”** (Podešavanja → Radna mesta računara…), za računar kod skenera preparata. Na njemu
  je ceo program tabla **„Narudžbenice za skener”** sa stanjem indeksiranja preparata (ko indeksira, koliko
  nalepnica čeka GLM-OCR i ko ih čita); administrator je otvara iz menija Fotografije/Sken.
- **Narudžbenica se pravi sama** za svaki novo skeniran preparat čiji broj slučaja ni posle sva tri čitanja
  (RapidOCR, Tesseract, GLM-OCR) nije utvrđen: slika nalepnice, vreme skeniranja i mesto u skeneru, razlog
  („nalepnica nečitljiva”, „nalepnica nije orijentisana ili je nečitljiva”, „očitavanja se ne slažu”) i šta je
  koji program pročitao. Pravi je računar koji indeksira preparate, tek kada GLM-OCR pročita nalepnicu (ako
  nijedan računar ne čita sa GLM-OCR, posle 30 minuta). Jedna narudžbenica po preparatu, nikad dve. Preparat
  „za proveru” (razvrstan po dva od tri čitanja) ne dobija narudžbenicu. Računaju se samo preparati skenirani
  pošto je na mreži prvi put postojao računar Skener.
- **Šta radi operater**: „Okreni 90°” i „Pročitaj ponovo ovako”, upis ili skeniranje broja slučaja i
  „Dodeli”, „Ponovo skeniran”, ili „Ne može se utvrditi…” sa napomenom (preparat ostaje u Nerazvrstanim za
  patologa). Broj slučaja sa kartice daju patolog, lekar na specijalizaciji i administrator, a tehničar samo na
  računaru Skener i samo sa kartice narudžbenice (ne u Preparatima). Završene narudžbenice ostaju u spisku
  desno.
- **Samo se poništava**: čim preparat dobije broj na drugi način (patolog ga dodeli u Preparatima ili
  Nerazvrstanim, novo čitanje ga razvrsta, sken je obrisan), otvorena narudžbenica se briše – bez obaveštenja,
  bez traga u istoriji i u spisku završenih. Tabla na svakom računaru to vidi pri sledećem osvežavanju.
- Ništa se ne štampa i na narudžbenici nema podataka o pacijentu.
- Narudžbenice su deljena tabela u bazi odeljenja koja se pravi pri prvoj upotrebi (bez promene šeme).
- **Oznaka EXT na nalepnici** (Bojan, 29. nov): broj posle EXT je kaseta ex tempore tog broja, bez obzira na
  razmake i nule: „1111/26 EXT2”, „EXT 2”, „EXT02” i „0EXT 0002” su sve kaseta EXT2 slučaja 1111/26.

## v0.61.0 — Radno mesto „Spoljašnji materijal” (2026-11-29)

- **Novo radno mesto računara „Spoljašnji materijal”** (Bojan, 29. nov): prijem parafinskih kalupa i pločica
  (FFPE) iz drugih ustanova. Administrator ga dodeljuje računaru (Podešavanja → Radna mesta računara…); tehničar
  koji se tu prijavi odmah dobija prozor prijema. Na računaru bez uloge prozor se otvara sa table laboratorije
  („Spoljašnji materijal…”), a administrator ga ima svuda.
- **Jedan slučaj odjednom, redom**: 1) broj protokola (ručno, kao i svuda: 1234/26 ili 110-114/26; broj koji je
  već dat spoljašnjem materijalu se odbija, a ako u Sinoptiku već postoji slučaj sa tim brojem, traži se potvrda
  „Broj je dobar, nastavi”); 2) tek tada vrsta: Konsultacija, Revizija, Drugo mišljenje ili Imunohistohemija;
  3) broj pločice i broj kalupa kako ih je označila ustanova koja šalje – na ovom radnom mestu upis u jedno polje
  popunjava i drugo („Isto za pločicu i kalup”, uključeno; i dalje se može menjati), broj primljenih pločica i
  kalupa i, samo ako postoji, ID pacijenta u našoj bolnici (bez imena); 4) ustanova koja šalje; 5) **„Predato
  Histolabu”**: upisuje se ko je i kada predao, Histolab dobija žutu karticu na tabli (ustanova, vrsta, koliko je
  primljeno i oznake) koju preuzima i završava kao svaku drugu, a ekran se prazni za sledeći slučaj. Ispod je
  spisak današnjeg prijema.
- **Spisak ustanova**: padajući meni sa pretragom (po delu naziva ili mestu). Početni spisak (81 ustanova: klinički
  centar, instituti, opšte i specijalne bolnice, zavodi, domovi zdravlja) je iz zvanične Uredbe o Planu mreže
  zdravstvenih ustanova (Sl. glasnik RS, prečišćen tekst do 73/2026), za upravne okruge AP Vojvodine, uz potvrdu
  sa spiska Pokrajinskog sekretarijata za zdravstvo; izvor i datum su u `sinoptik/data/spoljasnje_ustanove.json`.
  Ustanova koje nema na spisku se upiše i ostaje na spisku za sledeći put. Administrator spisak uređuje
  („Ustanove…”: dodaj, izmeni, isključi, dopuni sa početnog spiska); ništa se ne briše. Privatne laboratorije
  nisu na početnom spisku (registar APR nije bio dostupan za proveru).
- Tabele `external_cases` i `external_senders` se prave same pri pokretanju; šema baze se ne menja.

## v0.60.2 — Iskrena provera na Windows-u, štampač u dijagnostici (2026-11-29)

- **Provera i dijagnostika: štampač koji odbija vezu** se sada tako i prijavljuje („odbija vezu (proverite port)”).
  Windows ponovo pokušava odbijenu vezu oko 2 s, pa je provera od 2 s govorila „ne odgovara” i za uključen
  štampač sa pogrešnim portom; sada čeka 4 s.
- Kada OpenCV ne može da otvori ili okrene sliku nalepnice, to se upisuje u dnevnik (ranije samo „ništa nije
  pročitano”). Provera prenosive verzije proverava i da njen OpenCV otvara JPEG.
- Za razvoj (CI): Windows provera je bila zelena i kada testovi padnu (PowerShell nije gledao izlazni kod
  pytest-a); sada pada. Na Windows-u su zato otkriveni i ispravljeni: Qt bez ekrana (offscreen) nije imao fontove
  pa su slike nalepnica u testovima bile prazne (testovi sada koriste fontove iz Windows-a i imaju svoju proveru
  da Qt crta tekst), poređenje UNC putanje deljenog foldera, imena proxy promenljivih (Windows ne razlikuje mala i
  velika slova) i redosled „najnovije prvo” fotografija (na Windows-u po vremenu nastanka datoteke). Testovi idu
  paralelno na svim jezgrima (pytest-xdist), Tesseract se instalira sa do tri pokušaja.

## v0.60.1 — Laboratorija: narudžbenica sa papirne uputnice (2026-11-29)

- **„Nova narudžbenica sa uputnice…”** na tabli Imunolaba i Histolaba (Bojan, 29. nov): kada lekar naruči rukom
  na papirnoj uputnici, laboratorija sama upisuje narudžbenicu – broj slučaja (uobičajena pravila, i broj iz
  raspona), analizu svoje laboratorije (Imunolab: antitela i kalup sa istim menijima kao kod patologa, uz
  „Dodaj kalup”; Histolab: sve njegove analize) i lekara koji je naručio (sa spiska korisnika ili upisan rukom).
- Slučaj koji je već u Sinoptiku daje ID pacijenta, organ i patologa, a narudžbenica se vidi na slučaju kao svaka
  druga. Slučaj koji nije u Sinoptiku: ID pacijenta se prepisuje sa uputnice, narudžbenica je samo u registru
  laboratorije. Bez imena pacijenta (v0.32).
- Kartica, odštampana narudžbenica i registar (kolona „Sa uputnice”) kažu „Sa uputnice (lekar) · upisala
  laboratorija: tehničar, vreme”. Dalje je to obična narudžbenica: Preuzmi, Završeno i predato, rezultati u nalazu.
- Tehničar koji je pogrešno upisao narudžbenicu može da je otkaže dok je niko nije preuzeo („Još ▾”).
- Novo pravo `lab_paper` (tehničar i administrator) i opcija `lab_paper_order` (radna mesta Makroskop i Ostali
  računar laboratorije). Bez promene šeme baze.

## v0.60.0 — Nalepnice preparata: treće čitanje (GLM-OCR), dva od tri (2026-11-29)

- **Svaka nalepnica se čita tri puta** (Bojan, 29. nov: „Rapid, pa Tesseract, pa GLM”): RapidOCR i Tesseract kao
  do sada (preparat se odmah razvrstava kada pročitaju isti broj), pa u pozadini još jednom model **GLM-OCR**
  (zai-org, 1,3 milijarde parametara, MIT licenca, radi bez interneta na 127.0.0.1). Na 102 probne nalepnice
  (29. nov): 98 od 98 štampanih tačno, nijedna pogrešno razvrstana; rukom pisane ostaju za ručnu dodelu.
- **Pravilo dva od tri**: broj slučaja se upisuje samo kada ga pročitaju bar dva od tri programa. Kada su se
  RapidOCR i Tesseract složili, a GLM-OCR pročitao drugi broj, preparat ostaje na slučaju ali je **„za proveru”**:
  vidi se na slučaju (Preparati, „ZA PROVERU”, desni klik → Potvrdi ili Dodeli slučaju …) i u spisku „Za proveru…”
  pored Nerazvrstanih; oznaka nestaje kada ga neko potvrdi ili premesti. Preparat koji RapidOCR i Tesseract nisu pročitali isto
  GLM-OCR razvrstava samo ako se slaže sa jednim od njih; sam nikada. Kalup: važi onaj koji su pročitala dva.
- **Nalepnica se prvo okreće uspravno, pa tek onda čita** (Bojan, 29. nov: „apsolutno pravilo”): za svaku
  nalepnicu se prvo odredi položaj 0°, 90°, 180° ili 270° – po DataMatrix kodu na nalepnici (kada ga ima), po
  tekstu (broj slučaja razumne godine u jednom komadu, kalup ispod njega) ili okretanjem – i sva tri programa
  čitaju istu uspravnu sliku (GLM-OCR dobija sliku okrenutu za upamćeni ugao). Ništa pročitano sa slike čiji
  položaj nije utvrđen ne razvrstava preparat. Besmisleno čitanje znači da nalepnica verovatno nije dobro
  okrenuta: tada se ostali položaji čitaju još jednom sa oba programa; ako nijedan ne da broj, preparat ide u
  spisak **„Nalepnica nije orijentisana ili je nečitljiva”** (dugme u Nerazvrstanim) sa slikom nalepnice,
  dugmetom „Okreni 90°” i „Pročitaj ponovo ovako” (broj pročitan tako je ručna dodela, pa ga vide svi
  računari). Na 102 probne nalepnice u sva četiri položaja (408 slika): nijedna pogrešno razvrstana.
- **Bezbednost**: bez Tesseract-a (nije instaliran ili nije uspeo) RapidOCR više ne razvrstava sam. Okrenuta
  nalepnica čiji su broj i „/gg” u dva okvira davala je pogrešan broj (000029 nad /25 12624 → 29/25); takvi
  preparati sada čekaju drugo čitanje.
- **Gde radi**: model nije u zip-u (~1,5 GB) – „Preuzmi model za nalepnice.bat” ga jednom preuzima u
  modeli\ocr (sa Nvidia karticom i verziju za karticu); folder se kopira USB-om ili preko deljenog foldera. Čita
  svaki računar koji ima model i uključen je: podrazumevano Skladište preparata i Jak računar, Administrator menja
  za svaki računar (Fotografije/Sken → Sken). Posao je zajednički red u bazi (tabela ocr3_queue, pravi se kada
  zatreba, bez promene šeme): računar uzima po nekoliko nalepnica, zauzeće ističe posle 10 minuta, svako čitanje
  se upisuje jednom. Na grafičkoj kartici oko 1 s po nalepnici, na procesoru 10–20 s, niskim prioritetom.
- **Bez modela nije tiho**: prozor indeksiranja pokazuje koliko nalepnica čeka i koji računar čita, a kada nijedan
  ne čita, upozorenje (i Administratoru ispod preparata). Nalepnice pročitane pre v0.60 čitaju se treći put same.
- Red za treće čitanje prima i druge vrste slika (ocr3.register), za tekst sa fotografija makroskopije kasnije.

## v0.59.1 — Brzo osvežavanje između Makroskopije i Makroskopa (2026-11-29)

- **Makroskopija i Makroskop vide izmene jedno drugog za 2 sekunde** (Bojan, 29. nov): računari sa radnim mestom
  „Makroskopija” i „Makroskop” proveravaju promene na svake 2 s umesto 15 s – makroskopski opis i uzorkovanje
  tehničara, tablu i naloge laboratorije, nalepnice i kod slučaja, fotografije. Ostali računari ostaju na opštem
  intervalu.
- **Oba intervala podešava administrator** u Podešavanja → Radna mesta računara…, odeljak „Osvežavanje”: opšte
  osvežavanje 2–120 s (podrazumevano 15 s) i „Brzo osvežavanje: Makroskopija i Makroskop” 1–15 s (podrazumevano
  2 s). Važe za sve računare, bez ponovnog pokretanja: svaki računar preuzme novu vrednost već pri sledećoj
  proveri (ista provera čita i brojače i oba intervala, jednim kratkim čitanjem).
- **Provera je i dalje jedno kratko čitanje** male tabele brojača, bez upisa i bez zadržavanja baze; prikaz se
  ponovo čita samo kada se promenila oblast koju prozor pokazuje. Provera čeka tuđi upis najviše 0,3 s (čuvanje i
  dalje čeka do 15 s), pa nikada ne zaustavlja prozor.
- **Spor deljeni folder**: kada provera ne uspe zbog tuđeg upisa ili traje duže od pola brzog intervala, računar
  sam pređe na opšti interval na 5 minuta, bez ikakvog upozorenja korisniku, pa se vrati na brzi. Svaki takav
  prelazak se beleži u `%LOCALAPPDATA%\Sinoptik\osvezavanje.log` za proveru na više računara.
- **Izmereno vreme provera**: svaki uključen računar jednom u minuti upiše prosečno i najduže trajanje svojih
  provera u poslednjih 10 minuta; administrator ga vidi u koloni „Provera osvežavanja” i ispod podešavanja (za
  ovaj računar), da proceni koliko nisko sme da ide.
- **Ništa od kucanja se ne gubi**: otvoren slučaj u kome ništa nije menjano osvežava se kao i do sada, ali kursor
  ostaje u istom polju i na istom mestu, a obrazac na istoj visini. Dok traje diktiranje, slučaj se ne osvežava
  sam – kao i kada je tekst izmenjen, pojavljuje se obaveštenje „… je u međuvremenu sačuvao ovaj slučaj” sa
  „Učitaj sačuvanu verziju” / „Nastavi rad”.
- **Kada se Sinoptik vrati u prvi plan**, provera se radi odmah, ne čeka sledeći interval (sopstveno čuvanje prozor
  već prikazuje, a drugi računar ga vidi pri svojoj sledećoj proveri). Provera nove verzije programa ostaje na
  opštem intervalu (ne na svake 2 s).
- Šema baze se ne menja (podešavanja i izmerena vremena su u tabeli `settings`).

## v0.59.0 — Model odeljenja za diktiranje (2026-11-29)

- **Zajednički model odeljenja** (Bojan, 29. nov: dolaze novi specijalizanti): pored ličnog modela svakog korisnika
  računar za obuku pravi i jedan model diktata za celo odeljenje, obučen na ispravljenim diktatima svih korisnika
  zajedno, tako da zna naše stručne reči i način diktiranja. **Novi korisnik od prvog dana diktira njime**, bez
  ikakvog podešavanja, dok njegov lični model ne postane bolji.
- **Koji model diktira** (konačni prolaz; brzi prikaz uživo ostaje na osnovnom turbo modelu): lični model ako
  postoji i na test skupu tog korisnika pravi manje grešaka od modela odeljenja; inače model odeljenja ako postoji;
  inače osnovni Whisper. Bira se pri prijavi; u statusnoj traci piše „Diktiranje: model odeljenja vN” ili
  „lični model vN”.
- **Lično učenje ostaje odvojeno**: lični model i dalje uči samo iz diktata svog korisnika, na osnovnom modelu
  (nezavisno od modela odeljenja).
- **Obuka** (isti zadatak „Obuka diktata”, na 14 dana): prvo model odeljenja, pa lični modeli. Model odeljenja
  nastavlja svoj LoRA adapter na snimcima za obuku svih korisnika (test snimci nikada). Da jedan korisnik koji
  mnogo diktira ne preovlada, svako daje najviše max(2 h, medijana korisnika) po obuci, a ukupno najviše 40 h
  (`[obuka] odeljenje_sati`; ravnomerno kad je više); prvo idu prekucani („tačni”) diktati.
- **Usvaja se samo bolji**: novi model odeljenja se meri na prvih 1 h test skupa svakog korisnika
  (`[obuka] odeljenje_test_sati`) i usvaja samo ako je prosečna greška po korisniku manja od prethodnog (prvi:
  od osnovnog modela); inače ostaje prethodni.
- **Brisanje snimaka**: snimak za obuku se briše tek kad su ga iskoristile obe obuke (lična i odeljenja); kad je
  model odeljenja isključen, posle lične kao ranije. Obuka koja padne ne briše ništa.
- **Administrator** (Podešavanja → Učenje diktata…): novi deo „Model odeljenja” – uključeno/isključeno (isključen
  se ne obučava i ne koristi), važeća verzija, tabela po korisniku posle svake obuke (greška osnovnog, modela
  odeljenja i ličnog modela i koji se koristi), „Vrati prethodni model odeljenja”, „Izvezi model odeljenja…”
  (USB; uvozi se postojećim „Uvezi model na ovaj računar…”). Paket je u `diktat_modeli\@odeljenje\` i stiže na
  računare za diktiranje kao lični modeli. Obaveštenje o čuvanju diktata pominje i model odeljenja.
- **Šema baze 17**: kolona `dictation_clips.dept_round_id`.
- Nije isprobano na pravoj grafičkoj kartici (kao ni lična obuka): logika (izbor snimaka, granica po korisniku,
  merenje, usvajanje, brisanje, izbor modela, paketi) proverena je testovima sa zamenskim modelom.

## v0.57.0 — Sve mere u milimetrima (2026-11-29)

- **Sve dužine se unose i štampaju u mm** (Bojan, 29. nov): 276 polja u 74 protokola koja su bila u cm (najveća
  dimenzija tumora, udaljenosti, veličina limfnog čvora, dužina segmenta, dimenzije preparata u Makroskopskom
  opisu…), tekstovi opcija (pT/pN definicije: „≤ 2 cm” → „≤ 20 mm”, „Manje od 0,1 cm” → „Manje od 1 mm”) i
  srpske CAP napomene. Polja koja su već bila u mm (margine, dubina invazije…) se ne menjaju. Identifikatori
  pitanja ostaju isti.
- **Kriterijumi stadijuma su isti**, samo izraženi u mm: svi predlozi pT/pN po veličini (pluća, štitasta žlezda,
  pankreas, GIST i AFIP rizik, meka tkiva, glava i vrat, testis, filodes…) računaju u mm. Provereno poređenjem
  stare verzije (cm) i nove (×10 mm) na 182.500 slučajnih kombinacija odgovora svih protokola – nijedna razlika;
  testovi na samim graničnim vrednostima u `tests/test_units_mm.py`.
- **Šema baze 16**: sačuvani odgovori starih slučajeva (nacrti, potpisani, zamenjene verzije, dodaci) množe se sa
  10 jednom, pri prvom pokretanju nove verzije (posle rezervne kopije, jedan računar u isto vreme), tako da stari
  slučaj otvoren ili odštampan pokazuje istu stvarnu veličinu u mm. Popis polja je u `sinoptik/data/cm_to_mm.json`.
  Tekst potpisanog izveštaja ostaje tačno onakav kakav je potpisan (u cm). Slobodan tekst dimenzija („3 x 2”)
  pretvara se samo kad je samo brojevi; inače ostaje kako je napisan, uz „cm” kad jedinica nije navedena.
- **Ostaju u cm**: dužina tela, obim potkolenice i debljina potkožnog masnog tkiva trbuha na obdukciji (telesne
  mere), zapremine (cm³) u napomenama, raspored koda slučaja na A4 i veličine nalepnica.
- **Predlog teksta** predlaže mere u mm: naučene rečenice nemaju brojeve, samo oznake (⟦DIM:cm⟧ → ⟦DIM:mm⟧), a
  lokalni model za prepisivanje dobija uputstvo da mere piše u mm. Stari tekstovi se ne prepisuju.
- **Diktiranje** ne pretvara jedinice: piše ono što je izgovoreno; početni primer za Whisper je sada u mm.
- **Ispravka – bubreg**: predlog pT prema veličini (pT1a ≤ 40 mm, pT1b ≤ 70 mm, pT2a ≤ 100 mm, pT2b) sada čita
  veličinu najvećeg tumora iz pitanja „Kod više tumora dokumentovati veličinu najvećeg” – ranije se za bubreg
  predlog po veličini nije pojavljivao. Ostaje samo predlog; izabrani pT se ne menja.
- Izvoz za registar: dogovoriti jedinicu sa registrom (`docs/REGISTAR.md`, tačka 6). `tools/cm_to_mm.py` pretvara
  šablone (i `tools/capconv/build.py` ga koristi za nove).

## v0.56.0 — Imunohistohemija na više kalupa u jednom slanju (2026-11-29)

- **„Dodaj kalup”** ispod spiska antitela (levo, ispod „+”) u traci „Dodatna obrada materijala”, kada je izabrana
  Imunohistohemija: dodaje još jedan kalup istog slučaja sa svojim poljem „Kalup” i svojim antitelima (npr. A1:
  CK7, CK20; B2: Ki-67). Prvi kalup je kao do sada. Kalup dodat greškom uklanja se dugmetom „Ukloni kalup” dok
  nema nijedno antitelo.
- **Jedno slanje, narudžbenica po kalupu**: sve se proverava odjednom, upozorenje o isteklom roku antitela dolazi
  jednom za sve kalupe, pitanje „samo elektronski / i odštampaj” jednom, a u laboratoriju ide po jedna narudžbenica
  za svaki kalup (upisuju se sve zajedno ili nijedna). Zato svaki kalup ima svoju karticu na tabli, svoje
  „Na bojenju” oznake, stainer, papirnu narudžbenicu i redove u izveštaju. Isto antitelo može na različite
  kalupe; u jednom kalupu i dalje ne dva puta. Isti kalup upisan na dva mesta se odbija.
- Lekar na specijalizaciji na isti način predlaže više kalupa (po jedan predlog za kalup). Izmena predloga je i
  dalje za jedan kalup.
- **Izveštaj**: kada je imunohistohemija rađena na više kalupa, red „Imunofenotip” ide za svaki kalup posebno,
  redom kojim su naručeni: „Imunofenotip (kalup A1): CK7 pozitivan (jak); CK20 negativan.” Sa jednim kalupom red
  je potpuno isti kao ranije. Potpisani izveštaji se ne menjaju.
- Nema promene šeme baze (ostaje 15).
## v0.55.0 — Tamni izgled programa (2026-11-27)

- **Izgled: Svetla / Tamna / Kao sistem** (Bojan, 27.11.2026): u meniju korisnika (dugme sa imenom, gore desno)
  u prozoru za izveštavanje i na tabli laboratorije. „Kao sistem“ prati podešavanje Windows-a (svetli ili tamni
  režim) i menja se zajedno sa njim. Izbor važi odmah, bez ponovnog pokretanja.
- **Za svakog korisnika posebno, na tom računaru**: izbor se pamti lokalno (ne u zajedničkoj bazi). Prozor za
  prijavu koristi izgled poslednjeg korisnika na tom računaru; posle prijave važi izbor onoga ko se prijavio.
  Ko nije birao, ima svetli izgled kao do sada.
- **Sve boje na jednom mestu** (`sinoptik/ui/theme.py`): prozori, dijalozi, tabele, kartice table laboratorije,
  obrazac izveštaja, redovi imunohistohemije, predlog teksta, diktiranje i poređenje modela, Makroskopija,
  pretraga, podešavanja. Boje sa značenjem (crveno „U procesu IHC bojenja“, zelene završene kartice, sivo
  „Preuzeto u rad“, „Istekao rok“, upozorenja, obavezna polja *) imaju svetlu i tamnu vrednost, obe sa
  kontrastom teksta najmanje 4,5:1 (WCAG AA). U tamnom izgledu ivice polja, kvadratići i krugovi izbora su
  izvučeni svetlije da se vide.
- **Papir ostaje beo**: štampa i izvoz (narudžbenice, makroskopski opis, nalepnice, kod slučaja, PDF, Excel) su
  uvek crno na belom, i u tamnom izgledu; slika A4 lista u „Položaj koda na A4…“ ima beo papir. Fotografije i
  skenovi preparata se prikazuju neizmenjeni.
- Svetli izgled je kao ranije; nekoliko sivih i narandžastih tonova je malo potamnjeno da dostignu kontrast AA,
  a onemogućena dugmad i polja su malo čitljivija.
- Testovi: nova boja napisana van `theme.py` (bez oznake „# paper“) obara test; svaka boja sa značenjem se
  proverava na kontrast u oba izgleda; štampa u tamnom izgledu se proverava da je crna.

## v0.54.0 — Automatsko ažuriranje svih računara (2026-11-27)

- **Objavi verziju za sve računare…** (Podešavanja, samo administrator): zip prenosive verzije, ili verzija koja
  radi na ovom računaru, proverava se (ceo zip, verzija i šema baze iz zip-a), kopira u folder za ažuriranje na
  serveru (`azuriranje` pored baze, ili `[azuriranje] folder = …` u sinoptik.ini), kopija se proverava
  kontrolnim zbirom (SHA-256) i tek onda se objava (`objava.json`) zamenjuje u jednom koraku. Kada administrator
  pokrene noviju verziju od objavljene, program jednom pita da je objavi.
- **Svaki računar sam instalira objavljenu verziju** pri pokretanju (prvi korak programa, bez administratorskih
  prava i bez interneta): kopira je u `verzije\<verzija>\` pored programa, proverava veličinu i kontrolni zbir,
  raspakuje, proverava fajlove i tek tada prelazi na nju. Prekinuto kopiranje ili raspakivanje ne menja ništa i
  ponavlja se sledeći put. Prethodna verzija ostaje na disku. Prečice, `Sinoptik.bat` i noćni zadatak rezervne
  kopije rade kao do sada; računar sa bazom se ažurira u noćnom zadatku.
- **Modeli, sinoptik.ini, rečnik diktiranja i lokalni indeksi se ne diraju** i ne preuzimaju ponovo.
- **Otvoren program** proverava objavu na 15 s. Verzija bez promene baze se instalira pri sledećem pokretanju
  (dugme „Ponovo pokreni sada” u statusnoj traci). Prinudna (izbor administratora, verzija koja menja bazu,
  povratak, ili baza koju je drugi računar već nadogradio): obaveštenje i odbrojavanje 60 s; odbrojavanje čeka
  kraj diktiranja, a prozor sa unosom (npr. narudžbenica) mora prvo da se zatvori. Nesačuvan otvoren slučaj
  (izveštaj i Makroskopija tehničara) čuva se kao nacrt i vraća posle ponovnog pokretanja.
- **Starija verzija i novija baza**: umesto greške program kaže da je baza nadograđena i instalira objavljenu
  verziju.
- **Bazu nadograđuje jedan računar u isto vreme**: prvi ažurirani računar drži zaključavanje pored baze
  (`sinoptik.db.nadogradnja`, sa imenom računara i vremenom, osvežava se dok traju kopija i nadogradnja); ostali
  čekaju u redu uz poruku „Baza se nadograđuje na računaru X (od HH:MM)” i zatim samo otvaraju već nadograđenu
  bazu. Zaključavanje računara koji je ugašen usred posla preuzima se posle 2 minuta bez osvežavanja.
- **Povratak**: „Vrati prethodnu verziju” dok baza nije nadograđena novijom verzijom.
- Bez promene šeme baze. Testovi: `tests/test_update.py` (simulirani folderi, prekinute kopije).

## v0.53.0 — Indeksiranje jednom, na računaru gde su fajlovi (2026-11-27)

- **Fotografije indeksira samo računar makroskopije** (na kome je deljeni folder fotografija), a **preparate i
  nalepnice samo računar sa skenovima** (Storage). Taj računar čita folder sa svog diska (deljeni folder
  `\\RAČUNAR\Folder` prepoznaje kao svoj i čita ga lokalno), radi OCR nalepnica i posle svakog prolaza (na 2 min)
  objavljuje indeks u deljenom folderu baze, u podfolderu `indeksi` (`fotografije.db`, `preparati.db` i mali
  `.json` sa verzijom, pravilima, vremenom i kontrolnim zbirom). Upis je atomski: prvo pod privremenim imenom,
  pa preimenovanje.
- **Ostali računari više ne prolaze kroz foldere**: na 15 s pogledaju samo datum objavljenog indeksa i, kada je
  novi, preuzmu kopiju, provere kontrolni zbir i koriste je. Ispod fotografija i preparata piše čiji je indeks
  i od kada; ako se računar koji indeksira ne javlja 30 min, to piše crveno, a radi se sa poslednjim indeksom.
- **Ručna dodela preparata** ostaje u zajedničkoj bazi kao do sada i uvek pobeđuje OCR; računar koji indeksira
  je uzima pri svakom prolazu, ostali posle svake nove kopije.
- **Fotografije/Sken → Indeksiranje za sve računare** (administrator): „Ovaj računar indeksira … za sve
  računare” (samo dok nijedan računar nema radno mesto „Makroskopija (sto za uzorkovanje)” odnosno „Skladište preparata”; radno mesto
  uvek odlučuje i nikada ne objavljuju dva računara), „Preuzmi na ovaj računar (7 dana)” kada je računar koji indeksira
  isključen, „Završi preuzimanje”. Dugmad „Indeksiraj ponovo” i „Pročitaj ponovo sve nalepnice” na drugim
  računarima šalju zahtev računaru koji indeksira.
- **Indeksiranje bez prijave**: `Sinoptik.exe --indeksiranje` radi bez prozora i bez prijavljenog korisnika;
  dugme „Indeksiraj i bez prijave (sa Windowsom)” ga pokreće i stavlja u Startup. Otvoren program i program bez
  prozora nikada ne indeksiraju istovremeno na istom računaru. Zapis rada je u `C:\ProgramData\Sinoptik\sinoptik.log`.
- **Ništa se ne kvari pre podešavanja**: računar koji ne indeksira, a nema objavljenog indeksa za svoj folder,
  radi tačno kao do sada. „Uvezi kopiju indeksa…” (USB) ostaje. Sva pravila ostaju: svi podfolderi do dna, broj
  slučaja bilo gde u imenu, ponovno čitanje po verziji pravila, obaveštenje o kalupima koji nedostaju.
- Bez promene šeme baze (samo nova podešavanja u tabeli podešavanja).

## v0.52.0 — Radno mesto svakog računara i osvežavanje uživo na 15 s (2026-11-27)

- **Radno mesto računara** (Bojan, 27.11.2026): administrator svakom računaru dodeljuje jedno radno mesto u
  **Podešavanja → Radna mesta računara…**: Makroskopija (sto za uzorkovanje), Makroskop (tabla laboratorije i
  nalepnice), Patolog, Ostali računar laboratorije, Skladište preparata, Jak računar (obuka, model za tekst).
  Uloga se čuva u zajedničkoj bazi po imenu računara, pa ostaje i posle ponovne instalacije.
- **Nivo naloga i radno mesto zajedno**: korisnik vidi opciju samo ako je dozvoljavaju i njegov nivo i radno
  mesto računara. Računar bez uloge radi kao do sada; administrator vidi sve na svakom računaru.
  - Makroskopija: novi slučaj, makroskopski opis (samo taj prikaz), diktiranje, predlog teksta, ex tempore,
    nalepnice i kod slučaja, štampa, fotografije. Tehničar se ovde otvara pravo u prozor Makroskopija.
  - Makroskop: tabla laboratorije i „Makroskopija…“ za nalepnice i kod slučaja (bez diktiranja).
  - Patolog: izveštavanje, imunohistohemija, predlog teksta, fotografije i preparati, čitanje koda slučaja;
    bez diktiranja (model nije na ovom računaru).
  - Ostali računar laboratorije: samo tabla. Skladište preparata i Jak računar: prijavljuje se administrator.
  - Ako računar za nivo naloga nema posla, prijava to kaže i nudi prijavu drugim nalogom.
- **Osvežavanje uživo**: svaki otvoren Sinoptik na svakih 15 s (podešava administrator, 5–300 s) proverava jednu
  malu tabelu brojača u bazi i ponovo crta samo ono što se promenilo: listu slučajeva (zadržava mesto u listi),
  ranije nalaze pacijenta, otvoreni slučaj, zaključavanje, narudžbenice i imunohistohemiju, fotografije i
  preparate. Brojače vode okidači u samoj bazi, pa se broji svaka izmena sa svakog računara.
- **Kucanje se nikad ne prepisuje**: ako je kolega u međuvremenu sačuvao otvoreni slučaj, a vi ste nešto
  menjali, traka kaže ko i kada, uz **Učitaj sačuvanu verziju** ili **Nastavi rad**. Bez vaših izmena slučaj se
  odmah osveži.
- **Koji računar radi**: svaki pokrenut Sinoptik oko jednom u minuti upisuje svoju verziju, šemu baze, ko je
  prijavljen i kada je poslednji put viđen; administrator to vidi u istom prozoru.
- Tabla laboratorije i traka „Dodatna obrada materijala“ osvežavaju se na isti interval (ranije 20 s).
- Šema baze 15 (tabele `workplaces`, `changes` i okidači `live_*`).

## v0.51.0 — Učenje diktata: model uči glas svakog korisnika (2026-11-27)

- **Diktati se čuvaju za učenje** (Bojan, 27.11.2026): svaki konačni prolaz diktata čuva se kao FLAC
  (16 kHz mono), šifrovano (AES-GCM, ključ iz ključa baze), sa nasumičnim imenom fajla u folderu pored baze;
  veza sa korisnikom i slučajem je samo u šifrovanoj bazi. Uz snimak se čuvaju Whisperov tekst i delovi sa
  vremenima, a pri potpisivanju i potpisan tekst. Obaveštenje jednom po korisniku; administrator isključuje
  snimanje za sve.
- **Posebno za svakog korisnika**: diktati jednog korisnika uče samo njegov model.
- **▶ Reprodukuj** desno od 🎤 Diktiraj: pušta poslednji diktat polja (i posle ponovnog otvaranja slučaja).
- **🎓 Treniraj naš model (prekucaj tačan diktat)**: korisnik pusti svoj snimak (▶ Reprodukuj) i otkuca tačno
  izgovoreno; prvo snimci iz njegovog test skupa.
- **Uči odmah, bez obuke**: stručne reči korisnika idu u Whisperov početni tekst, a reči koje Whisper kod tog
  korisnika uporno piše pogrešno ispravljaju se same (bar 3 puta, 80% iste ispravke; administrator ih može
  isključiti).
- **Stalni test skup** po korisniku, do 20 h snimaka sa tačnim ili potpisanim tekstom; nikad se ne koristi za
  obuku i ne briše. Ostali snimci se brišu posle obuke koja ih je iskoristila; tekstovi ostaju.
- **Obuka na jačem računaru** (`Obuka diktata.bat`, zakazano `Zakazi obuku diktata.bat`, priprema
  `Pripremi racunar za obuku diktata.bat`): na 14 dana (podrazumevano; dnevno, nedeljno, mesečno), ili odmah
  dugmetom **Obuči model diktata**. Novi model se usvaja samo ako na test skupu korisnika pravi manje grešaka;
  prethodna verzija ostaje (**Vrati prethodni model**). Svaka obuka se upisuje u dnevnik.
- **Naučeno stiže samo**: računar za obuku upisuje usvojen model kao paket sa kontrolnim zbirovima u folder
  modela; računar za diktiranje ga pri prijavi korisnika kopira i proverava. Za računar bez pristupa folderu:
  **Izvezi model…** / **Uvezi model na ovaj računar…** (jedan fajl, USB).
- **Podešavanja → Učenje diktata…** (samo administrator): snimanje, interval, folderi, šta čeka po korisniku,
  upozorenje kad obuka kasni, ispravke, modeli, dnevnik.
- Šema baze 14 (tabele `dictation_*`). Uputstvo: `UCENJE_DIKTATA.md`.

## v0.50.0 — Predlog teksta iz potpisanih izveštaja (2026-11-27)

- **✎ Predlog…** pored polja Opis u Makroskopskom opisu i pored novog polja Mikroskopski opis: predlog teksta
  rečima patologa, iz izveštaja koje je potpisao, za isti protokol i isti (ili najsličniji) nalaz. Podaci iz
  protokola (dimenzije, masa, dužina, broj fragmenata, broj kaseta iz ključa kaseta) upisuju se sami, sa
  pravilnim oblikom reči (1 blok, 2 bloka, 5 blokova). Šta program ne zna ostaje „[___ …]” i izveštaj se ne
  potpisuje dok se ne popuni.
- **Stil i period**: *Moj stil* ili *Odeljenje*, poslednjih 6, 12 ili 24 meseca. Kartica **Najčešće
  formulacije** pokazuje rečenice sa brojem upotreba za 6, 12 i 24 meseca.
- **Čiji stil**: potpisan tekst se računa kao stil patologa koji ga je potpisao (i kada ga je otkucao tehničar).
  Lekar na specijalizaciji i tehničar dobijaju stil patologa kome je slučaj dodeljen; nedodeljen slučaj stil
  odeljenja.
- **Uči odmah**: svaki potpisan izveštaj odmah ulazi u predloge; izmena izveštaja zamenjuje stari tekst,
  obrisan slučaj se briše. Pri prelasku na ovu verziju naučeni su svi ranije potpisani izveštaji.
- **Bez podataka o pacijentu**: pre učenja se svaki broj, mera, broj slučaja, datum i šifra kasete zamenjuju
  oznakom, pa nijedan podatak jednog pacijenta ne prelazi u izveštaj drugog.
- **Netumorski šabloni** (svih 9) dobijaju neobavezno polje **Mikroskopski opis** (slobodan tekst, štampa se u
  izveštaju kada je popunjeno).
- **Prepiši mojim stilom** (nije obavezno): lokalni jezički model bez interneta (llama.cpp, npr. Gemma 4 E4B) na
  ovom računaru ili na jačem računaru u bolnici. Model vidi samo tekst bez brojeva i ne sme da napiše brojku;
  podatke upisuje program. `Preuzmi model za predlog teksta.bat` preuzima program i model u `modeli\predlog\`
  (nisu u paketu, kao modeli za diktiranje).
- **Samo administrator** (Podešavanja → Predlog teksta): ponovno učenje, uvoz srpske MKB-10 liste (rečnik
  stručnih termina za model), uključivanje modela i adresa računara sa modelom (samo bolnička mreža).
  Korisnici dobijaju predlog i, kada administrator uključi model, dugme za prepis.
- **Za kasnije učenje sopstvenog modela**: pamti se svaki prihvaćeni predlog i tekst koji je na kraju potpisan
  (bez brojeva).
- Šema baze 13 (tabele wording_*). Uputstvo: `docs/PREDLOG_TEKSTA.md`.
## v0.49.0 — Imunohistohemija u obrascu izveštaja: polje za svako antitelo i red „Imunofenotip” (2026-11-27)

- **Polja dolaze sa narudžbenicom.** Kad patolog pošalje imunohistohemiju (ili potvrdi predlog lekara na
  specijalizaciji), obrazac izveštaja dobija odeljak „IMUNOHISTOHEMIJA” sa jednim sivim redom za svako naručeno
  antitelo, odmah posle odeljaka protokola (pre odeljka „Šifre”); i u nalazu je red „Imunofenotip” pre šifara.
  Kasnije narudžbenice dodaju redove; otkazana narudžbenica ih uklanja.
- **Kvačica za svako antitelo, „Na bojenju…”**: na kartici imunohistohemije u „U radu” tehničar štiklira antitela
  koja su otišla na bojenje (jedno po jedno ili „Sva antitela”). Za štiklirano antitelo patolog ispod reda vidi
  crveno **„U procesu IHC bojenja”**; za ostala „Preuzeto u rad – bojenje nije započeto”. Kvačica može da se skine
  dok je kartica u radu, „Vrati u naručene” ih briše, za „Završeno i predato” nisu potrebne. Kartica pokazuje
  „Na bojenju: 2/5”; ko i kada se čuva na liniji antitela i u dnevniku laboratorije. Nije na štampanoj
  narudžbenici. Ostali rad laboratorije je isti kao do sada.
- **Otključavanje**: kada je kartica zelena („Završeno i predato”), patolog (i lekar na specijalizaciji u nacrtu)
  upisuje za svako antitelo rezultat (Pozitivan, Fokalno pozitivan, Mrljasto (patchy) pozitivan, Negativan,
  Neinterpretabilan), procenat ćelija (obavezan za fokalno i mrljasto, neobavezan za Pozitivan), intenzitet (Jak,
  Umeren, Slab, Mozaičan; obavezan za pozitivne i delimično pozitivne) i kratku napomenu. „Nije moguće” ostavlja
  redove sive, sa razlogom.
- **Nalaz**: jedan red „Imunofenotip: …” – pozitivni, pa delimično pozitivni, pa negativni, pa neinterpretabilni.
  Zamenjuje tabelu „Imunohistohemija” iz v0.38; dugmad „Dodaj red” i „Ukloni” više ne postoje.
- **Finalizacija** je zaustavljena dok završeno antitelo nema potpun rezultat; ako bojenje još traje, program pita,
  a ta antitela se kasnije dodaju kao dodatak („Imunohistohemija – dodatak…”).
- **Baza prelazi na šemu 12**: tabele `ihc_results` i `ihc_result_log` (rezultat po liniji antitela, sa istorijom
  ko i kada) i kolone `staining_by`, `staining_name`, `staining_at` u `lab_order_antibodies` (kvačica).
  Nacrti sa tabelom iz v0.38 dobijaju redove nove vrste; potpisani izveštaji ostaju kakvi su. Pre
  prelaska se pravi kopija baze. Svi računari moraju da pređu na ovu verziju zajedno.
- **Izvoz**: JSON nosi rezultate po antitelu i red „Imunofenotip”; HL7 ima OBX za svako antitelo; list „Antitela” u
  evidenciji laboratorije ima kolone Rezultat, Procenat, Intenzitet i Napomena.
- **„Bojer” je sada „Stainer”**: dugme „Stainer…” na kartici, kolona „Stainer” u evidenciji, vrsta aparata „Stainer”
  i zapis u dnevniku laboratorije.

## v0.48.0 — Ex tempore: makroskopija, nalaz i, po potrebi, drugi broj za redovnu obradu (2026-11-27)

- **Ex tempore se označava pri unosu novog slučaja** (polje „Ex tempore” pored broja), u prozoru izveštaja i u
  prozoru „Makroskopija…” laboratorijskog tehničara. Slučaj dobija svoj broj i u tom trenutku ima samo
  Makroskopski opis.
- **Makroskopija završena**: tehničar (ili lekar) posle makroskopskog opisa klikne dugme i slučaj prelazi u drugu
  fazu – u listi slučajeva piše „ET … · čeka ex tempore nalaz”. Ništa se ne zaključava: patolog i dalje može da
  menja makroskopski opis.
- **Ex tempore nalaz** piše i potpisuje patolog kao do sada (samo Makroskopski opis + EX TEMPORE NALAZ, bez
  parametara protokola).
- **Drugi broj se više ne pravi sam.** Kad je ex tempore potpisan, „Dodeli broj za redovnu obradu…” daje istom
  materijalu broj nnnn+1/yy (ponuđen je; dozvoljen je i raspon koji počinje tim brojem). Ako taj broj već pripada
  drugom slučaju, ništa se ne dodeljuje. Nije obavezno – ex tempore može da ostane sa jednim brojem.
- **Makroskopski opis je zajednički**: u novi slučaj se prepisuje ceo, a posle toga je to jedan tekst – čuvanje u
  jednom slučaju upisuje isti tekst i u drugi (oba slučaja to beleže u istoriji). Potpisan tekst ex tempore nalaza
  ostaje kakav je potpisan; dok je redovni slučaj potpisan, opis se menja kroz „Izmeni izveštaj” tog slučaja.
- **Povezani slučaj** je običan slučaj (protokol, parametri, narudžbenice) i nosi oba broja: u naslovu, u listi
  („815/26 (ex tempore 812/26)”), u izveštaju („Deo materijala je upućen na ex tempore analizu pod brojem …”) i
  dugme „Ex tempore: 812/26 →” otvara ex tempore nalaz. Ex tempore slučaj nosi samo svoj broj (u prozoru stoji
  samo tiha veza „Redovna obrada: …”).
- **Pretraga i indeksi**: bilo koji od dva broja nalazi oba slučaja – prvo slučaj čiji je to broj, pa drugi uz
  oznaku „povezan” – u listi levo i u Pretrazi. Fotografije i skenirani preparati (i EXT) pod ex tempore
  brojem vide se i u povezanom slučaju, označeni „Ex tempore 812/26”; materijal pod redovnim brojem samo u
  povezanom slučaju. Skeniran kod slučaja otvara slučaj čiji je to broj.
- Baza prelazi na šemu 11 (faza ex tempore slučaja i veza povezanog slučaja); pre prelaska se pravi kopija baze.
  Parovi napravljeni ranijim pravilom nnnn+1 postaju povezani slučajevi kad se to jednoznačno vidi iz baze, ostali
  ostaju kakvi su bili. Svi računari moraju da pređu na ovu verziju zajedno.

## v0.47.0 — Bojer na kartici imunohistohemije i spisak aparata (2026-11-27)

- **Aparati…** na traci table laboratorije: spisak bojera i drugih aparata (naziv, vrsta Bojer / Drugo, model /
  serijski broj, napomena). Dodaju ga, menjaju i uklanjaju laboratorijski tehničar i administrator. Naziv je
  jedinstven među aparatima na spisku. Aparat na kome je rađena neka narudžbenica se ne briše nego samo uklanja sa
  spiska (može da se vrati), pa ranije narudžbenice i dalje pokazuju na čemu su rađene.
- **Bojer…** na kartici imunohistohemije u „U radu”: bojer za celu narudžbenicu i, kad je narudžbenica podeljena
  na više aparata, poseban bojer za pojedina antitela. Menja se dok je kartica u radu, zamrzava se pri
  „Završeno i predato”, briše se sa „Vrati u naručene”. Nije obavezan za završetak.
- Bojer piše na kartici (u radu i završenoj), u **Evidenciji laboratorije** (kolona „Bojer”, i u listu
  „Antitela” za svako antitelo) i u dnevniku laboratorije. Ne ide u izveštaj ni na odštampanu narudžbenicu.
- Baza prelazi na šemu 10 (tabela aparata i bojer uz narudžbenicu i antitela); pre prelaska se pravi kopija baze.
  Svi računari moraju da pređu na ovu verziju zajedno.

## v0.46.1 — Lekar na specijalizaciji ne štampa (2026-11-27)

- **Lekar na specijalizaciji** više ne štampa ništa: nema dugme **Štampa ▾** (makroskopski opis), a štampa
  makroskopskog opisa i papirne narudžbenice laboratorije ga odbija i kad bi se otvorila na drugi način.
  Patolog, tehničar i administrator štampaju kao do sada. „Kopiraj izveštaj” ostaje. Baza se ne menja (šema 9).

## v0.46.0 — Antitelo kome je istekao rok može da se naruči, uz upozorenje (2026-11-27)

- **Istekao rok više ne blokira narudžbenicu**: antitelo kome je istekao rok lota ostaje u spisku, može da se
  izabere i piše „CD30 (istekao rok 31.10.2026.)” u boji upozorenja. „Nije dostupno” i dalje ne može da se naruči,
  a rok koji ističe danas se ne računa kao istekao.
- **Jedno upozorenje po narudžbenici**: pri slanju se jednom pokazuju sva antitela kojima je istekao rok, sa
  datumima, i dugmad „Pošalji” / „Otkaži”. Specijalizant ga dobija kad predlaže, patolog ponovo kad potvrđuje
  predlog; procena je na dan slanja.
- **Oznaka ide uz narudžbenicu**: „Istekao rok: CD30 (31.10.2026.)” piše na kartici u laboratoriji, na
  odštampanoj narudžbenici i u pregledu narudžbenica lekara. Tehničar se ne pita ponovo. Podatak se čuva u
  dnevniku narudžbenice (bez promene šeme baze).

## v0.45.0 — Svaki nivo naloga vidi samo ono što sme da koristi (2026-11-27)

- Opcije koje nivo naloga ne sme da koristi više se ne prikazuju (ranije su neke bile sive ili su posle klika
  javljale da nisu dozvoljene). Lekar na specijalizaciji više ne vidi **Finalizuj**, **Dodatak**, **Izmeni
  izveštaj**, **Obriši slučaj**, a u pregledu narudžbenica laboratorije **Potvrdi i pošalji** i **Odbij**.
  **Pročitaj ponovo sve nalepnice…** (Fotografije/Sken) vidi samo administrator.
- Opcija koju nivo sme da koristi, ali ne u ovom trenutku (nijedan slučaj nije otvoren, izveštaj je potpisan,
  rok od 3 dana za izmenu je istekao), ostaje vidljiva i siva, kao do sada.
- Vidljivost dolazi iz jedne tabele (auth.UI_OPTIONS) na istim pravima koja proveravaju radnje i baza; sve
  postojeće provere ostaju. Bez praznih menija i suvišnih separatora; dugme **Laboratorija** je meni samo kad
  ima više od jednog izbora. Ko sme šta – nepromenjeno. Baza se ne menja (šema 9).

## v0.44.0 — Nalepnice i kod slučaja štampa samo laboratorijski tehničar (2026-11-27)

- **Nalepnice kasetica i pločica** i **kod slučaja** (bar kod / QR, Štampa ▾ → Štampaj kod slučaja…) štampaju
  samo **laboratorijski tehničar** i **administrator**. Patolog i lekar na specijalizaciji ne vide dugme
  „Nalepnice” ni „Štampaj kod slučaja…”, a prozori za štampu ih odbijaju i kad bi se otvorili na drugi način.
- Tehničar sada u prozoru **Makroskopija…** (sa table laboratorije) ima dugme **Nalepnice** (kasetice i pločice)
  i **Štampa ▾ → Štampaj kod slučaja…**.
- **Štampaj makroskopski opis…** ostaje svima koji otvaraju slučaj; za patologa i lekara na specijalizaciji list
  se štampa bez koda slučaja (broj slučaja ostaje kao tekst), a za tehničara i administratora sa kodom.
- Štampa naloga laboratorije, štampa izveštaja i skeniranje koda ostaju kao do sada. Baza se ne menja (šema 9).

## v0.43.1 — Fotografije: ceo deljeni folder, bilo kako da se folderi zovu (2026-11-27)

- **Broj slučaja bilo gde u imenu**: folder ili slika se prepoznaje i kad broj nije na početku imena
  (`dojka 812-25`, `Pacijent 4444-22 deo 2`, `EXT 333-26`). Datumi (`25-11-26`, `2026-11-25`) se ne uzimaju za
  broj slučaja.
- **Linkovi i prečice do foldera** (junction, DFS, simbolički link) na deljenom folderu se sada prolaze, jednom,
  bez vrtenja u krug. Isto važi i za folder skenera preparata.
- Uz `.jpg`/`.png`/`.tif` indeksiraju se i `.heic`, `.heif`, `.webp`, `.jfif`, `.gif` (i video `.m4v`, `.3gp`).
- **Fotografije/Sken**: piše koji folder se prolazi („svi podfolderi do dna, bilo kako da se zovu”), koliko je
  slika pronađeno, koliko ih je dodeljeno slučaju, koliko je bez broja (sa spiskom foldera) i koliko foldera
  nije moglo da se pročita (preskočeni su, prolaz ide dalje, spisak je ispod).
- Ako je za folder fotografija izabran folder jedne godine (`…\2026`), program to kaže i nudi folder iznad, da
  se indeksiraju sve godine. Uklonjen je stari opis rasporeda `<folder>\2026\1234-26`, a poruka „folder … ne
  postoji” zamenjena je porukom da za slučaj nema fotografija ni u jednom podfolderu.
- Imena svih već indeksiranih fotografija se jednom ponovo razvrstavaju po novim pravilima.

## v0.43.0 — Laboratorijski tehničar unosi broj slučaja i makroskopski opis (2026-11-27)

- **Makroskopija na tabli laboratorije**: tehničar na svojoj tabli ima dugme „Makroskopija…” (Ctrl+M). Otvara se
  prozor izveštavanja samo za korak makroskopije: makroskopski opis sa diktiranjem, makroskopske fotografije slučaja
  i štampa makroskopskog opisa / koda slučaja (v0.42). Pregled izveštaja, raniji nalazi pacijenta, ICCR, napomene,
  preparati, ex tempore, finalizacija, dodatak, istorija, brisanje, izvoz, pretraga i podešavanja se ne vide.
- **Novi slučaj**: tehničar upisuje broj slučaja (isti oblici kao i ostali: nnnnn/yy i raspon nnnnn-nnnnn/yy), ID
  pacijenta, bira protokol i, ako zna, patologa. Ako patolog nije izabran, slučaj je **„nedodeljen”** i vidi ga
  svaki patolog i lekar na specijalizaciji, dok ga neko ne preuzme izborom u polju „Patolog”.
- **Postojeći slučaj**: tehničar otvara bilo koji slučaj kucanjem broja ili skeniranjem koda slučaja (u listi levo
  su samo slučajevi koje je on uneo) i dopisuje makroskopski opis. Broj slučaja, ID pacijenta, protokol i patologa
  postojećeg slučaja menja patolog. Potpisan (finalizovan) slučaj je i za tehničara samo za čitanje.
- **Pravila čuva i baza, ne samo prozor**: čuvanje koje bi kod tehničara promenilo bilo šta van makroskopskog
  opisa, broj, pacijenta, protokol ili patologa postojećeg slučaja, ili potpisalo izveštaj, odbija se. U istoriji
  izmena ostaje ko je sačuvao; „Makroskopski opis uradio/la” se popunjava imenom prvog ko je uneo opis, kao i do sada.
- **Promena protokola čuva makroskopski opis**: kada patolog promeni protokol, zajednički deo makroskopskog opisa
  (fiksacija, oznaka, broj delova, dimenzije, opis, ključ kaseta, ko je uradio) ostaje. Gube se, kao i ranije,
  elementi samog starog protokola (npr. veličina i lokalizacija tumora) i stavke koje novi protokol nema (npr.
  masa preparata kada resekcija postane biopsija). Do sada se pri promeni protokola gubio ceo opis.
- Bez promene baze (šema ostaje 9).

## v0.42.2 — Razmaci oko „/” u broju slučaja nikad nisu bitni (2026-11-27)

- **Nalepnice preparata**: broj kao `10926    /    26` (dva ili više razmaka između broja i „/” ili između „/” i
  godine) sada se čita kao 10926/26, i kod EXT nalepnica (`EXT 10926   /   26`). Uzrok je nađen na nacrtanim
  nalepnicama (17 od 120 nisu bile pročitane): kod širokog razmaka RapidOCR vidi „/” kao zaseban znak i čita ga kao
  „_”, „|”, „1” ili duplo „/”, ili ubaci tačkicu iz razmaka kao cifru; Tesseract je takav red onda čitao kao red
  kalupa, a kad je „/” daleko dodavao je cifru (`109268/26`). Sada se razmak pre drugog čitanja sužava, a broj i
  „/yy” koje je OCR stavio u dva reda spajaju se. Na istih 120 nalepnica: 0 pogrešnih.
- **Jedno pravilo za sva mesta**: kucani „Broj slučaja”, pretraga, imena fotografija i foldera, nalepnice i kod sa
  skenera prolaze kroz isto čišćenje: bilo koji i koliko god razmaka (tab, neprelomni razmak) oko „/” ne računa
  se, a „–” i slične crtice važe kao „-”.
- **Već indeksirano se ispravlja samo**: preparati koji su ranije ostali bez broja slučaja čitaju se još jednom
  (jednom, pri prvom pokretanju ove verzije; ručno dodeljeni se ne diraju), a imena svih fotografija se
  ponovo razvrstavaju po novim pravilima. Isto važi i za kopiju indeksa uvezenu sa računara sa starijom verzijom.

## Bez nove verzije — uklonjen alat za otkrivanje veze sa BIRPIS-om (2026-11-26)

- Uklonjen samostalni alat `tools/birpis-otkrivanje` (PowerShell skripte za IT) i njegov korak u Windows CI-ju. Od povezivanja sa BIRPIS-om se odustalo; Sinoptik radi samo u lokalnoj mreži. Aplikacija se ne menja.

## v0.42.1 — Jedan kod, manji, broj sitno ispod (2026-11-26)

- Štampa se **samo jedan kod**, sa brojem slučaja nnnnn/yy **sitnim slovima** (oko 8 pt) centriranim ispod.
  Vrsta koda se bira u **Podešavanja → Položaj koda na A4…** („Vrsta koda”): **Bar kod (Code 128)**,
  podrazumevano, jer ga čitaju i najjeftiniji 1D i 2D skeneri, ili **QR kod** (manji, samo za 2D skenere). Važi za
  sve računare (administrator).
- Ceo znak (kod, broj i prazna ivica oko koda) staje u **najviše 4 × 2 cm**: bar kod za najduži broj 15000/26 je
  oko 3,6 × 1,7 cm (modul 0,254 mm), QR kod oko 1,5 × 1,9 cm (modul 0,508 mm). Širine modula su celi tačkice
  štampača od 300, 600 i 1200 dpi, pa su crte oštre. U testovima nezavisan čitač čita oba pri 300, 600 i 1200 dpi.
- Mreža za položaj prikazuje mesto izabrane vrste koda (bar kod 4 × 2 polja, QR 2 × 2); podrazumevano gore desno.
- List sa više primeraka za sečenje: 44 bar koda ili 99 QR kodova na jednom A4 listu.
- Skeniran kod koji se otvori upisuje broj i u **pretragu levo**, pa lista pokazuje taj slučaj. Ako se na pitanju
  „Otvoriti ga?” izabere Ne, ništa se ne menja.

## v0.42.0 — Kod slučaja na papiru i čitanje skenerom (2026-11-26)

- **Štampa ▾** (traka sa alatima, pored „Nalepnice”):
  - **Štampaj makroskopski opis…** – list koji ide uz preparate: naslov, broj slučaja, ID pacijenta, protokol,
    vreme štampe i **kod slučaja** na svakoj strani; ispod sve uneto u prikazu „Makroskopski opis” (i
    elementi isključeni iz izveštaja, jer list ide uz materijal). Duži opis prelazi na više strana („strana 1/2”).
  - **Štampaj kod slučaja…** – samo kod: jedan primerak na izabranom mestu lista, ili više primeraka na jednom A4 listu
    (do 20 na strani) sa isprekidanim linijama za sečenje.
  - Štampa ide kroz običan Windows dijalog za štampu: bilo koji kancelarijski štampač, običan papir.
- **Podešavanja → Položaj koda na A4…** (administrator, važi za sve računare): A4 list podeljen na polja od 1 cm
  (21 kolona × 29 redova, brojevi su centimetri od ivice papira); klik na polje bira gornji levi ugao koda, a
  prikazano je mesto koje kod zauzima (oko 8 × 2 cm). Kod ne ulazi u ivicu od 1 cm, koju kancelarijski štampači ne
  štampaju; klik preblizu ivice se vraća unutra. Na tom mestu je kod na svakoj strani makroskopskog opisa (tekst
  ga obilazi) i na jednom kodu slučaja; list sa više primeraka za sečenje ima svoj raspored. Podrazumevano: gore
  desno. Položaj se meri od ivice papira, pa je isti na svakom štampaču.
- **Kod slučaja** nosi samo broj slučaja nnnnn/yy, bez vodećih nula; za raspon (110-114/26) prvi broj (110/26).
  Štampaju se jedan pored drugog **QR kod** (2D skeneri, telefon) i bar kod **Code 128** (najjeftiniji 1D
  skeneri), sa brojem krupnim slovima. Oba koda pravi sam program (bez novih paketa u prenosivoj verziji); u
  testovima ih čita nezavisan čitač (zxing-cpp) sa slike odštampanog bloka pri 300 i 600 dpi.
- **Čitanje:** USB skener u režimu tastature (bez drajvera). Program prepoznaje skeniranje po brzini (niz cifara
  sa najviše 60 ms između znakova, na kraju Enter) i po sadržaju (cifre, jedan bilo koji razdelnik, dve cifre:
  srpski raspored tastature često pretvori „/” u drugi znak). Skenirani znakovi ne upadaju u polje u kome je
  kursor; obično kucanje se ne menja (cifre se zadrže najviše 60 ms i vrate istim redom).
  - **Pravilo jednog minuta:** ako u programu nije bilo unosa (tastatura, klik ili točkić miša) bar minut,
    slučaj se otvara odmah; inače program pita „Skeniran je kod za slučaj 1234/26. Otvoriti ga?” (Da/Ne,
    podrazumevano Ne). Samo skeniranje se ne računa kao unos.
  - Otvaranje ide istim putem kao upis broja: raspon se nalazi po bilo kom broju, nivoi naloga važe, a
    nesačuvane izmene uvek prvo pitaju „Sačuvati ih pre nastavka?”. Ako slučaj ne postoji, program to kaže i
    nudi novi slučaj sa tim brojem (ništa se ne čuva samo od sebe). Više slučajeva sa istim brojem: lista levo.
  - Dok je otvoren neki prozor za dijalog, meni ili ekran za zaključavanje/prijavu, skeniranje se ne obrađuje.
- Šema baze se ne menja.

## v0.41.0 — Indeksiranje fotografija i preparata: najnovije prvo, bez preskakanja, indeks na računaru (2026-11-26)

- **Najnovije prvo, ništa preskočeno:** prolaz prvo popiše ceo folder (imena, veličine, datumi), pa obrađuje nove i
  izmenjene fajlove od najnovijeg ka najstarijem. Nikad ne staje kod prvog poznatog fajla, pa ni stari fajl koji
  nikad nije obrađen ne ostaje preskočen. Prekinut prolaz ostavlja ostatak za sledeći. Nalepnica koja nije mogla da
  se pročita pokušava se ponovo. Fajl koji je nestao označava se kao nestao, ne briše se.
- **Svi podfolderi:** i preparati se sada traže kroz sve podfoldere, do dna (ranije do 6 nivoa).
- **Indeks na računaru:** `%LOCALAPPDATA%\Sinoptik\indeks\fotografije.db` i `preparati.db`, sa putanjama u odnosu na
  izabrani folder. Fotografija ili preparat se obrađuju jednom; posle samo ako im se promene veličina ili vreme.
  Prvi put se indeks preparata puni iz zajedničke baze, pa se ništa ne čita ponovo. Ručne dodele preparata pišu se
  i u zajedničku bazu, pa važe na svim računarima i imaju prednost nad pročitanom nalepnicom. Starije verzije i dalje
  rade sa zajedničkom tabelom.
- **Kopija indeksa:** u prozoru Fotografije/Sken „Otvori folder indeksa” i „Uvezi kopiju indeksa…”. Uvoz dodaje ono
  što na računaru nedostaje (ono što računar već ima ostaje), a zatim prolaz proverava sve prema folderu.
- **Stanje:** Fotografije/Sken pokazuje indeksirano i preostalo, za fotografije i za preparate.
- **Preparati koji nedostaju:** crveno upozorenje u panelu Preparati navodi kalupe koji nedostaju između 1 i
  najvećeg (1, 2, 4, 8 → nedostaju 3, 5, 6, 7), posebno za EXTn. Kalup 00000 i nepročitan kalup se ne računaju, a
  kalup koji su dva čitanja različito pročitala računa se kao oba. Ispod su kandidati sa „?”: preparati bez broja
  skenirani istog dana, pa najbliži po vremenu; dodeljuju se kao i do sada (desni klik → Dodeli slučaju). Manje
  verovatno objašnjenje je da preparat nije skeniran ili nije mogao da se skenira.

## v0.40.1 — Štampači laboratorija po IP adresi i portu (2026-11-26)

- **Podešavanja → Štampači laboratorija…:** za svaku laboratoriju (Imunolab, Histolab) bira se **Način**:
  „Windows štampač (po nazivu)”, kao do sada, ili **„Mrežni štampač (IP adresa i port)”**: IP adresa ili mrežni
  naziv štampača i port (podrazumevano 9100). Adresa se proverava pri upisu (npr. 192.168.1.300 se ne prima), a
  „Sačuvaj” je isključeno dok adresa nije ispravna. Isti nivo naloga kao do sada (administrator).
- Narudžbenica za mrežni štampač se pretvara u PDF (A4, kao i do sada) i šalje pravo na port štampača (HP
  JetDirect, 9100), u PJL omotu sa ENTER LANGUAGE=PDF; u Windows ne treba dodavati štampač. Namenjeno za HP
  LaserJet Pro 4003dn i M404dn. Mrežni štampač važi za sve računare (i ispred podešavanja „Samo ovaj računar”).
- **Probna strana** šalje stranu sa nazivom laboratorije i adresom; greške su opisane rečima: štampač ne odgovara
  (5 s), odbio je vezu (pogrešan port), naziv nije pronađen, mreža nije dostupna.
- Ako štampa prave narudžbenice ne uspe (mrežni ili Windows štampač), narudžbenica ostaje u laboratoriji
  (elektronski), a program nudi **„Štampaj na drugom štampaču…”** (Windows dijalog) ili **„Sačuvaj kao PDF…”**.
- **Provera i dijagnostika:** red za štampač svake laboratorije (mrežni: dostupan ili ne; Windows: dodat na ovom
  računaru ili ne; nije podešen).
- Podešavanje se čuva tamo gde i naziv štampača („tcp://adresa:port”), pa se broj šeme baze ne menja.
- Pilot: nova provera L19 (docs/PILOT.md).

## v0.40.0 — Broj slučaja: jedan broj ili raspon brojeva (2026-11-26)

- **Broj slučaja** se piše kao `nnnnn/yy` (npr. 1234/26) ili, kada isti pacijent šalje više materijala, kao
  raspon `nnnnn-nnnnn/yy` (npr. 110-114/26). Razmaci i vodeće nule su dozvoljeni (`0110 - 0114/2026` postaje
  `110-114/26`). Brojevi su od 1 do 15000, drugi broj raspona mora biti veći od prvog, a raspon ima najviše
  50 brojeva. Neispravan unos se odbija sa jasnom porukom.
- Raspon je **jedan slučaj** čiji je glavni broj prvi; svuda se prikazuje i štampa ceo (110-114/26).
- **Bilo koji broj raspona otvara slučaj**: upisivanjem 110/26, 112/26 ili 114/26 u „Broj slučaja” za novi
  slučaj otvara se 110-114/26. Pretraga levo i Pretraga (administrator) nalaze slučaj po bilo kom broju.
- Preklapanja nisu dozvoljena: raspon koji se delom poklapa sa postojećim slučajem se odbija. Za potpuno isti
  broj ili raspon ostaje dosadašnje pitanje (otvoriti postojeći ili sačuvati kao poseban izveštaj).
- Fotografije makroskopije i skenirani preparati zavedeni pod bilo kojim brojem raspona prikazuju se uz slučaj.
- Ex tempore: ex tempore slučaj je uvek jedan broj; ostatak materijala može biti sledeći broj ili raspon koji
  počinje sledećim brojem (npr. ex tempore 110/26, ostatak 111-114/26).
- Baza: šema 9 (nova tabela brojeva slučajeva). Pri prvom pokretanju se pravi rezervna kopija
  `old_pre-v9_*.db`, a postojeći slučajevi ostaju sa jednim brojem.

## v0.39.2 — Fotografije: svi podfolderi, slučaj po imenu ili folderu (2026-11-26)

- **Svi podfolderi:** folder fotografija se prolazi do kraja, kroz sve podfoldere bilo koje dubine (ranije do 5 nivoa,
  a u folder slučaja se nije ulazilo). Folder koji ne može da se pročita se preskače, ostali idu dalje; prozor
  Fotografije/Sken pokazuje koliko je foldera prođeno. Ponovni prolaz ne čita ponovo foldere koji se nisu menjali.
  Veze (prečice na foldere) se ne prate, da ne nastane petlja. Program i dalje samo čita.
- **Slučaj fotografije** se uzima iz imena slike, a ako ga ime nema, iz najbližeg foldera iznad nje: 1234-26,
  01234_26, O1234 26, C-1234-26 su 1234/26 (brojevi 1 do 15000).
- **Opseg nnnnn-nnnnn/yy** (više materijala istog pacijenta, drugi broj uvek veći): slika se vodi pod svakim brojem
  opsega, od prvog do poslednjeg, i u panelu piše „iz opsega 10926-10928/26”. Ako drugi broj nije veći od prvog ili je
  opseg duži od 50 brojeva, slika se vodi samo pod prvim brojem uz oznaku „nejasan opseg”.
- **Broj bez godine** („10926_1_01.jpg”, folder „10926”): godina je godina kada je slika napravljena (datum snimanja
  iz EXIF-a, inače datum nastanka fajla, inače datum izmene); takve slike u panelu imaju oznaku „godina iz datuma”.
  Broj mora biti 3 do 5 cifara na samom početku imena, pa imena kamere (IMG_1234, DSC01234) nisu slučajevi; folder
  nazvan po godini (2026) nije slučaj. Ime sa godinom uvek ima prednost, zatim folder sa godinom, pa tek broj bez godine.

## v0.39.1 — Razmaci u broju slučaja na nalepnici preparata (2026-11-26)

- **Razmaci više nisu bitni:** „10926 /26”, „10926/ 26”, „10926   /   26” i „10 926 / 26” čitaju se kao 10926/26, u
  oba programa za čitanje i u njihovom poređenju. Kada je razmak velik, RapidOCR je broj i godinu nalazio kao dva
  posebna dela, a „/” nije ni video: delovi u istom redu se sada spajaju, a red koji je samo broj, razmak i dve cifre
  („10926   26”) čita se kao broj slučaja. Cifre iz različitih redova se nikad ne spajaju.
- **EXT ispred broja:** „EXT 10926/26”, „EXT10926 / 26”, „0EXT 10926/26” vode se pod slučajem 10926/26; EXT nije deo
  broja, ali ostaje oznaka ex tempore na preparatu (EXTn sa brojem kalupa iz donjeg reda, ili samo EXT).
- **Već indeksirani preparati** se pri pokretanju ponovo procenjuju iz sačuvanih čitanja: pogrešno vođeni (npr. 926/26
  umesto 10926/26) i oni u Nerazvrstanim zbog razmaka dobijaju pravi slučaj; ručno dodeljeni se ne diraju. Nalepnice
  koje je stara verzija sačuvala u dva reda čitaju se ponovo dugmetom „Pročitaj ponovo sve nalepnice…” (Fotografije/Sken, administrator).

## v0.39.0 — Ex tempore slučaj: samo Makroskopski opis i EX TEMPORE NALAZ (2026-11-26)

- Kada je uključeno **Ex tempore** (broj nnnn/yy, ex tempore preparat), ekran slučaja prikazuje samo
  **Makroskopski opis** (sa diktiranjem, kao i do sada) i novo polje **EX TEMPORE NALAZ** u koje se upisuje
  rezultat ex tempore analize. Izbor protokola, prikaz, „Prikaz u izveštaju”, predlozi i traka „Dodatna obrada
  materijala” se za taj slučaj ne prikazuju. Čuvanje, finalizacija (potpis), štampa i dodaci ostaju.
- Polje EX TEMPORE NALAZ postoji samo na ex tempore slučajevima.
- Izveštaj ex tempore slučaja: zaglavlje (broj slučaja, ID pacijenta, patolog), Makroskopski opis, EX TEMPORE
  NALAZ, potpis. Finalizacija sa praznim nalazom pita, podrazumevano „Ne”. JSON izvoz nosi nalaz („ex_tempore”).
- Drugi broj para (nnnn+1/yy, ostatak materijala) je običan slučaj, bez promene.
- Isključivanjem Ex tempore vraća se ceo obrazac; upisan nalaz se čuva u podacima slučaja i vraća se ako se
  Ex tempore ponovo uključi.
- Nalaz se čuva uz odgovore slučaja (kao rezultati laboratorije iz v0.38), pa se broj šeme baze ne menja.
  Ex tempore slučajevi sačuvani pre v0.39 otvaraju se u novom prikazu dok nisu potpisani.

## v0.38.3 — Paketni test diktiranja: osnovni Whisper prema modelima za srpski (2026-11-26)

- **Paketni test** (Podešavanja → Poređenje modela za diktiranje → „Paketni test iz foldera…”, ili
  `Test diktiranja (paketno).bat`): folder sa `Description1.txt…` i `Audio1…` (wav, mp3, m4a, ogg, flac), po jedan
  podfolder za svakog čitača (`Reader1`, `Reader2`…). Svaki štiklirani model, jedan po jedan, prepiše sve snimke;
  rezultat je Excel u tom folderu (sažetak po modelu, po čitaču, po opisu, svaki prepis, kritične greške, težine).
  Gotovi prepisi se čuvaju u `prepisi.jsonl`, pa se prekinut test nastavlja gde je stao. Uputstvo i uputstvo za
  snimanje: `docs/TEST_DIKTIRANJA.md`.
- **Nove ocene:** greške po slovu (CER) i ponderisane greške po vrsti reči: brojevi, mere, kasete, negacije i
  strana/položaj ×5, stručne reči ×3, ostale ×1, male reči (i, u, na…) ×0,5. Kritične greške (pogrešan broj,
  izgubljena negacija, pogrešna strana) se broje i navode posebno. „A jedan” i „A1” su ista kaseta; ijekavski
  oblici se računaju kao greška.
- **Novi modeli za poređenje:** whisper-large-v3-sr-cmb (najnoviji srpski) i whisper-large-v3-turbo-hr
  (hrvatski turbo) pretvaraju se pri preuzimanju (potrebni su `transformers` i `torch`); osnovni
  whisper-large-v3-turbo se sada poredi kao drugi osnovni model.
## v0.38.2 — Dvostruko čitanje nalepnica preparata (2026-11-26)

- **Svaku nalepnicu čitaju dva programa:** noviji RapidOCR (3.10, modeli PP-OCRv6) nalazi redove i čita ih, a
  Tesseract 5 (model tessdata_best) još jednom čita iste redove, red po red, samo ciframa i „/” za broj slučaja,
  odnosno slovima i ciframa za kalup. Oba rade na računaru, bez interneta, i oba su u prenosivoj verziji
  (folder `tesseract`, sa licencom).
- **Broj slučaja se prihvata samo kad se oba čitanja slažu.** Kad se razlikuju, ili jedno ne pročita ispravan
  broj, preparat ide u **Nerazvrstane**, gde se vide oba čitanja (A: RapidOCR, B: Tesseract). Preparat koji je
  jedan od njih pročitao kao otvoreni slučaj pojavljuje se u panelu sa „?”.
- **Kalup:** kad se broj slučaja slaže a kalup ne, preparat ostaje na slučaju, ali je kalup označen sa „?”
  („Kalup 2 ili Kalup 3?”), a u opisu se vide oba čitanja. Desni klik → „Kalup je: …” potvrđuje pravi.
- Ako Tesseract nedostaje ili ne može da se pokrene, program radi kao do sada, samo sa RapidOCR-om, i to piše u
  Provera i dijagnostika i u prozoru Fotografije/Sken.
- „Pročitaj ponovo sve nalepnice…” (Fotografije/Sken → Sken) sme samo administrator; ručno dodeljeni preparati
  ostaju. Čitanje i dalje ide samo pri indeksiranju, u pozadini.

## v0.38.1 — Broj slučaja na nalepnici bez nula ispred (2026-11-26)

- **Nalepnice preparata:** broj slučaja je uvek broj od 1 do 15000 – nule ili slova O ispred se odbacuju
  (`00123/26`, `O0123/26` → `123/26`), a slovo O u broju se čita kao nula (`1O818/26` → `10818/26`). Broj
  van tog opsega je greška čitanja (preparat ide u Nerazvrstane). Ex tempore se čuva i prikazuje bez nula ili
  slova O ispred (`0EXT1`, `00EXT1`, `OEXT1` → `EXT1`). Već indeksirani preparati se ispravljaju sami pri
  pokretanju; ručne dodele ostaju kakve jesu.
- **Štampane nalepnice** (kasetice i pločice) ex tempore kalup pišu isto tako, kao `EXT1` (ne više `0EXT1`), i
  u tekstu i u DataMatrix kodu, pa se odštampano i indeksirano slažu. Čitač i dalje prihvata i stari oblik.

## v0.38.0 — Laboratorija: zalihe reagenasa, slanje u spoljne laboratorije i rezultati imunohistohemije u nalazu (2026-11-26)

- **Rezultati imunohistohemije u nalazu.** Kada Imunolab završi karticu („Završeno i predato”), njena antitela
  sama postaju redovi tabele „Imunohistohemija” otvorenog slučaja: kalup, antitelo i klon kojim je urađeno. Redovi
  se odmah vide u pregledu izveštaja, a čuvaju se sa slučajem pri sledećem čuvanju. Dugme „Imunohistohemija u
  nalazu…” u traci „Dodatna obrada materijala” otvara tabelu: rezultat se bira (pozitivno, negativno, fokalno
  pozitivno, nije interpretabilno), a u polje „Procenat / intenzitet” upisuje se kratko, do 80 znakova, npr. „40%,
  umeren”. „Dodaj red” dodaje antitelo sa spiska Imunolaba (klon se upiše sam) ili upisano rukom; „Ukloni” uklanja
  red, i uklonjeni red se više ne vraća.
- **Tabela u izveštaju** stoji posle odeljaka protokola, a pre odeljka „Rezultati spoljnih laboratorija”, rezimea
  i potpisa: naslov IMUNOHISTOHEMIJA, red sa nazivima kolona i po jedan red za svako antitelo, npr.
  „A3  CD3  LN10  pozitivno, 40%”. Red bez rezultata štampa se sa praznim rezultatom.
- **Finalizacija** pita kada neki red nema rezultat: „Imunohistohemija: 2 reda nemaju upisan rezultat (CD3,
  CD20). Finalizovati ipak?”; podrazumevani odgovor je „Ne”.
- **Potpisan izveštaj se ne menja sam.** Imunohistohemija završena posle potpisa nudi se istim dugmetom: tabela se
  otvori sa tim antitelima, a „Potpiši kao dodatak…” otvara dodatak sa tabelom kao tekstom. Posle „Izmeni
  izveštaj” tabela se opet menja, a ono što je već prijavljeno u dodatku ne uzima se drugi put. Lekar na
  specijalizaciji upisuje rezultate u nacrt; dodatak potpisuje patolog.
- **Izvoz u JSON** ima polje `immunohistochemistry` (kalup, antitelo, klon, rezultat, procenat / intenzitet), a
  dodatak sa tabelom čuva i njene redove.
- **Slanje u spoljne laboratorije.** U meniju lekara su nove analize „Imunolab · Spoljna laboratorija” i
  „Histolab · Spoljna laboratorija”: uz kalup se označava šta se šalje (kalup(i), pločice ili oboje), upisuje
  tražena analiza (npr. EGFR, KRAS, HER2 FISH, konsultacija) i, ako je poznato, odredište. Oba polja nude spisak
  laboratorije, a može da se upiše i nešto drugo. Lekar na specijalizaciji i ovo predlaže patologu.
- **Tabla laboratorije:** kartica slanja u „Naručene” ima dugme „Poslato…” (datum i odredište), pa prelazi u „U
  radu” kao „poslato, čeka se rezultat”; „Rezultat stigao…” upisuje datum i tekst rezultata (do 1000 znakova) i
  karticu stavlja među završene. „Ispravi rezultat…” ispravlja pogrešno upisan rezultat ili datum, a kartica i
  traka kod lekara pokazuju ko je i kada ispravio. „Spoljne laboratorije…” na traci alata table vodi spiskove
  odredišta i traženih analiza svake laboratorije.
- **Kod lekara:** rezultat mogu da upišu i patolog slučaja i administrator, iz reda narudžbenice u traci. „U
  nalaz…” stavlja rezultat u odeljak „Rezultati spoljnih laboratorija” nacrta (patolog tekst vidi i menja pre
  čuvanja), a kod potpisanog izveštaja otvara dodatak. Kada je rezultat ispravljen, a u nalazu je ostao raniji
  tekst, red narudžbenice to kaže („u nalazu je raniji tekst”); „U nalaz…” tada u nacrtu zamenjuje raniji tekst
  ispravljenim, a kod potpisanog izveštaja dodatak počinje rečima „Ispravka rezultata spoljne laboratorije:”.
  Nijedan nalaz se ne menja sam.
- **Evidencija laboratorije (Excel)** ima kolone Odredište, Šalje se, Tražena analiza, Poslato, Rezultat stigao i
  Rezultat.

- **Zalihe reagenasa (Imunolab).** Uz svako antitelo sa spiska mogu da se upišu klon, proizvođač, lot u upotrebi i
  rok trajanja: na tabli „Antitela…”, pa „Podaci i lot…” ili dvoklik na red. Sve je neobavezno. Jedno antitelo ima
  jedan lot: kada stigne novi, upisuje se preko starog, a program pre zamene pita. Stari lot ostaje u dnevniku
  laboratorije i na narudžbenicama koje su njime završene.
- **Tri stanja antitela:** „Dostupno”, „Pri kraju” i „Nije trenutno dostupno”. Antitelo koje je pri kraju lekar
  može da naruči i uz naziv vidi „(pri kraju)”; nedostupno je sivo, „CD30 (nije dostupno)”, i ne može da se
  izabere.
- **Rok trajanja.** Antitelo kome je rok istekao računa se kao nedostupno dok se ne upiše novi lot: kod lekara je
  sivo, „CD30 (istekao rok)”, a narudžbenicu ili predlog sa njim program ne prima. Poslednjeg dana roka antitelo
  još može da se naruči. Antitelo bez upisanog roka ne ističe.
- **Upozorenja.** U prozoru „Antitela…” istekli rok i rok koji ističe u narednih 30 dana su obeleženi, a „Samo
  upozorenja” ostavlja antitela na koja treba obratiti pažnju (istekao rok, rok ističe u narednih 30 dana, pri
  kraju, nije trenutno dostupno). Na tabli Imunolaba iznad kolona tada stoji red, npr. „Reagensi: 1 istekao, 3
  ističu u narednih 30 dana – prikaži”, koji otvara taj spisak. Antitelo sa isteklim rokom koje laboratorija
  prebaci na „Nije trenutno dostupno” u tom redu se više ne broji.
- **Uvoz iz fajla čita i podatke o reagensu.** Kolone za klon, proizvođača, lot i rok trajanja prepoznaju se po
  naslovima ili se biraju ručno. Antitelo koje je već na spisku dobija podatke iz fajla („menja podatke”), a u
  pregledu uz novi podatak piše šta se zamenjuje, npr. „0012 (bilo: A1)”. Prazna polja u fajlu ništa ne menjaju.
  Datum može da bude 31.03.2027., 03/2027 (poslednji dan meseca) ili Excelov datum. Ako se antitelo u fajlu
  ponavlja sa različitim podacima, uzima se prvi red i to piše u pregledu.
- **Klon i lot ostaju uz završenu narudžbenicu.** Kada se kartica imunohistohemije završi, uz svako njeno antitelo
  pamte se klon i lot kakvi su tada bili. Excel izvoz evidencije laboratorije dobija list „Antitela”: jedan red za
  svako antitelo narudžbenice, sa klonom i lotom kojim je urađeno.
- **Baza:** šema 8: nove kolone uz antitela i uz narudžbenice (slanje, rezultat i njegova ispravka) i nova
  tabela `lab_sendout_lists` (odredišta i tražene analize). Tabela imunohistohemije i odeljak spoljnih laboratorija
  čuvaju se uz odgovore slučaja i ostaju i kada se slučaju promeni protokol. Pre nadogradnje program sam pravi
  kopiju `sinoptik_pre-v8_<datum>.db`.

## v0.37.0 — Nalepnice za kasetice i pločice (2026-11-26)

- **Novo dugme „Nalepnice”.** Prozor za otvoreni slučaj: kasetice (kalupi `1-5, 8, EXT1`) ili pločice (kalup,
  bojenje ili antitelo, broj pločica, napomena), sa pregledom svih nalepnica pre štampe.
- **Raspored kao na postojećim nalepnicama:** broj slučaja gore, kalup ispod (`000001`, ex tempore `0EXT1`), tako
  da skener preparata i dalje sam prepoznaje pločice. Uz tekst je DataMatrix kod sa istim brojevima, za čitače
  koji tek stižu. Podaci o pacijentu se ne štampaju.
- **Štampa bez poznatog štampača:** običan Windows štampač, PDF za probu, ZPL (Zebra i slični, preko Windows
  štampača ili mreže) i datoteka za program štampača kasetica. Podešavanje je posebno za kasetice i pločice i
  pamti se na računaru.
- Prozor može da otvori i drugi deo programa (npr. laboratorija kad sprema kasetice ili seče dodatne pločice).

## v0.36.0 — Netumorski nalazi i šifriranje (2026-11-26)

- Nova grupa protokola **Netumorski nalazi** sa 9 šablona za svakodnevni materijal: biopsija želuca (Sidnejski
  sistem, H. pylori, OLGA/OLGIM), biopsija debelog creva (nazubljene lezije i adenomi kao prekancerozne lezije,
  kolitisi, mikroskopski kolitis), holecistektomija, apendektomija, biopsija grlića materice / LEEP (LAST, p16),
  kiretaža endometrijuma, koža, biopsija prostate bez karcinoma i limfni čvor bez maligniteta. Svaki šablon ima
  klinički podatke, makroskopski opis (kao i ostali protokoli), dijagnozu sa izborima i komentar.
- **Automatske šifre:** na kraju šablona je odeljak „Šifre (MKB-10 / SNOMED CT)”. Šifre se predlažu same iz
  izabranih dijagnoza, redom kako su u formi, a patolog ih potvrđuje ili menja kao i ostale izračunate vrednosti.
  Pravila menjaju šifru prema drugim odgovorima: hronični holecistitis K81.1 postaje K80.1 kad ima kamenaca, polip
  u rektumu K62.1, adenom D12.0–D12.8 i nevus D22.3–D22.7 prema lokalizaciji.
- **SNOMED CT:** samo identifikatori iz međunarodnog izdanja (proverava se i kontrolna cifra). Za punu upotrebu
  SNOMED CT u zemlji koja nije članica SNOMED International potrebna je licenca; polje se može isključiti iz
  izveštaja kao i svaka druga stavka.
- Tumorski protokoli i dalje imaju ICD-O-3 / MKB-10 kao do sada. Baza se ne menja.

## v0.35.0 — Ex tempore analiza: dva broja za isti materijal (2026-11-26)

- **Ex tempore** je novo polje pored broja slučaja. Kada je uključeno, taj broj (nnnn/yy) je ex tempore
  (frozen section) preparat, a ostatak materijala se redovno histološki obrađuje pod sledećim brojem
  (nnnn+1/yy). Sledeći broj se računa sam i piše se kao uneti broj (0812/26 → 0813/26).
- Dugme **„Redovna obrada: nnnn+1/yy →”** otvara slučaj ostatka materijala, a ako još nije unet, započinje ga
  sa istim ID-om pacijenta i istim patologom. U slučaju nnnn+1/yy dugme **„Ex tempore: nnnn/yy →”** vraća na
  ex tempore broj.
- Izveštaji navode drugi broj: u ex tempore nalazu „Ex tempore analiza (frozen section). Ostatak materijala se
  redovno histološki obrađuje pod brojem nnnn+1/yy.”, a u redovnom „Deo materijala je upućen na ex tempore
  analizu pod brojem nnnn/yy.”
- Broj koji je već redovni deo drugog ex tempore ne može da bude ex tempore (program upozori i ne čuva).
- Kad je potpisan izveštaj bilo kog od dva broja, veza ostaje: polje Ex tempore se više ne isključuje, jer
  potpisani tekst navodi drugi broj. Pre potpisa veza može da se ukloni.
- Preparati sa oznakom 0EXTn ostaju pod ex tempore brojem i panel „Preparati” ih nalazi kao i do sada.
- Veza se čuva u istoj bazi, u novoj tabeli; broj šeme baze se ne menja.

## v0.34.0 — Laboratorija: narudžbenice za dodatnu obradu materijala (2026-11-26)

- **Drugo radno okruženje: Laboratorija.** Lekar iz prozora sa nalazima naručuje dodatnu obradu materijala od
  Imunolaba ili Histolaba, tehničar narudžbenice vodi na tabli svoje laboratorije, a lekar u svakom trenutku vidi
  dokle se stiglo i kada se očekuje završetak. Opis rada je u README-u („Laboratorija”).
- **Četvrti nivo naloga: Laboratorijski tehničar.** Nalog se vezuje za laboratoriju (Imunolab, Histolab ili obe;
  Podešavanja → Korisnici). Tehničar posle prijave dobija tablu laboratorije umesto prozora sa nalazima i nalaze
  ne vidi. Administrator istu tablu otvara iz menija „Laboratorija”.
- **Koja laboratorija šta radi.** Imunolab: Imunohistohemija, Kalup(i) na uvid, Prekalupljivanje. Histolab:
  Kalup(i) na uvid, Prekalupljivanje, Dodatno sečenje – nastaviti niz, Dodatno sečenje – n nivoa (dubine na po
  50 µm), Doneti rezervu nnnn/yy na uvid, Doneti rezervu nnnn/yy i spremiti kasetice. Svaka analiza pripada jednoj
  laboratoriji, pa su „Kalup(i) na uvid” i „Prekalupljivanje” u meniju lekara po dve stavke (jedna za Imunolab,
  jedna za Histolab), a karticu vidi samo laboratorija kojoj je narudžbenica upućena.
- **Tabla laboratorije – tri kolone.** *Naručene*: žute kartice sa imenom patologa na vrhu, PH brojem, organom,
  kalupom, ID-jem pacijenta, analizom (antitela su numerisana) i vremenom naručivanja. *U radu*: kartica postaje
  bela i dobija ime tehničara koji ju je preuzeo, vreme preuzimanja i predviđeni završetak – za imunohistohemiju
  tura i datum, za ostalo „danas” ili „sutra” i vreme. *Završeni preanalitički procesi*: zelena kartica sa imenom
  tehničara koji je završio i vremenom predaje patologu. Dugmad: „Preuzmi”, „Predviđeno vreme…”, „Završeno i
  predato”; pod „Još” su „Vrati u naručene” i „Nije moguće…” (uz razlog, koji patolog vidi).
- Tabla se osvežava sama na 20 sekundi. Završene kartice su za današnji dan; raniji dan se bira datumom, a kartice
  jednog slučaja ili pacijenta nalaze se po PH broju ili ID-ju pacijenta bez obzira na dan. Posle 15 minuta bez
  aktivnosti tabla se zaključava, ali ostaje vidljiva i dalje se osvežava; dugmad rade posle prijave, pa sledeći
  tehničar radi pod svojim imenom.
- **„Dodatna obrada materijala” kod lekara.** Traka odmah ispod trake alata, iznad obrasca: meni svih analiza sa
  imenom laboratorije, uz analizu kalup, broj nivoa ili broj slučaja čija se rezerva traži. Za imunohistohemiju
  meniji numerisani 1, 2, 3… („+” dodaje sledeći, do 100 antitela u jednoj narudžbenici); kucanjem se spisak
  sužava, a antitelo koje nije trenutno dostupno je sivo i ne može da se naruči. Desno su narudžbenice otvorenog
  slučaja sa stanjem i predviđenim vremenom. Novi slučaj se sam sačuva pre slanja prve narudžbenice.
- **Slanje: elektronski ili i na papiru.** Pri slanju program pita da li narudžbenica ide samo elektronski ili se
  i štampa na mrežnom štampaču laboratorije kojoj je upućena. Štampače podešava administrator (Podešavanja →
  Štampači laboratorija: naziv za sve računare i, po potrebi, drugi naziv samo za jedan računar). Ako štampa ne
  uspe, narudžbenica je ipak kod laboratorije, a program kaže da nedostaje samo papir.
- **Lekar na specijalizaciji predlaže, patolog potvrđuje.** Predlog laboratorija ne vidi dok ga patolog slučaja
  ne potvrdi („Potvrdi i pošalji”); patolog može i da ga izmeni ili odbije, a lekar koji ga je napravio da ga
  izmeni ili povuče. Dugme „Laboratorija” na traci alata pokazuje koliko predloga čeka patologa, npr.
  „Laboratorija (2)”, i otvara pregled svih njegovih narudžbenica (administrator vidi sve).
- **Analize i antitela vodi laboratorija.** Sa table: „Analize…” (nova analiza za svoju laboratoriju, uklanjanje
  iz ponude i vraćanje) i, za Imunolab, „Antitela…” – novo antitelo, „Nije trenutno dostupno” kada se potroše
  reagensi i „Dostupno” kada stignu. Spisak antitela se unosi ručno (jedno po jedno ili nalepljen spisak) ili se
  **uvozi iz tekstualnog fajla ili iz Excela** (.txt, .csv, .xlsx); pre dodavanja program prikazuje šta je našao u
  fajlu i šta će sa svakim nazivom biti. Broj antitela nije ograničen.
- **Evidencija laboratorije** (administrator; „Laboratorija” → „Evidencija laboratorije (Excel)…”): jedan red po
  narudžbenici za izabrani period – ID pacijenta, PH broj, patolog, organ, kalup, po jedna kolona za svaku analizu,
  podaci sa kartice (ko je i kada naručio, preuzeo i završio, predviđeno vreme, stanje) i na kraju po jedna kolona
  za svako antitelo. Izvoz u Excel.
- **Dva računara, ista narudžbenica.** Karticu preuzima samo jedan tehničar; drugi dobija poruku ko ju je uzeo.
  Radnja sa kartice koja je u međuvremenu promenjena na drugom računaru se ne izvršava, nego program pokaže novo
  stanje. Patolog potvrđuje predlog onakav kakav vidi: ako je u međuvremenu izmenjen, program ga prvo pokaže
  ponovo. Narudžbenica se otkazuje samo dok je laboratorija nije preuzela.
- Kada se u slučaju ispravi PH broj, ID pacijenta ili organ, ispravka prelazi i na njegove narudžbenice. Brisanje
  slučaja otkazuje narudžbenice koje laboratorija još nije preuzela; kartice u radu i završene ostaju.
- **Baza: šema 7.** Evidencija laboratorije je u istoj šifrovanoj datoteci kao nalazi, u posebnim tabelama
  (`lab_*`), i ulazi u iste rezervne kopije. **Sve računare ažurirati zajedno:** starija verzija ne otvara bazu
  koju je nadogradila nova. Program pre nadogradnje sam pravi kopiju baze (`sinoptik_pre-v7_<datum>.db`).
- Prenosiva verzija: provera paketa sada proverava i štampu (narudžbenica u PDF).

## v0.33.0 — Nivoi naloga: svako vidi svoje slučajeve (2026-11-25)

- **Tri nivoa naloga:** Administrator (sve), Patolog i Lekar na specijalizaciji (raniji „Specijalizant”).
  Nivo „Samo čitanje” je ukinut; nalog koji ga još ima može da se prijavi, ali ne vidi slučajeve dok mu
  administrator ne dodeli drugi nivo. Tabela prava je u README-u („Korisnici i rezervne kopije”).
- **Svako vidi samo svoje slučajeve.** Patolog i lekar na specijalizaciji u listi levo i pri otvaranju vide
  samo slučajeve koje su uneli, pripremili ili potpisali, ili koji su im dodeljeni. Administrator vidi sve.
- **Raniji nalazi istog pacijenta.** U kartici „Pacijent” patolog i lekar na specijalizaciji, uz svoje
  slučajeve, vide i potpisane nalaze kolega za istog pacijenta (isti ID pacijenta). Takav nalaz nosi ime
  patologa koji ga je potpisao i oznaku „samo čitanje”: tekst se čita ispod liste, a slučaj se ne otvara i ne
  menja. Nacrti kolega se ne vide.
- **Polje „Patolog” je lista patologa** (ranije ime prijavljenog korisnika). Novi slučaj patologa je odmah
  njegov. Lekar na specijalizaciji bira patologa koji će potpisati, pa ga i taj patolog vidi u svojoj listi; dok
  patolog nije izabran, slučaj vide samo on i administrator, a program na to podseti pri čuvanju. Ko potpiše
  izveštaj postaje patolog slučaja. Patolog može slučaj da preda kolegi; ako ga posle toga više ne bi video,
  program prvo pita.
- **Potpisan izveštaj – rok od 3 dana.** „Izmeni izveštaj” patolog koristi samo za izveštaj koji je sam
  potpisao, najkasnije 3 dana (72 sata) posle potpisa; traka iznad obrasca pokazuje do kada. Posle toga izmenu
  otvara administrator (uz razlog), a patolog je unosi i ponovo potpisuje. „Dodatak” nema rok.
- **Izvoz** (JSON, HL7, registar za rak za otvoreni slučaj): administrator i patolog; lekar na specijalizaciji
  nema dugme „Izvoz”. **Registar za rak – period** (slučajevi svih patologa): samo administrator.
- **Brisanje slučaja:** administrator; patolog samo slučaj koji nikad nije potpisan (ni dok je potpisan izveštaj
  otvoren za izmenu); lekar na specijalizaciji ne briše.
- **Podešavanja** (folder CAP protokola, rezervne kopije, folderi fotografija i preparata, program za preparate,
  provera i dijagnostika, poređenje modela za diktiranje, korisnici, baza): samo administrator. Ostali ne vide
  dugme „Podešavanja” ni dugmad za promenu foldera u panelima Fotografije i Preparati. Verzija programa se zato
  sada vidi i u meniju korisnika (gore desno).
- Kada broj slučaja već postoji kod drugog korisnika, program kaže kod koga (ne i šta je u slučaju) i upućuje
  da se slučaj dodeli u polju „Patolog”.
- **Baza: šema 6** (kolona `cases.assigned_to` i indeksi po korisniku). Pri nadogradnji se postojeći slučajevi
  dodeljuju onome ko ih je potpisao, a nepotpisani patologu koji ih je uneo. Nacrte lekara na specijalizaciji
  koji nemaju patologa vidi administrator i dodeljuje ih u polju „Patolog”. **Sve računare ažurirati zajedno:**
  starija verzija ne otvara bazu koju je nadogradila nova. Program pre nadogradnje sam pravi kopiju baze.
  Kada se vrati rezervna kopija napravljena starijom verzijom, baza se sada nadograđuje odmah (ranije tek pri
  sledećem pokretanju programa).
- Ograničenja po nivoima sprovodi program; od pristupa samoj datoteci baze i dalje štite prava na folderu i
  šifrovanje.

## v0.32.0 — Uža pretraga i bez ličnih podataka (2026-11-25)

- **Pretraga liste slučajeva** (levo, iznad liste) traži samo po **broju patohistološkog protokola**
  (`1234/26` ili `1234-26`), **hospitalnom ID-u pacijenta** ili **organu** (`dojka`, `želudac`, bez obzira na
  dijakritike). Tekst izveštaja se odatle više ne pretražuje.
- **Pretraga** (velika pretraga po varijablama, tekstu izveštaja i izvoz u Excel/CSV) vidljiva je i dostupna
  samo **administratoru**; ostali korisnici ne vide dugme, a ni prečica Ctrl+F ne radi.
- **Lični podaci:** Sinoptik i dalje ne čuva ime i prezime pacijenta (kolona je uklonjena još u v0.10) ni broj
  istorije bolesti / hospitalizacije. Polje „ID pacijenta” sada jasno traži samo hospitalni ID (uklonjen je
  natpis „Broj istorije”). Ostaju broj PH protokola i hospitalni ID. Baza se ne menja (šema 5).
- **Obdukcija – odrasli:** iz „Provereni jedinstveni identifikatori pacijenta” uklonjeni su „Ime i prezime
  pacijenta” i „Broj medicinske dokumentacije (broj istorije bolesti)”; dodat je „Hospitalni ID pacijenta”. Ranije
  sačuvani nacrti se otvaraju normalno, uklonjeni izbori se samo više ne štampaju; potpisani izveštaji ostaju kakvi su.

## v0.31.0 — Skenirani preparati (2026-11-24)

- **Panel Preparati** (desna trećina prozora, donja polovina; gore ostaju Izveštaj, Nedostaje, Pacijent, ICCR):
  skenirani preparati (skener Pannoramic 250, 3DHISTECH, DICOM ili .mrxs) za otvoreni slučaj, poređani po kalupu. Sličica
  je uspravna: gore nalepnica (uvek okrenuta da se čita), ispod obrađen sken tkiva. Preparati se traže u svim
  podfolderima izabranog foldera, bez obzira na njihova imena. Dvoklik otvara preparat u 3DHISTECH
  SlideViewer-u (pronalazi se sam u Program Files\3DHISTECH ili se bira: Podešavanja → Program za preparate).
- **Veza preparat → slučaj:** skener ne upisuje broj slučaja (folder `slide-2026-11-04T07-06-34-R1-S1`, bez
  bar-koda), pa Sinoptik u pozadini čita odštampani broj sa nalepnice (`10741/26`, kalup `000001`) pomoću OCR-a
  na samom računaru (RapidOCR, bez interneta) i pamti ga u zajedničkoj bazi (tabela `slide_index`, bez promene
  šeme – starije verzije je ignorišu). Svaka nalepnica se čita jednom za sve računare; novi preparati na 2 min.
  Čita se samo nalepnica (~400 KB), nikad sam preparat. Nalepnica .mrxs preparata izlazi iz skenera okrenuta
  naglavačke – Sinoptik to prepoznaje po redosledu redova i okreće sličicu. Donji red se čuva kao tekst
  (u panelu `000001` → „Kalup 1”, ex tempore `0EXT1` → „EXT1”).
- **Pregled preparata** (razmak ili desni klik na preparat, i u panelu i u nerazvrstanim): prva kartica
  „Sken” je obrađen (spojen) sken preparata na malom uvećanju (oko 12 µm/piksel), a ne sirova foto kamere; zatim celo staklo,
  nalepnica i tkivo sa uvećanjem (točkić miša, prevlačenje, dvoklik = ceo prikaz, „Okreni 180°”) i podaci
  skenera – vreme skeniranja, skener i program, objektiv, rezolucija, skenirana površina, trajanje, veličina.
  Čitaju se samo te male slike i Slidedat.ini (format po OpenSlide opisu MIRAX formata), bez SlideViewer-a.
- **Nerazvrstani preparati:** nalepnice koje OCR ne pročita (rukom pisane, bez `/`) – izbor više uzastopnih
  preparata i dodela broja slučaja i prvog kalupa odjednom (1, 2, 3 …). Ručna dodela uvek ima prednost; desni klik na
  preparat u panelu → „Dodeli drugom slučaju…”.
- **Izbor foldera** kao kod fotografija: za sve računare (administrator) ili samo za ovaj računar. Sinoptik
  ništa ne menja u folderu skenera; sličice nalepnica se čuvaju samo lokalno.
- Novi paketi: `pydicom`, `rapidocr_onnxruntime` (sa zavisnostima opencv-python, shapely, pyclipper).
- Uputstvo za IT i administratora: `docs/PILOT.md`, tačka 6c.

- **Fotografije sa makroskopije** se sada traže po imenima foldera, podfoldera i samih slika: svaki folder čije
  ime je neki oblik broja slučaja (`1234-26`, `01234-26`, `1234_26`, `C-1234-26`, `1234-2026`, `1234-26 dojka` …),
  bilo gde ispod foldera fotografija, i svaka slika čije ime počinje brojem slučaja (npr. u folderu po danu).
  Sve se prikazuje zajedno uz slučaj. Pretražuju se 4 nivoa podfoldera; folder sa opsegom fotografija
  jednog slučaja (`1234-0001-26`) pripada slučaju 1234/26, pa njegove slike ne moraju imati broj u imenu. Spisak foldera se pravi u pozadini, samo iz imena,
  i osvežava na 10 min.
- **Fotografije/Sken** (novo dugme u gornjoj traci, podopcije Fotografije i Sken): koliko je fotografija i
  preparata indeksirano (broj i %), kada je poslednji put pređen ceo folder, folderi sa slikama koje ne pripadaju
  nijednom slučaju, i dugmad za ponovno indeksiranje odmah („Pročitaj ponovo sve nalepnice” zadržava ručne dodele).
- **Preparati „možda” ovog slučaja:** u panelu se, sa „?” i sivo, prikazuju i preparati čiji je broj pročitan sa
  jednom cifrom pogrešno (10816/26 za 10818/26) ili nije pročitan a skenirani su u roku od 30 min od preparata
  slučaja. Desni klik → „Dodeli slučaju …” ih dodeljuje jednim klikom.
- Broj slučaja `nnnn/yy` i `nnnn-yy` je isto i za fotografije i za preparate (i na odštampanoj nalepnici).

## v0.30.0 — Makroskopske fotografije (2026-11-23)

- **Panel Fotografije** (leva trećina prozora: gore lista slučajeva i pretraga, dole dve trećine fotografije): fotografije sa makroskopske stanice (Hiplaas DFB800) za broj
  slučaja koji je unet, kao sličice po delovima uzorka (Deo 1, Deo 2 …) sa rednim brojem, rečju iz imena i
  vremenom snimanja. Dvoklik otvara fotografiju u Windows pregledaču; „Otvori folder” otvara folder slučaja;
  video snimci (mp4, avi …) se prikazuju ikonom. Naslov panela pokazuje broj fotografija.
- **Raspored na deljenom folderu:** `\\SERVER\Makroskopija\2026\1234-26\1234-26_1_01.jpg` – folder po
  slučaju u folderu godine, ime = `<slučaj>_<deo>_<redni broj>[_reč]`, bez slovnog prefiksa (unet `C-1234/26`
  traži folder `1234-26`). Broj se prepoznaje i kad je otkucan drugačije (`01234/26`, `1234/2026`); prihvata se
  i `0123-26` za `123/26`, folder slučaja bez foldera godine i podfolder po delu; datoteke sa drugim imenom se
  prikazuju bez dela. Folder godine se nikad ne lista (~12 000 slučajeva), proveravaju se samo tačne putanje,
  a fotografije se učitavaju u pozadini.
- **Samo čitanje:** Sinoptik ništa ne kopira, ne menja i ne briše na folderu fotografija. U imenima foldera i
  datoteka je samo broj slučaja, bez podataka o pacijentu.
- **Izbor foldera** (Podešavanja → Folder makroskopskih fotografija… ili dugme „Folder fotografija…” u panelu):
  **za sve računare** (zajednička baza, administrator) ili **samo za ovaj računar** (ima prednost, može se
  ukloniti). Upozorenje za mapirano slovo diska i za folder koji trenutno nije dostupan.
- Uputstvo za IT i stanicu: `docs/PILOT.md`, tačka 6b.

## v0.29.0 — Poređenje modela za diktiranje (2026-11-23)

- **Podešavanja → Poređenje modela za diktiranje.** Patolog jednom snimi nekoliko pravih makroskopskih opisa i uz
  svaki upiše tačan tekst (uzorci u folderu `diktiranje_uzorci\` pored programa). Svaki preuzeti model ih prepiše,
  **jedan po jedan** (nikada dva u isto vreme), i tabela pokazuje:
  greške po reči, ponderisane greške (brojevi, mere i stručne reči ×3), pogrešne brojeve/mere i vreme prepisa
  u odnosu na trajanje snimka. Ispod je prepis sa označenim greškama (pogrešno, izostavljeno, višak).
  Izveštaj se čuva kao `rezultati_<datum>.txt` pored uzoraka.
- Pre poređenja se tekst svodi na isti oblik (latinica, mala slova, bez interpunkcije, „centimetara” = cm,
  „tri koma pet” = 3,5, „×”/„puta” = x), pa se ne broji ono što patolog i ne bi ispravljao.
- **„Koristi izabrani model”** upisuje model u `sinoptik.ini` (`[diktiranje] model = …`); važi posle ponovnog
  pokretanja. Ako izabrani model nije u folderu `modeli`, koristi se `whisper-large-v3`.
- **Kandidati** (svi veliki, large-v3, rade u faster-whisper): `whisper-large-v3` (dosadašnji),
  `whisper-large-v3-sr` (Sagicc, doučen na srpskom: Common Voice 13, Fleurs, Južne vesti) i `whisper-large-v3-sr-v2`
  (Sagicc, Common Voice 16, Fleurs, ParlaSpeech-RS). Preuzimanje: **„Preuzmi modele za poredjenje.bat”**
  (`preuzmi_model.py --kandidati`, ~3 GB svaki) ili `--model <naziv>`. Može se porediti i bilo koji drugi
  Whisper model u formatu CTranslate2 stavljen u `modeli\`.
- Tekst uživo i dalje daje `whisper-large-v3-turbo`; bira se samo model za konačni prepis.
- `sinoptik.ini` sa samo odeljkom `[diktiranje]` ne menja podešavanje baze, a čuvanje podešavanja baze više ne
  briše ostale odeljke.

## v0.28.1 — Diktiranje: češći prikaz uživo, slabije grafičke kartice (2026-11-23)

- Tekst uživo se osvežava na **0,5 s** umesto na 1 s (prozor uživo 15 s umesto 25 s). Na sporijem računaru sledeći
  prikaz kreće čim prethodni završi. Konačni tekst i dalje daje `whisper-large-v3`, isto kao do sada.
- **Slabije grafičke kartice:** modeli se na kartici učitavaju kao `int8_float16` (~2,5 GB memorije kartice za oba
  umesto ~4,6 GB). Ako kartica nema dovoljno memorije ili nedostaju CUDA biblioteke (cuBLAS/cuDNN), diktiranje samo
  pređe na procesor, bez greške korisniku.

## v0.28.0 — Diktiranje makroskopskog opisa i CAP objašnjenja za sve protokole (2026-11-23)

### Diktiranje

- **Mikrofon iznad polja „Opis (presek, tumor, okolno tkivo)”** u Makroskopskom opisu (dugme „🎤 Diktiraj”).
  Držite dugme dok govorite i pustite za kraj, ili kliknite jednom za početak i ponovo za kraj.
- **Whisper preko faster-whisper, potpuno lokalno** (ništa se ne šalje van računara). Dok se govori, tekst se
  pojavljuje u polju (sivo, brzi model `whisper-large-v3-turbo`); kada se mikrofon pusti, tačniji
  `whisper-large-v3` prepiše ceo snimak i zameni taj tekst. Patolog zatim ispravlja tekst pre čuvanja.
- Srpski jezik, uvek **latinica** (ćirilica iz Whisper-a se preslovljava); glasovna komanda „novi red”.
- **Početni prompt sa stručnim rečima** (organi, procedure, opis preseka); ustanova može dodati svoje reči u
  `diktiranje_recnik.txt` pored programa (primer: `diktiranje_recnik.txt.primer`).
- Modeli su u folderu `modeli\` pored programa (~4,6 GB). Prenosiva verzija pravljena lokalno
  (`build_portable.bat`) ih preuzima i uključuje; CI artefakt je bez modela (prevelik za skladište artefakata),
  pa se tada jednom pokrene **„Preuzmi model za diktiranje.bat”** ili kopira folder `modeli` sa drugog računara.
  Na grafičkoj kartici (CUDA) radi brže; na procesoru koristi int8.
- Bez modela, paketa ili mikrofona dugme je isključeno i piše zašto.
- Preuzimanje modela i build idu preko proxy-ja iz Windows podešavanja (ili `--proxy http://adresa:port`).
- `PILOT.md`: test 8e (diktiranje) i odeljak o modelima na računarima.
- CI: modeli se keširaju i prenosiva verzija se proverava pravim prepisom sa oba modela.

### CAP objašnjenja za sve protokole

- **Sažeci CAP objašnjenja (Explanatory notes)** za sve protokole, redom kao na stranici CAP Cancer Protocol Templates.
  Čuvaju se u `protocols/napomene/<id protokola>.json` (ponovno pokretanje `tools/capconv/build.py` ih ne briše).
  Sve napomene su stručno pregledane; panel napomena navodi samo izvor (protokol i verziju).
- Prva serija (dojka): DCIS resekcija, DCIS biopsija, filodni tumor, invazivni karcinom – biopsija, biomarkeri.
- Druga serija (CNS, endokrini i NET): CNS, štitasta žlezda, NET apendiksa, nadbubreg, NET kolorektuma,
  NET duodenuma i ampule, NET jejunuma i ileuma, endokrini pankreas, paragangliom/feohromocitom,
  PitNET hipofize, NET želuca, biomarkeri štitaste žlezde.
- Treća serija (gastrointestinalni): želudac, tanko crevo, GIST biopsija, HER2 želuca, perihilarni,
  intrahepatični i distalni žučni putevi, egzokrini pankreas, HCC jetre, GIST biomarkeri, žučna kesa, GIST,
  jednjak, kolorektalni biomarkeri, kolorektalna biopsija, apendiks, anus (resekcija i ekscizija), Vaterova ampula.
- Četvrta serija (genitourinarni): penis, prostata (iglene biopsije ×2, radikalna prostatektomija, TURP), testis i
  retroperitonealna limfadenektomija, pijelon/ureter (biopsija i resekcija), uretra (biopsija i resekcija),
  mokraćna bešika (cistektomija i biopsija/TURBT), bubreg (biopsija i resekcija).
- Peta serija (ginekološki): vagina, vulva, materica (endometrijum), ginekološki biomarkeri, jajnik/jajovod/peritoneum,
  gestacijske trofoblastne neoplazme, grlić materice (biopsija/konizacija i resekcija), sarkom materice.
- Šesta serija (glava i vrat): koža glave i vrata, orofarinks (HPV-povezani i HPV-nezavisni sa hipofarinksom), larinks,
  melanom sluznice, nosna duplja i sinusi, nazofarinks, usna duplja, pljuvačne žlezde (biomarkeri glave i vrata nemaju napomene).
- Sedma serija (hematološki i oko): limfoidne neoplazme, mijeloidne i neoplazme mešovite/nejasne linije,
  neoplazme plazma ćelija i bolesti depozita imunoglobulina, retinoblastom, melanom uvee.
- Osma serija (pedijatrijski): Ewingov sarkom (resekcija i biopsija), ekstragonadni germinativni tumori, hepatoblastom,
  neuroblastom, rabdomiosarkom i Wilmsov tumor (svaki sa biopsijom).
- Deveta serija (koža): invazivni melanom (biopsija i ekscizija), biomarkeri melanoma, karcinom Merkelovih ćelija.
- Deseta serija (grudni koš): pluća, difuzni mezoteliom pleure, tumori timusa (biomarkeri pluća nemaju napomene).
- Jedanaesta serija (kosti i meka tkiva): kost (biopsija i resekcija), sarkomi mekih tkiva (biopsija i resekcija).
- Dvanaesta i trinaesta serija: obdukcija odraslih (opšti protokoli DNA MMR, Tumor, Tumor.Bx, IHC i obdukcija CNS nemaju napomene).

## v0.27.2 — Windows CI, prenosiva verzija i sitne ispravke (2026-11-23)

- **GitHub Actions (Windows, Python 3.14)** posle svakog push-a: instalira pakete sa `sqlcipher3-wheels`, proverava da
  je šifrovanje dostupno, pušta sve testove (nijedan ne sme biti preskočen) i pravi prenosivu verziju kao artefakt
  (umesto PyInstaller `.exe`).
- **Prenosiva verzija** (`tools/portable/build_portable.py`, lokalno `build_portable.bat`): Windows embeddable Python +
  paketi, `Sinoptik.bat`, `Sinoptik (sa konzolom).bat`, `provera_mreze.bat`, `server_task.bat`, `PILOT.md`,
  `REGISTAR.md`, `PROCITAJ.txt`. Qt bez Designer-a, QML/Quick i prevoda (~86 MB umesto ~219 MB). Uključen je i
  `python-docx` (čitanje CAP .docx datoteka). Pre arhiviranja se proverava njenim Python-om (`tools/portable/smoke_test.py`).
- `provera_mreze.bat` radi i sa putanjama sa razmacima (npr. `"\\SERVER\Test Bojan"`), i u prenosivoj verziji i uz
  `Sinoptik.exe`; završna `\` u putanji više ne kvari navodnike.
- Dijagnostika: red „Rezervne kopije” više ne ponavlja naziv („Rezervne kopije: Rezervne kopije: …”).
- **Provera verzije Python-a** (`tools/check_python.py`): build pada odmah ako se koristi Python 3.15+ dok
  `sqlcipher3-wheels` nema gotov paket za tu verziju (problem iz v0.27.1); CI proverava i da je 3.15 zaista odbijen.

## v0.27.1 — Instalacija sa Python 3.15 (2026-11-23)

- `run.bat` i `build_windows.bat` prave `.venv` sa Python-om 3.14 – 3.11 (`tools\pick_python.bat`). Paket za
  šifrovanje baze (`sqlcipher3-wheels`) još nema gotov paket za Python 3.15, pa je instalacija pokušavala da ga
  kompajlira i padala („Instalacija paketa nije uspela”). Ako nijedna od tih verzija nije instalirana, skripta
  je instalira preko Python install manager-a (`py install 3.14`); `.venv` napravljen sa nepodržanim Python-om se
  pravi ponovo.

## v0.27 — Pregledane ICD-O-3 šifre i ispravka protokola za orofarinks (2026-11-22)

- **Šifre za ranije nešifrovane histološke tipove**, pregledane i odobrene od patologa: 121 opcija u 36 protokola
  sada ima predlog morfologije; od ranijih 142 nešifrovane ostaje 18 (3 su bile naslovi grupa, vidi niže). Izvor: ICD-O-3.2 i NAACCR Histology3 v27
  (avgust 2026, dopune do 2027) – npr. RCC sa nedostatkom fumarat-hidrataze, TFE3/TFEB/ALK/ELOC 8311/3,
  CIC-rearanžirani sarkom 9367/3, sarkom sa promenama BCOR 9368/3, okrugloćelijski sarkom sa EWSR1::non-ETS fuzijom
  9366/3, plazmocitoidni urotelni karcinom 8122/3, duktalni adenokarcinom prostate 8500/3.
- **Gastroblastom 8976/3** (šifra koju koriste registri, NAACCR); uz šifru stoji napomena da SZO 5. izdanje navodi
  8976/1.
- **Namerno bez šifre** (patolog upisuje): entiteti bez objavljene šifre – mikrosekretorni adenokarcinom,
  enteroblastni karcinom, adenokarcinom želuca fundusnog tipa, neintestinalni sinonazalni adenokarcinom,
  ALK/BRAF/RAF/RET fuzioni tumori mekih tkiva – i tumori ponašanja /1 (svetloćelijski papilarni tumor bubrega,
  adamantinom sličan osteofibroznoj displaziji).
- **Orofarinks (nezavisan od HPV) i hipofarinks:** izbori „Orofarinks”, „Hipofarinks” i „Neuroendokrino” u
  histološkom tipu su grupe koje otvaraju spisak podtipova; sada glase „Orofarinks – skvamocelularni karcinom i
  podtipovi”, „Hipofarinks – skvamocelularni karcinom i podtipovi” i „Neuroendokrine neoplazme”, a šifre ICD-O
  se predlažu iz podtipova (ranije ovaj protokol nije imao nijedan predlog). Ispravka je upisana i u konvertor
  (`tools/capconv/build.py`), da ostane pri ponovnoj konverziji.

## v0.26 — Priprema pilota (2026-11-22)

- **Provera deljenog foldera** pre pilota, bez diranja baze slučajeva: `provera_mreze.bat [folder]`
  (`Sinoptik.exe --provera`). Proverava putanju (mrežni folder, nije OneDrive/Dropbox), pisanje i brisanje
  datoteka, sat računara prema serveru (zaključavanje slučajeva zavisi od vremena), slobodan prostor, i probnu
  SQLite bazu u folderu sa istim podešavanjima kao prava baza: brzina upisa i čitanja, izgubljeni upisi,
  integritet, zaostala privremena datoteka.
- **Istovremeni rad:** `provera_mreze.bat \\SERVER\Sinoptik /istovremeno` na 2–3 računara u isto vreme (2 min);
  svaki računar javlja koliko je upisa drugih video i da li je neki njegov izgubljen.
- **Podešavanja → Provera i dijagnostika…** (svi korisnici): ista provera za folder podešene baze, plus verzija,
  baza, broj slučajeva, zaključavanja, status kopija i kraj dnevnika. Izveštaj bez podataka o pacijentima –
  kopira se ili čuva i prilaže uz prijavu problema.
- `docs/PILOT.md`: nova tačka 2a (provera foldera i tabela šta znači koja greška), prenos postojeće baze iz
  starije verzije (proveren prenos baze iz v0.15: kopija pre nadogradnje, nalog administratora, premeštanje u
  šifrovani deljeni folder), postupak ažuriranja svih računara, pilot testovi za dodatke, izmene, šifre, ICCR i
  izvoz za registar.

## v0.25 — Izvoz za registar za rak, NAACCR Volume V (2026-11-22)

- **Izvoz ▾ → Registar za rak**: poruka HL7 2.5.1 ORU^R01 prema standardu NAACCR *Standards for Cancer Registries
  Volume V* v5.1 (MSH-21 `VOL_V_51_ORU_R01^NAACCR_CP`, UTF-8). Za jedan slučaj ili za period (paket BHS…BTS).
- Format **CAP Synoptic Segmented** (Vol. V 3.4.2): OBR 60568-3; OBX sa izvorom, nazivom i verzijom CAP šablona
  (60573-3 / 60572-5 / 60574-1); zatim zaglavlja sekcija i po jedan OBX za svako pitanje i odgovor (OBX-4 grupiše
  po sekciji). Pitanja i odgovori na srpskom ili sa originalnim CAP nazivima na engleskom (podešavanje).
- Dodaci: tekstualni kao OBR 35265-8, biomarkerski kao sinoptički OBR 60569-1; slučaj sa dodacima ide kao
  kolekcija 60567-5. Izmenjeni izveštaj se šalje kao ispravka (OBR-25 / OBX-11 = C). Nacrti se nikad ne šalju.
- **Anonimnost:** bez imena pacijenta – PID-3 je matični broj iz bolničkog sistema, PID-5 prazno (tip U); identitet
  povezuje registar. Broj slučaja je OBR-3 (filler order number).
- Dijalog za period: ustanova, šifra ustanove, prijemni registar, režim T/P, jezik; „samo neposlati" bira i
  slučajeve izmenjene ili dopunjene posle poslednjeg slanja. Svako slanje se beleži u istoriji slučaja.
- Opis polja: `docs/REGISTAR.md`.

## v0.24 — ICCR setovi podataka (2026-11-22)

- Nova kartica **ICCR**: odgovarajući ICCR set podataka (najnovije izdanje, veza na iccr-cancer.org) i status svakog
  osnovnog / dodatnog elementa (✓ popunjeno, ○ nije, ＋ u dodatku – biomarkeri, – nema u CAP protokolu); klik vodi na
  pitanje; u naslovu broj popunjenih osnovnih elemenata.
- 69 protokola povezano sa 67 ICCR setova; 86% osnovnih ICCR elemenata ima odgovarajuće pitanje. Nazivi elemenata
  na srpskom. Pregled i spisak razlika: `docs/ICCR_mapiranje.md`; skripte `tools/iccr/`.
- **Ispravka šifara ICD-O-3 (v0.22):** 24 protokola sa histološkim tipovima grupisanim pod naslovom (mokraćna bešika,
  bubreg, prostata, larinks, usna duplja, nos i sinusi, timus, mokraćovod, uretra, intrahepatični holangiokarcinom…)
  sada dobijaju predlog morfologije (ukupno 1.176 tipova umesto 836). Šifre zavisne od lokalizacije prema ICD-O-3.2:
  acinarni adenokarcinom pluća 8551/3, prostate 8140/3; bazocelularni karcinom prostate 8147/3; invazivni mucinozni
  adenokarcinom pluća 8253/3. Dodate šifre urotelnih podtipova (SZO 2022).

## v0.23 — Makroskopski opis (2026-11-22)

- Sekcija **Makroskopski opis** na početku 94 protokola resekcije i biopsije: fiksacija, oznaka na posudi, broj
  delova, dimenzije, (resekcije) masa, orijentacija, tuš po marginama, (digestivne resekcije) dužina segmenta,
  opis, ključ kaseta, ko je uradio makroskopski opis (automatski).
- **Prikaz: Makroskopski opis**: samo makroskopski opis i elementi CAP protokola koji se beleže pri makroskopiji
  (sekcija Preparat, lokalizacija / fokalnost / veličina / broj tumora, makroskopski nalazi, mezorektum, masa
  prostate…) sa pratećim pitanjima iz iste sekcije. Isti odgovori kao u celom protokolu – idu direktno u izveštaj.
- Izbor prikaza se pamti po korisniku računara.

## v0.22 — Šifre ICD-O-3 i MKB-10 (2026-11-22)

- Nova sekcija **Šifre (ICD-O-3 / MKB-10)** na kraju 84 protokola, sa predlozima koje patolog potvrđuje:
  topografija iz lokalizacije tumora (211 odgovora) ili organa protokola (80 protokola), morfologija iz
  histološkog tipa (836 tipova), MKB-10 izvedena iz topografije i morfologije (/3 i /2; C43, C45, C46, D00–D09).
- Izvor: ICD-O-3.2 (IACR/SZO, konačna dopuna 2020) uz šifre koje su NAACCR/SEER dodali kasnije (8480/2, 8483/3,
  8484/3, 9111/3); topografija ICD-O-3. Tipovi bez sigurne šifre ostaju prazni (`tools/icdo/nekodirano.txt`).
- Provera ručno upisanih šifara (format i postojanje u tabeli).
- Predlozi sada rade i za tekstualna polja.
- Šifre su zajedničke varijable svih protokola – pretraga i izvoz po šiframa.
- Skripta `tools/icdo/build_icdo.py` sa ručno pregledanim tabelama (`curated_morphology.py`, `topography_rules.py`).

## v0.21 — Biomarkeri kao strukturisani dodatak (2026-11-22)

- „Dodatak” nudi slobodan tekst ili jedan od 11 CAP šablona za biomarkere; šabloni za tumor slučaja su prvi i
  označeni ★ (npr. dojka → Breast.Bmk; kolorektum → ColoRectal.Bmk i MMR; želudac/jednjak → HER2), MMR i
  kvantitativna IHH se nude uvek.
- Obrazac šablona sa prikazom teksta dodatka i brojem nepopunjenih obaveznih elemenata; potpis lozinkom.
- Odgovori iz šablona se čuvaju (`addenda.answers`) i indeksiraju kao varijable slučaja – pretraga i izvoz po
  biomarkerima (npr. `er_status = positive`), i posle ponovne izgradnje indeksa.
- Test enkripcije više ne zavisi od slučajnog sadržaja šifrovane datoteke.

## v0.20 — Dodaci, izmenjeni izveštaji, raniji nalazi pacijenta (2026-11-21)

- **Dodatak** potpisanom izveštaju: naknadni nalaz sa datumom i posebnim elektronskim potpisom (potvrda lozinkom);
  potpisani izveštaj ostaje nepromenjen. Dodaci su u prikazu, kopiji, pretrazi, JSON-u (`addenda`), HL7 poruci
  (OBX `ADDENDUM`) i nedeljnom izvozu.
- **Izmeni izveštaj** (zamenjuje „Ponovo otvori”): obavezan razlog; potpisana verzija se arhivira nepromenjena
  (`report_versions`), nova verzija počinje redom „IZMENJENI IZVEŠTAJ – verzija N…” i ponovo se potpisuje.
- **Istorija**: sve verzije (i zamenjene), dodaci i dnevnik promena slučaja.
- Kartica **Pacijent**: raniji nalazi istog pacijenta sa celim tekstom; dvoklik otvara slučaj.
- Izvoz JSON / HL7 premešten u meni „Izvoz ▾” (traka alata staje na ekran).
- Šema baze v5 (`addenda`, `report_versions`, `cases.version`, `cases.amend_reason`, indeks po ID-ju pacijenta).

## v0.19 — Zajednička baza i pilot (2026-11-21)

- **Zajednička baza u deljenom folderu**: mesto baze u `sinoptik.ini` (`C:\ProgramData\Sinoptik\`, pored
  programa ili `--config`). Prvo pokretanje na novom računaru nudi lokalnu ili zajedničku bazu.
- **Šifrovanje baze** (SQLCipher, AES-256) i rezervnih kopija. Ključ zaštićen za svaki računar (Windows DPAPI);
  kod za oporavak (14×4 znaka, sa kontrolnom grupom) prikazuje se jednom i potvrđuje.
- Podešavanja → **Baza podataka** (administrator): premeštanje baze u deljeni folder sa proverom kopije,
  šifrovanje na istom mestu, prikaz koda za oporavak, povezivanje sa drugom bazom.
- **Zaključavanje slučaja** sa „otkucajem” svakog minuta: 🔒 u listi, prikaz samo za čitanje sa imenom i
  računarom kolege, automatsko oslobađanje posle 3 min bez otkucaja, preuzimanje (administrator, upisuje se u istoriju).
- **Provera revizije pri čuvanju**: tuđe izmene se nikad ne prepisuju; ponuda da se vaš tekst kopira.
- Upozorenje kada broj slučaja već postoji.
- Mreža: rollback journal (nikad WAL), čekanje 15 s, ponovno povezivanje posle prekida, poruka umesto tihe greške;
  lista slučajeva se osvežava svakog minuta.
- Šema baze v4 (`case_locks`, `cases.rev`); stariji program odbija noviju bazu. Rečnik varijabli se upisuje samo kada
  se promeni.
- Rezervne kopije u zajedničkoj bazi pravi samo računar sa bazom (`server = da`); `server_task.bat` pravi noćni
  Windows zadatak; dnevnik `C:\ProgramData\Sinoptik\sinoptik.log`.
- Standardna dugmad na srpskom (U redu, Otkaži, Zatvori, Da, Ne, Sačuvaj…).
- Uputstvo za IT i plan pilota: `docs/PILOT.md`.
- Nova zavisnost: `sqlcipher3-wheels`.

## v0.18 — Pretraga slučajeva (2026-11-21)

- Novi prozor **Pretraga** (Ctrl+F): tekst iz izveštaja, broj slučaja ili ID pacijenta, uz uslove po
  varijablama (=, ≠, >, ≥, <, ≤, sadrži, odgovoreno) spojene sa I / ILI.
- Filteri: protokol, status, patolog koji je potpisao, period od–do.
- Vrednosti kategorijskih varijabli nude se iz baze, sa brojem slučajeva.
- Tabela rezultata sa traženim i dodatnim kolonama, sortiranje po koloni, dvoklik otvara slučaj.
- Izvoz u Excel (.xlsx, brojevi kao brojevi) i CSV (UTF-8, `;`). ID pacijenta se može zameniti šifrom
  (P0001 …) za istraživačke izvoze.
- Numerički odgovori se u rezultatima prikazuju kao normalizovan broj (dužine u mm) sa jedinicom u zaglavlju.
- Nova zavisnost: `openpyxl` (requirements.txt).

## v0.17 — 2026-11-21
**Korisnici, uloge, elektronski potpis i dnevne proverene rezervne kopije**
- **Prijava**: sopstvene Sinoptik lozinke (scrypt, min. 10 znakova, zaključavanje posle 5 pogrešnih pokušaja,
  obavezna promena početne lozinke) i prijava Windows nalogom; prvo pokretanje pravi administratora.
- **Uloge**: administrator, patolog, specijalizant (nacrti; potpisuje patolog), samo čitanje.
- **Finalizacija = potpis**: traži se lozinka; red „Elektronski potpisao: …” na kraju izveštaja; „Pripremio: …” za
  nacrt specijalizanta. Polje „Patolog” se popunjava iz prijavljenog korisnika.
- **Ponovno otvaranje** traži razlog (istorija beleži korisnika i razlog); brisanje samo administrator.
- **Automatsko zaključavanje** posle 15 min neaktivnosti (i Ctrl+L); slučaj ostaje otvoren.
- **Rezervne kopije**: SQLite backup API + provera + zip, pri prvom pokretanju u danu i pri zatvaranju; zaštita od
  istovremenog pravljenja na dva računara; čuvanje 14 dnevnih / 8 nedeljnih / 12 mesečnih / godišnje; nedeljni izvoz
  finalizovanih izveštaja (tekst + JSON); status u statusnoj liniji (narandžasto > 48 h, crveno > 7 dana);
  vraćanje kopije (administrator) uz prethodnu kopiju trenutne baze; `Sinoptik.exe --backup` za zakazani zadatak.
- Šema baze verzije 3 (korisnici, podešavanja, istorija kopija, ko je napravio / pripremio / potpisao slučaj),
  automatska nadogradnja uz prethodnu kopiju.

## v0.16 — 2026-11-21
**Nova struktura baze (lokalno): pretraživi odgovori, rečnik varijabli, pretraga celog teksta**
- Šema baze verzije 2: tabele `case_values`, `variables`, `variable_map`, indeks celog teksta `report_fts` (FTS5) i
  pogled `case_wide`. Postojeći slučajevi se automatski konvertuju pri prvom pokretanju, uz prethodnu kopiju baze.
- **Rečnik varijabli** (`sinoptik/variables.py`): 4.494 pitanja → 1.583 varijable; 410 varijabli se javlja u 2 ili
  više protokola (pT/pN/pM, LVI, PNI, gradus, veličina tumora, broj pregledanih / pozitivnih čvorova, MMR, HER2 …).
  Generička pitanja („navesti u mm”, „drugo”) se imenuju po pitanju uz koje stoje, da se ne bi mešala.
- Brojevi se čuvaju u jednoj jedinici (dužine u mm), uz kod opcije i tekst kako je odštampan.
- Pretraga u listi slučajeva sada pretražuje i ceo tekst izveštaja, bez obzira na dijakritike i po početku reči.
- Programski interfejs za pretragu po varijablama (I / ILI, >, ≥, <, ≤, =, ≠, sadrži) – osnova za ekran pretrage.
- `tools/export_dictionary.py`: rečnik kao CSV za pregled; ispravke kroz `variable_overrides.json`, bez nove verzije
  programa.

## v0.15 — 2026-11-21
**SZO: elementi izveštaja (bitni / poželjni) i preostale knjige za gradus**
- CAP parametri ostaju nepromenjeni; ispod njih plava napomena „SZO:” navodi SZO verziju gde se razlikuje:
  - **kolorektum** (SZO Digestive 6. izd., okvir 7.03): kvalitet preparata i za kolon, intramuralna / ekstramuralna
    vaskularna i limfna invazija posebno, rastojanje do proksimalne, distalne i cirkumferencijalne margine u mm,
    odgovor na terapiju (potpun / delimičan), poželjno MSI/MMR, mutacije i imunski odgovor;
  - **apendiks** (okvir 6.01): lokalizacija, perineuralna invazija i MMR su bitni (u CAP opcioni), tumorski depoziti
    za nemucinozni tip, peritonealne / neperitonealne metastaze, poželjno GNAS / RAS / TP53;
  - **dojka** (SZO Breast 6. izd.): brojanje mitoza (2 mm² digitalno), pojedinačni Nottingham skorovi, RCB posle
    neoadjuvantne terapije, „ER low positive” 1–10 %, HER2 0 naspram 0+.
  - Ostala poglavlja SZO Digestive 6. izd. (jednjak, želudac, tanko crevo, ampula, anus, jetra, žučni putevi,
    pankreas) i Breast 6. izd. (beta) nemaju okvir sa elementima izveštaja, pa nema napomena.
- Gradus iz preostalih knjiga (sve od 2020): retinoblastom (anaplazija, bez G1–G4), folikularni limfom (gradus više
  nije obavezan; FL3B = folikularni krupnoćelijski B-limfom), medularni karcinom štitaste žlezde (dvostepeni gradus),
  feohromocitom / paragangliom (PASS, GAPP, COPPS). Pedijatrijski protokoli se poklapaju sa SZO.

## v0.14 — 2026-11-21
**SZO klasifikacija tumora (Blue Books): plave napomene, CNS gradusi, gradus pljuvačnih žlezda, TNM provera**
- **Plave napomene „SZO:”** ispod izbora kod 32 pitanja gde se definicija u protokolu razlikuje od najnovijeg izdanja
  SZO knjige (čitano samo najnovije izdanje: 6. izdanje Digestive, Breast, Female Genital, Soft Tissue and Bone;
  5. izdanje ostale). Novi modul `sinoptik/who_notes.py`. Najvažnije:
  - kolorektum, tanko crevo, apendiks: dvostepeni gradus (nizak / visok) umesto G1–G4, pravila za podtipove;
  - jednjak, želudac: gradiraju se samo tubularni i papilarni adenokarcinom, dvostepeno;
  - endometrijum: preporučen binarni FIGO gradus; grlić: modifikovani FIGO za HPV-asocirani adenokarcinom (10 %);
  - skvamocelularni karcinom vulve, vagine, grlića i anusa: SZO ne preporučuje gradiranje;
  - mucinozni karcinom jajnika: gradus prema infiltrativnom obrascu (granica 10 %);
  - meka tkiva i kost: mitoze na mm², u biopsiji je konačan samo visok gradus, kost nema validiran sistem;
  - pluća (SCC bez gradusa), usna duplja, urotelni karcinom, koža.
- **CNS gradus prema SZO CNS 5. izdanju** (pročitana definicija i gradiranje svakog tipa): dodati angiocentrični gliom,
  PLNTY, difuzni astrocitom MYB/MYBL1, miksopapilarni ependimom, subependimom, svi medulobastomi; **uklonjeni**
  predlozi gde SZO ne dodeljuje gradus (CNS tumor sa BCOR ITD, CNS embrionalni tumor NEC/NOS, pituicitom / tumor
  granularnih ćelija / vretenastoćelijski onkocitom, tumori germinativnih ćelija).
- **Pljuvačne žlezde**: gradus / biološki potencijal iz histološkog tipa (ASCO smernica 2021, tabela 1; SZO 5. izd.).
- **Kolorektum**: adenoskvamozni → visok gradus, medularni → nije primenljivo (SZO Digestive 6. izd.).
- **TNM**: svi protokoli sa TNM koriste najmanje AJCC 8; svih 17 poglavlja AJCC verzije 9 je već u odgovarajućim
  CAP protokolima. Ispravljene granice veličine (≤ umesto <): pankreasni NET pT1 (2 cm), kolorektalni NET pT1a (1 cm),
  koža glave i vrata pT1/pT2 (2 i 4 cm).
- Uklonjen odeljak o uslovima korišćenja CAP iz README.

## v0.13 — 2026-11-21
**Pravila iz CAP napomena: gradus određen histološkim tipom i druge definicije koje imaju prednost**
Svaki predlog navodi napomenu iz koje potiče; patolog uvek može da ga promeni.
- **Gradus po tipu tumora**
  - Endometrijum: FIGO gradus samo za endometrioidni; serozni, svetloćelijski, de-/nediferentovani, karcinosarkom,
    mezonefroidni, skvamozni, gastrični tip, mešoviti i NEC → visokog gradusa.
  - Jajnik/jajovod/peritoneum: serozni (LGSC i HGSC), svetloćelijski, maligni Brennerov, de-/nediferentovani,
    mezonefroidni i karcinosarkom → „nije primenljivo”; nezreli teratom: dvostepeni gradus iz trostepenog.
  - Bubreg: rabdoidna ili sarkomatoidna morfologija → WHO/ISUP G4; hromofobni, karcinom sabirnih kanalića i
    SMARCB1-deficijentni medularni → „nije primenljivo”.
  - Urotelni karcinom (mokraćna bešika, TURBT, ureter/pijelon, uretra): podtipovi (mikropapilarni, ugnežđeni,
    plazmacitoidni, sarkomatoidni, …) → visokog gradusa.
  - Prstenaste ćelije → G3 (ampula, žučni putevi, žučna kesa, pankreas, kolorektum); mikropapilarni kolorektalni → G3.
  - Slabo diferentovani neuroendokrini karcinom → „nije primenljivo” (GI trakt, pankreas, anus, apendiks);
    adenokarcinom peharastih ćelija apendiksa → „nije primenljivo”.
  - Jednjak: adenoidno-cistični, mukoepidermoidni, NET i NEC → „nije primenljivo”; nediferentovani → G3.
  - Grlić materice: NEC → G3. Vagina: nediferentovani → „nije primenljivo”. Koža glave i vrata: verukozni SCC → „nije primenljivo”.
  - Sarkom materice: ESS niskog / visokog gradusa i nediferentovani sarkom.
  - Mezoteliom (epiteloidni): niskog / visokog gradusa iz nuklearnog gradusa i nekroze; ostali tipovi se ne gradiraju.
  - Meka tkiva: FNCLCC skor diferencijacije iz tipa (CAP tabela 4, miksoidni liposarkom ≥ 5 % hipercelularnosti = 3);
    DSRCT, alveolarni rabdomiosarkom, intimalni sarkom → G3; ASPS, sarkom svetlih ćelija, epiteloidni sarkom,
    ekstraskeletni miksoidni hondrosarkom, LGFMS, SEF, angiosarkom, SFT → ne gradira se.
  - CNS: SZO CNS5 gradus za tipove sa fiksnim gradusom (glioblastom, H3-izmenjeni gliomi, medulobastom,
    embrionalni tumori, pilocitni astrocitom, gangliogliom, DNET, tumori horoidnog pleksusa, …);
    germinativni tumori i PitNET → „nije primenljivo”.
  - Biopsija kosti: gradus iz tipa kao kod resekcije.
- **Druge definicije iz napomena**
  - **Ispravka – timus pT po AJCC verziji 9** (koju koristi CAP protokol): pT1a ≤ 5 cm / pT1b > 5 cm bez obzira na
    medijastinalnu pleuru; perikard, pluća i frenični nerv = pT2; brahiocefalična vena, VCS, zid grudnog koša,
    ekstraperikardni plućni sudovi = pT3. Ranije je primenjivano AJCC 8 pravilo.
  - Apendiks i kolorektum: tumorski depoziti bez zahvaćenih limfnih čvorova → pN1c; resekcija kolorektuma dobila
    pN predlog iz broja zahvaćenih čvorova (1 → pN1a, 2–3 → pN1b, 4–6 → pN2a, ≥ 7 → pN2b).
  - Pluća: invazija visceralne pleure → najmanje pT2a.

## v0.12 — 2026-11-21
**Kalkulatori za preostale pT kategorije, gradus kosti, provera RCB na 161 slučaju**
- **Novi pT predlozi** – CAP ove kriterijume ostavlja kao slobodan tekst, pa je iznad pT pitanja dodata kratka
  lista AJCC 8 kriterijuma (označiti sve što važi; predlaže se najviša kategorija):
  larinks (supraglotis, glotis, subglotis), nosna duplja i etmoid, maksilarni sinus, nazofarinks, hipofarinks
  (kriterijumi + veličina tumora), mukozni melanom glave i vrata.
- **Melanom irisa**: pT1a–pT4b iz proširenosti (iris / cilijarno telo / horioideja), veličine u satima kazaljke,
  sekundarnog glaukoma i zahvaćenosti sklere.
- **Kost**: pT za kičmu (broj susednih vertebralnih segmenata, nesusedni segmenti, kičmeni kanal, veliki krvni sudovi)
  i karlicu (broj segmenata, ekstraosealno širenje, sakroilijačni zglob, krvni sudovi, veličina ≤ / > 8 cm);
  **histološki gradus** iz histološkog tipa (SZO), a za hondrosarkom iz gradusa 1–3.
- **Meka tkiva**: pT za visceralne organe (proširenost i broj žarišta) i orbitu (proširenost i veličina).
- **RCB kalkulator proveren na 161 slučaju** (kohorta TransNEO, Sammut i sar., Nature 2022, dopunska tabela 1):
  RCB klasa se poklapa u 161/161, indeks u 159/161 na ±0,005 (najveća razlika 0,01). Slučajevi su trajni test.
- Obdukcija: uklonjeno polje „Ime osobe koja je dala saglasnost” (ostaje srodstvo sa preminulim).

## v0.11 — 2026-11-21
**Anonimni slučajevi: bez imena pacijenta**
- Ime i prezime pacijenta uklonjeno iz celog programa: obrazac, izveštaj, pretraga, lista slučajeva,
  JSON i HL7 izvoz, kao i polje „Ime i prezime pacijenta” u obdukcionom protokolu.
  Slučaj se identifikuje samo brojem slučaja i ID-jem pacijenta; izveštaj sada navodi „ID pacijenta”.
- Postojeće baze: pri prvom pokretanju imena se brišu, kolona se uklanja, a datoteka se kompaktuje
  (VACUUM), tako da imena ne ostaju ni u slobodnim delovima datoteke.
- Primer broja slučaja usklađen sa formatom odeljenja: `1234/26` (broj / poslednje dve cifre godine).

## v0.10 — 2026-11-21
**Obdukcioni protokoli, RCB kalkulator u aplikaciji, uklonjena upozorenja o konverziji**
- **Novi protokoli (107 ukupno), nova grupa „Obdukcija”**: CAP *Autopsy – Adult* i *Autopsy – Adult CNS*,
  verzija 1.0.0.0 (decembar 2023, najnovija), prevedeni na srpski: identifikacija i saglasnost, spoljašnji
  pregled, postupak obdukcije, telesne duplje, svi organski sistemi (uključujući koronarne arterije po granama,
  zaliske, mere komora, mase organa), CNS, dodatna ispitivanja i čuvanje tkiva.
  - Opcija **„Bez osobenosti”** nosi CAP definiciju normalnog nalaza (npr. „smeđkast, gladak i intaktan
    perikard”), koja se prikazuje u obrascu i štampa u izveštaju.
  - **ITM** se izračunava iz telesne mase i dužine tela.
  - Pitanja o stenozi (obrazac, akutne promene plaka, tip lezije, tromb) prikazuju se samo kada je
    ateroskleroza prisutna; mase organa uvek su vidljive.
- U izveštaju se jedinica ne ponavlja u nazivu polja („Masa srca: 350 g” umesto „Masa srca u gramima (g): 350 g”).
- Konverter: čita i PDF tekst (`pdftotext -layout`) i CAP definicije „Unremarkable includes …”.
- **Residual Cancer Burden (MD Anderson) kalkulator** u protokolu Dojka – invazivni karcinom (resekcija),
  nema potrebe za spoljnim sajtom. Nova polja: d1 i d2 ležišta tumora (mm), ukupna celularnost karcinoma (%),
  procenat in situ karcinoma, broj pozitivnih čvorova i prečnik najveće metastaze (mm).
  RCB indeks = 1,4 (f_inv · d_prim)^0,17 + [4 (1 − 0,75^LN) · d_met]^0,17 (Symmans i sar., JCO 2007),
  prikazuje se sa 3 decimale; RCB klasa (0 / I / II / III) sledi iz indeksa.
  Broj pozitivnih čvorova (makro + mikrometastaze, bez ITC) i najveća metastaza predlažu se iz odeljka
  „Limfni čvorovi”.
- Predlozi su sada mogući i za numerička polja (prikaz vrednosti, poređenje po vrednosti: 3,266 = 3.266).
- Uklonjena narandžasta traka „automatski preuzet iz CAP šablona i mašinski preveden” iz obrasca.

## v0.9 — 2026-11-21
**Kalkulatori za sve preostale TNM stavke, nedostajući CAP šabloni**
- **Novi protokoli (105 ukupno)**: tri CAP biomarker šablona u starijem formatu koje konverter ranije nije
  prepoznavao – Štitasta žlezda – biomarkeri, Želudac / EGJ – HER2 biomarker, Melanom – biomarkeri.
  Time su u aplikaciji svi aktuelni CAP šabloni (povučeni šabloni bez važećeg .docx nisu dodati: ždrelo,
  velike pljuvačne žlezde stare verzije, biopsija vagine).
- **pN – status čvorova za sve protokole**: „nisu dostavljeni” → pNX, „svi negativni” → pN0 (štitasta: pN0a);
  protokoli koji imaju samo pN0/pN1 dobijaju pN1 iz broja pozitivnih čvorova.
- **Novi pT predlozi**: Vaterova ampula, perihilarni i intrahepatični žučni vodovi, apendiks (uklj. LAMN i
  acelularni mucin), anus (veličina / susedni organi), NET duodenuma i ampule, mokraćna bešika, ureter i pijelon,
  uretra (izbor regije + pT za penilnu/žensku i prostatnu uretru), penis (pT1a/b iz LVI, PNI i gradusa),
  prostata (EPE, semene kesice, vrat bešike), testis (pTis–pT4, pT1a/b za čist seminom), nadbubrežna žlezda,
  mezoteliom pleure, timus, orofarinks (HPV+ i HPV−, veličina), kožni karcinom glave i vrata (veličina, dubina),
  jajnik / jajovod / peritoneum (pT1a–pT3c), vagina, trofoblastne neoplazme, melanom uvee (cilijarno telo i
  horioideja: AJCC tabela kategorija veličine × zahvaćenost cilijarnog tela × ekstraokularno širenje),
  retinoblastom, kost (regija + apendikularni skelet), filodes tumor, DCIS, medularni karcinom štitaste žlezde.
- **Novi pN predlozi**: anus (N1a/b/c po lokalizaciji), mokraćna bešika, ureter (veličina čvora), uretra,
  penis (ingvinalni broj, bilateralnost, karlični čvorovi, ENE), testis i RPLND (veličina mase, broj, ENE),
  pleura i timus (po lokalizaciji), pluća (N1/N2a/N2b/N3 po stanicama i strani tumora), glava i vrat
  (AJCC 8 sa ENE, veličinom i stranom; HPV+ orofarinks i pljuvačne žlezde po novim CAP kategorijama;
  nazofarinks), melanom kože (sateliti, srasli čvorovi, sentinel), Merkel (pN1a(sn)), grlić i endometrijum
  (karlični / paraaortni, makro / mikro / ITC), vulva, jajnik (≤ / > 10 mm), vagina, melanom uvee (pN1a/pN1b),
  štitasta žlezda (centralni / lateralni nivoi), DCIS (makro/mikrometastaze).
- Kada protokol ne nudi podkategoriju (npr. pN3b), predlog se svodi na glavnu kategoriju (pN3).
- Konverter: podrška za stariji format CAP šablona („Reporting Template” + „RESULTS”), spajanje
  prelomljenih zagrada u opcijama.

## v0.8 — 2026-11-21
**FIGO predlozi, kalkulatori u svim protokolima, spojeni prošireni TNM**
- Prošireni TNM je podrazumevano uključen, u spojenom zapisu (`pT4bN2aM1cL1V1Pn1G3R0Bd3pMMR`);
  UICC zapis sa razmacima i isključivanje ostaju u meniju.
- **FIGO stadijum – predlog** iz pTNM i drugih odgovora: grlić (FIGO 2018), endometrijum FIGO 2009 i
  **FIGO 2023** (histološki tip i gradus, LVSI, invazija miometrijuma, grlić, adneksa, seroza, POLE / p53,
  čvorovi mikro/makro, udaljena mesta), jajnik/jajovod/peritoneum (FIGO 2014), vulva (FIGO 2021), vagina,
  sarkomi materice i adenosarkom, gestacijske trofoblastne neoplazme.
- **Novi kalkulatori** (samo predlog, potvrđuje patolog):
  - prostata: ISUP gradusna grupa iz Gleason primarnog i sekundarnog obrasca (nova pomoćna polja);
  - meka tkiva: FNCLCC gradus (diferencijacija + mitoze na 10 HPF ili po mm² + procenat nekroze);
  - GIST: pT, gradus (mitoze / 5 mm²) i procena rizika (AFIP/Miettinen, želudac / tanko crevo / duodenum / rektum);
  - NET (želudac, duodenum/ampula, jejunum/ileum, apendiks, kolorektum, pankreas): WHO gradus iz Ki-67 i mitoza, pT;
  - dojka (biopsija): Nottingham gradus iz tri skora;
  - pT iz dubine / veličine / proširenosti: želudac, jednjak, tanko crevo, žučna kesa, distalni žučni vod,
    pankreas, jetra (HCC), bubreg, pluća (samo veličina), štitasta žlezda, melanom kože (debljina + ulceracija),
    Merkel, usna duplja (veličina + DOI), pljuvačne žlezde, grlić, vulva, endometrijum, sarkomi materice,
    meka tkiva (glava i vrat, trup/ekstremiteti, retroperitoneum), paragangliom;
  - pN iz broja pozitivnih čvorova: želudac, jednjak, tanko crevo, žučna kesa, žučni vodovi, ampula,
    pankreas, apendiks, jetra, bubreg, GIST, meka tkiva, NET (jejunum/ileum: manje od 12 / 12 ili više).
- pTNM red sada nalazi pT/pN/pM pitanja po kodovima, pa radi i za usnu duplju i štitastu žlezdu.
- Konverter: ispravljeno prelamanje teksta opcija, FIGO podnaslovi (npr. „IC:”) i rečenice-napomene
  koje su bile pretvarane u pitanja; ispravljene FIGO liste (jajnik) i pT liste (štitasta žlezda).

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
- Sažeci napomena: dojka A–O, kolorektum A–M.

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
