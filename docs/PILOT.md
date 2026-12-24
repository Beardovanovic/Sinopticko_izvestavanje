# BRPIS – zajednička baza i pilot (v0.26)

Uputstvo za IT službu bolnice i administratora programa. Baza slučajeva je jedna datoteka (`sinoptik.db`)
na posebnom računaru odeljenja („server”), u deljenom folderu. Svi računari za izveštavanje rade sa njom
preko mreže. Baza je šifrovana (SQLCipher, AES-256), a pristup folderu imaju samo članovi jedne Windows grupe.

---

## 1. Šta je potrebno

| | |
|---|---|
| **Računar sa bazom** | Windows 10/11, uvek uključen (bez spavanja i hibernacije), ne koristi se za izveštavanje |
| **Drugi disk** | Za rezervne kopije (unutrašnji ili USB); ne isti disk na kome je baza |
| **Mreža** | Radne stanice u istom domenu ili mreži; sat sinhronizovan sa domenom (zaključavanje slučajeva koristi vreme) |
| **Windows grupa** | npr. `Sinoptik korisnici` – patolozi, lekari na specijalizaciji i laboratorijski tehničari odeljenja |
| **Prostor** | Baza raste oko 5–10 MB na 1.000 slučajeva |

## 2. IT: deljeni folder

1. Na računaru sa bazom napraviti folder, npr. `D:\Sinoptik`.
2. **NTFS dozvole** na folderu: grupa `Sinoptik korisnici` – *Modify*; `Administrators` i `SYSTEM` – *Full control*.
   Ukloniti `Users` i `Everyone`. Program mora moći da pravi i briše privremenu datoteku `sinoptik.db-journal`
   u istom folderu – zato je potrebno *Modify* na folderu, ne samo na datoteci.
3. **Deljenje** (Share) kao `\\SERVER\Sinoptik`: dozvola deljenja *Change* za grupu `Sinoptik korisnici`.
4. **Isključiti keširanje van mreže** (Offline Files / Client-side caching) za ovaj share:
   Properties → Sharing → Advanced Sharing → Caching → „No files or programs from the shared folder are
   available offline”. Keširanje može da ošteti SQLite bazu.
5. Folder za rezervne kopije na drugom disku, npr. `E:\SinoptikKopije`: dozvole samo `Administrators` i `SYSTEM`
   (ne deliti ga na mreži).
6. Antivirus: po potrebi izuzeti `D:\Sinoptik\sinoptik.db` i `sinoptik.db-journal` od skeniranja u realnom
   vremenu (brži rad); odluka po bezbednosnoj politici bolnice.
7. Ne stavljati bazu u OneDrive, Dropbox ili drugi folder koji se sinhronizuje.

## 2a. Provera foldera pre pilota (IT ili administrator)

Pre nego što se baza premesti u deljeni folder, proveriti da folder radi ispravno sa SQLite bazom.
Provera ne dira bazu slučajeva: piše u probnu datoteku `sinoptik_proba.db`, koju na kraju briše.

1. **Na računaru sa bazom:** u komandnoj liniji iz foldera programa: `provera_mreze.bat D:\Sinoptik`
   (dvoklik bez parametra proverava folder trenutno podešene baze).
2. **Na svakoj radnoj stanici:** `provera_mreze.bat \\SERVER\Sinoptik` (prečica sa tim parametrom ili iz komandne linije).
   Putanju sa razmacima staviti pod navodnike: `provera_mreze.bat "\\SERVER\Sinoptik proba"`.
3. **Istovremeni rad:** na 2–3 radne stanice **u isto vreme** pokrenuti
   `provera_mreze.bat \\SERVER\Sinoptik /istovremeno` (traje 2 minuta). Svaki računar u izveštaju navodi koliko
   je upisa drugih računara video i da li je neki njegov upis izgubljen.

Šta se proverava i šta je potrebno:

| Provera | Prolazi kada | Ako ne prolazi |
|---|---|---|
| Putanja | pun mrežni naziv `\\SERVER\…` ili lokalni disk servera; nije OneDrive/Dropbox | izabrati drugi folder; mapirano slovo diska je upozorenje |
| Pisanje u folder | datoteke se prave i brišu | dozvola *Modify* na folderu (tačka 2.2) |
| Sat računara | razlika prema serveru ≤ 10 s (greška > 60 s) | sinhronizacija vremena sa domenom |
| Brzina upisa | medijana ≤ 200 ms, najsporiji ≤ 2 s | mreža, antivirus (tačka 2.6), keširanje (2.4) |
| Izgubljeni upisi | nijedan | **ne koristiti folder** – javiti IT (keširanje van mreže, filter drajveri) |
| Integritet probne baze | `ok` | isto kao iznad |
| Privremena datoteka | `-journal` ne ostaje | dozvola brisanja, antivirus |

Izveštaj se upisuje u `C:\ProgramData\Sinoptik\provera_<računar>_<vreme>.txt` i prikazuje u prozoru.
Isti izveštaj, zajedno sa dijagnostikom (verzija, baza, broj slučajeva, zaključavanja, status kopija, poslednje
linije dnevnika), daje i program: **Podešavanja → Provera i dijagnostika…** (administrator; od v0.33 ostali
korisnici nemaju meni Podešavanja). Izveštaj ne sadrži podatke o pacijentima i administrator ga prilaže uz
prijavu problema.

**Pilot počinje tek kada nema nijedne greške (✖) ni na jednom računaru.**

## 3. Administrator: računar sa bazom

1. Kao administrator raspakovati BRPIS u **`C:\Program Files\BRPIS`** (ne na Radnu površinu, u Preuzimanja ni u
   novi folder direktno na `C:\` – vidi 3b) i pokrenuti `Sinoptik.exe`.
2. Prvo pokretanje → „Nova baza samo na ovom računaru” → napraviti nalog administratora.
   *Ako već postoji baza iz probnog rada* (npr. starija verzija programa na računaru patologa): zatvoriti stari
   program, kopirati njegovu `sinoptik.db` (`%APPDATA%\IOV\Sinoptik\`) na računar sa bazom, u
   `%APPDATA%\IOV\Sinoptik\` korisnika koji je administrator, **pre** prvog pokretanja nove verzije, pa je pokrenuti. Program pre nadogradnje sam pravi kopiju
   `sinoptik_pre-v8_<datum>.db`, nadogradi bazu i – ako baza još nema korisnike – traži da se napravi nalog
   administratora. Proveriti da su svi slučajevi tu, pa nastaviti sa korakom 3. Stari program posle toga
   više ne koristiti.
3. **Podešavanja → Baza podataka… → Premesti bazu u deljeni folder…**
   - folder: `D:\Sinoptik` (lokalna putanja na ovom računaru)
   - Šifrovati: **Da**
   - Ovo je računar koji pravi rezervne kopije (server): **Da**
4. Program prikazuje **kod za oporavak ključa** (14 grupa po 4 znaka).
   **Odštampati ili prepisati i čuvati zaključano**, odvojeno od računara i diska sa kopijama.
   Kod je potreban za svaki novi računar i za vraćanje kopije na drugom računaru.
   **Bez koda šifrovana baza i kopije ne mogu da se otvore – niko ne može da ih povrati.**
5. Program se zatvara; pokrenuti ga ponovo i prijaviti se.
6. **Podešavanja → Rezervne kopije… →** folder `E:\SinoptikKopije` (podešava se na ovom računaru).
7. Desni klik na `server_task.bat` (pored `Sinoptik.exe`) → *Run as administrator*. Pravi Windows zadatak
   „Sinoptik\Rezervna kopija” (svaki dan u 02:00, i kada niko nije prijavljen) i odmah probnu kopiju.
   Rezultat svake kopije: `C:\ProgramData\Sinoptik\sinoptik.log`. Od v0.155 skripta prvo proverava dozvole
   foldera programa i **odbija** da napravi zadatak ako obični korisnici mogu da ga menjaju (vidi 3b).
8. **Podešavanja → Korisnici…**: dodati korisnike i nivo naloga (patolog ili lekar na specijalizaciji;
   administrator za onoga ko vodi program). Patolog i lekar na specijalizaciji vide samo svoje slučajeve, a u
   kartici „Pacijent” i potpisane ranije nalaze kolega za istog pacijenta (samo čitanje); tabela prava je u
   README-u. Laboratorijski tehničar dobija nivo „Laboratorijski tehničar” i laboratoriju (Imunolab, Histolab
   ili obe) – vidi 6d.
9. Stara nešifrovana datoteka je preimenovana u `sinoptik_premestena_<datum>.db` – kada je sve provereno,
   obrisati je trajno.

## 3a. Podešavanje servera – pregled koraka

**Podešavanja → Podešavanje servera…** (administrator) prikazuje sve korake iz tačaka 2–3 sa stanjem sada (✔ urađeno,
⚠ upozorenje, ✖ treba uraditi): baza u deljenom folderu, šifrovanje, kod za oporavak odštampan i zaključan (dva
primerka, jedan zapečaćen kod uprave ili IT-a; dugme „Odštampaj kod…”), rezervne kopije na drugom disku, noćni Windows
zadatak, drugi folder za kopije, provera mreže i da li je nadogradnja baze u toku. Svako dugme otvara postojeći prozor
za taj korak.

- **Premeštanje i šifrovanje** prenose i ono što je pored baze: snimke diktata (`diktati\`, ponovo šifrovane novim
  ključem i proverene pre nego što se baza premesti; ako nešto ne prođe, baza ostaje kakva je bila), model provere
  organa (`modeli\organi\`) i modele diktata (`diktat_modeli\`). `indeksi\` i `azuriranje\` se ne prenose (prave
  se ponovo). Folder koji je ručno podešen u programu ostaje gde jeste.
- Stara nešifrovana datoteka `sinoptik_premestena_<datum>.db` i stari folderi ostaju **14 dana**, pa ih BRPIS sam
  briše pri pokretanju administratora na tom računaru (zapis u `sinoptik.log`). Datum piše u poruci posle premeštanja.
- Kopije pre nadogradnje (`sinoptik_pre-vNN_<datum>.db` pored baze): čuvaju se najnovije 3, a nijedna mlađa od 14 dana
  se ne briše.
- **Drugi folder za kopije** (Rezervne kopije → „Drugi folder…”, preporuka: deljeni folder na drugom računaru): posle
  svake proverene kopije BRPIS je kopira i tamo i proverava. Ako ne uspe, rad se nastavlja, a administrator dobija
  upozorenje pri sledećem pokretanju (i red `UPOZORENJE` u logu noćne kopije).
- **Čitljivi izveštaji:** kod šifrovane baze nedeljni izvoz svih potpisanih izveštaja ide samo šifrovan, u rezervnu
  kopiju (`izvestaji.sifrovano` u .zip-u). Nešifrovan izvoz je samo ručna radnja administratora (Rezervne kopije →
  „Izvezi čitljive izveštaje…”, uz upozorenje). Nešifrovana baza radi kao ranije.
- **Vraćanje na novom računaru:** prvo pokretanje → „Vrati bazu iz rezervne kopije” → izabrati .zip, upisati kod za
  oporavak, izabrati gde je baza. Na računaru sa bazom: Rezervne kopije → „Vrati iz datoteke…”. Postojeća baza se
  uvek prvo sačuva kao kopija.
- **BitLocker** na disku servera i diska sa kopijama (IT) štiti i snimke, modele i kopije, ne samo bazu.
- **Šta NIJE u rezervnoj kopiji (od v0.159.0 to piše i u prozoru Rezervne kopije):** u kopiji je cela baza – svi
  slučajevi i potpisani izveštaji. Snimci diktata (`diktati\`, šifrovani), modeli diktata (`diktat_modeli\`) i
  model provere organa (`modeli\organi\`) – folderi **pored baze** na serveru (ako je u programu podešen drugi folder
  za snimke ili modele, onda tamo) – **nisu** u kopiji, zbog veličine. Posle gubitka diska servera baza ih i dalje
  navodi, ali ih nema. **Ručno:** jednom mesečno kopirati ta tri foldera (Windows Explorer, ceo folder) na disk za
  kopije, npr. `E:\SinoptikKopije\diktat_i_modeli\<datum>\`; vraćanje = kopirati ih nazad pored baze dok BRPIS
  nije pokrenut. Fotografije i skenirani preparati se čuvaju posebno (IT), vidi 6b.
- **Mesto za kopije:** šifrovana baza se ne sažima, pa je .zip približno veličine baze; čuva se ~35 kopija (14 dnevnih,
  8 nedeljnih, 12 mesečnih i godišnje), dakle disk za kopije treba oko 35 × veličina baze (isto i drugi folder).
- **Kopije tokom rada (od v0.159.0):** kopija u 02:00 je glavna kopija i pravi se odjednom (tada niko ne radi). Svaka
  kopija tokom dana (pri prvom pokretanju na serveru ako noćna nije uspela, pri zatvaranju, „Napravi kopiju sada”,
  pre vraćanja ili uvoza) kopira bazu u malim koracima sa kratkim pauzama, tako da ničije čuvanje ne čeka na nju.
  Ako kolege sve vreme čuvaju promene, kopija posle 10 minuta odustaje (pri zatvaranju posle 2) – to **nije greška**:
  statusna linija piše „Dnevna kopija nije napravljena … jer se radilo u bazi” i datum poslednje uspešne. Automatska
  dnevna kopija pokušava se još jednom posle 60 minuta, najviše dva puta dnevno. Crveno i upozorenje administratoru
  stižu tek kada poslednja uspešna kopija ima više od 24 sata, ili kada je uzrok pravi kvar (folder nedostupan,
  nedostaje ključ, oštećena kopija). Kopija se proverava sama za sebe (integritet, provera svake šifrovane stranice,
  broj slučajeva u kopiji), pa je ispravna i kada kolega sačuva slučaj dok se kopira.
- **Noćna kopija koja ne može ni da otvori bazu** (npr. na serveru nedostaje `kljuc.bin` posle reinstalacije
  Windows-a): od v0.159.0 to se ne vidi samo u logu – noćni zadatak upisuje kratko stanje pored baze
  (`sinoptik_nocna_kopija.json`, bez podataka o pacijentima), statusna linija na svakom računaru postaje crvena, a
  administrator dobija upozorenje pri sledećem pokretanju. Rešenje: pokrenuti BRPIS na serveru i upisati kod za
  oporavak ključa.
- **Oštećena kopija pri vraćanju:** BRPIS razlikuje pogrešan kod od oštećene datoteke (proverava svaku šifrovanu
  stranicu). Za oštećenu kopiju kaže „Kopija je oštećena … kod za oporavak nije problem” i ne traži kod ponovo –
  izaberite drugu kopiju. Posle vraćanja na novom računaru (server) BRPIS pita da li folderi za kopije iz vraćene baze
  važe i na ovom računaru, umesto da ih tiho zadrži.
- **Uvoz stare lokalne baze** (dugme „Uvezi lokalnu bazu…”, administrator): kada su računari pre zajedničke baze radili
  svaki na svojoj, slučajevi se prenose u bazu odeljenja jedan po jedan računar. Izabere se stara `sinoptik.db` (ako je
  šifrovana: ključ te baze ili njen kod za oporavak). Prvo se uvek prikaže **provera**: koliko je slučajeva novih, koliko
  ih već postoji isto u bazi odeljenja (preskaču se) i koliko ih je **u sukobu** (isti broj, drugačiji sadržaj, ili broj
  koji se preklapa sa rasponom) – ti se nikad ne upisuju ni ne menjaju; spisak se sačuva („Sačuvaj spisak sukoba…”) i
  rešava ručno. Tek na „Uvezi” BRPIS napravi proverenu rezervnu kopiju baze odeljenja i uveze samo nove slučajeve sa
  svim njihovim zapisima (verzije izveštaja, dopune, istorija, nalozi laboratorije sa antitelima i rezultatima IHC,
  saopštenja, zadržavanja, RFZO, nalepnice). Autori koji nemaju nalog dobijaju **isključen** nalog (da se zna ko je
  potpisao); postojeći nalozi se ne menjaju. Ne uvoze se podešavanja, zalihe, registri (temperature, hemikalije, EQA,
  SOP…), snimci diktata ni uputi imidžinga/nuklearne medicine – provera ih navodi. Stara datoteka se ne menja (radi se
  na privremenoj kopiji); ponovni uvoz iste baze ne menja ništa.

**Nadogradnje baze (pravilo za razvoj):** promene šeme su samo dodavanje (nove tabele, nove kolone sa podrazumevanom
vrednošću), bez brisanja i preimenovanja. Računar koji još radi staru verziju dok drugi nadograđuje bazu i dalje piše u
nju do prinudnog restarta (v0.54), pa stara verzija mora da radi i sa novom šemom.

## 3b. Folder programa i nadogradnje (v0.155)

Noćni zadaci (rezervna kopija u 02:00 na računaru sa bazom, obuka diktata u 22:00 i obuka provere organa u 23:30 na
jačem računaru) rade kao **SYSTEM**, sa punim pravima nad računarom, i pokreću program iz njegovog foldera. Ko može da
izmeni datoteku u tom folderu, može da preuzme računar. Zato:

- **Folder programa na računaru sa bazom i na jačem računaru menjaju samo administratori i SYSTEM.** Preporuka:
  `C:\Program Files\BRPIS` (raspakuje administrator; Windows tom folderu sam daje prava samo za čitanje običnim
  korisnicima). Nije dozvoljeno: Radna površina, Preuzimanja ili drugi folder u `C:\Users\…` (menja ga taj korisnik),
  mrežni folder, niti novi folder direktno na `C:\` (npr. `C:\BRPIS`), jer Windows tu svim prijavljenim korisnicima
  daje pravo izmene – osim ako IT ukloni pravo *Izmena/Pisanje* za *Users* i *Authenticated Users*.
- `server_task.bat`, `Zakazi obuku diktata.bat` i `Zakazi obuku provere organa.bat` pre pravljenja zadatka čitaju
  dozvole foldera (`python\python.exe -m sinoptik.netcheck --dozvole <folder>`) i **odbijaju** sa porukom na srpskom
  ako obični korisnici mogu da menjaju folder, njegove datoteke (`main.py`, `python\`, `sinoptik\`, `verzije\`) ili
  da ga zamene (pravo brisanja u nadređenom folderu). Upozorenje (zadatak se ipak pravi): pravo izmene ima jedan
  imenovani nalog koji nije administrator – proveriti da li je to potrebno.
- **Provera i dijagnostika** (--provera) ima red „Dozvole foldera programa”: greška na računaru sa bazom, upozorenje
  na ostalim računarima. Noćna kopija upisuje `UPOZORENJE` u `sinoptik.log` ako folder nije zaštićen.
- **Nadogradnje na zaštićenim računarima:** obični korisnik tu ne može da instalira novu verziju. Novu verziju
  instalira noćni zadatak (02:00) ili administrator kada pokrene BRPIS; ostali korisnici do tada rade u trenutnoj
  verziji (bez prinudnog restarta, uz poruku). Na računaru bez noćnog zadatka folder programa može ostati gde jeste.
- **Samo objave koje je zabeležio Administrator:** od v0.155 računar instalira samo verziju čija je kontrolna suma
  (SHA-256) upisana u bazu slučajeva pri objavi („Objavi verziju…” i „Vrati prethodnu verziju”, uz lozinku
  administratora). Zip i `objava.json` u folderu `azuriranje\` više nisu dovoljni: ko ih zameni bez zapisa u bazi, ne
  dobija ništa (red u `sinoptik.log`). Objavljivati samo iz BRPIS 0.155 ili novijeg; objava iz starije verzije nema
  zapis, pa je noviji računari ne instaliraju (prozor „Objavi verziju…” to prikazuje kao „PAŽNJA”) – objaviti je
  ponovo. Pun efekat ima tek kada je i **osnovni folder programa** (onaj koji je raspakovan, sa `Sinoptik.exe`) iz
  v0.155 ili novije: starija osnovna verzija jutarnju instalaciju radi po starom. Zato v0.155 jednom ručno raspakovati
  preko starog foldera (prenos: `modeli\`, `sinoptik.ini`, `diktiranje_recnik.txt`) na računaru sa bazom i jačem
  računaru, a preporučljivo i na ostalim.
- **Preuzimanja modela i alata** (`Preuzmi model …bat`, `Pripremi racunar za obuku diktata.bat`) preuzimaju samo
  javne alate i modele, svaki u tačno određenoj verziji (revizija na Hugging Face-u, izdanje llama.cpp, verzija
  paketa) i proveravaju SHA-256 svake datoteke posle preuzimanja; ako se ne slaže, datoteka se briše i preuzimanje
  staje sa porukom. Pored modela ostaje `IZVOR.txt` (izvor i revizija). Nikakvi podaci o pacijentima ne idu napolje,
  a program za rad i dalje ne treba internet.

## 4. Radne stanice

1. Raspakovati BRPIS i pokrenuti `Sinoptik.exe`.
2. Prvo pokretanje → **„Zajednička baza odeljenja”** → `\\SERVER\Sinoptik\sinoptik.db`.
   Od v0.153.0 radi i mapirano slovo diska (npr. `S:\sinoptik.db`); preporuka ostaje pun mrežni naziv.
   Ako baza na podešenoj putanji ne postoji (premeštena, preimenovana, pogrešna putanja), BRPIS javlja
   „Baza slučajeva nije pronađena” i **ne** pravi novu praznu bazu.
3. Upisati **kod za oporavak ključa** (jednom po računaru; ključ se čuva zaštićen samo za taj računar).
4. Prijava korisničkim imenom i lozinkom (ili Windows nalogom, ako je uključeno).

Podešavanje se upisuje u `C:\ProgramData\Sinoptik\sinoptik.ini` i važi za sve korisnike tog računara.
Za veći broj računara IT može unapred postaviti tu datoteku (primer: `sinoptik.ini.primer`) – kod ključa
se i tada upisuje jednom na svakom računaru.

**Važno:** posle koraka 3 svaki Windows korisnik koji može da se prijavi na taj računar može da dođe do cele baze,
i bez BRPIS-a. Zato na računare sa BRPIS-om smeju da se prijavljuju samo zaposleni odeljenja – vidi tačku 7a.

## 5. Kako radi zajednički rad

- **Zaključavanje slučaja**: ko otvori nacrt, taj ga uređuje. Drugi vide 🔒 u listi i slučaj samo za čitanje,
  sa imenom kolege i računarom. Kada kolega pređe na drugi slučaj ili zatvori program, slučaj se oslobađa
  (prikaz se osveži sam u roku od minuta).
- **Pad računara ili mreže**: zaključavanje ističe samo posle 3 minuta.
  Administrator može odmah da ga preuzme („Preuzmi uređivanje”).
- **Zaštita od prepisivanja**: ako je slučaj u međuvremenu izmenio neko drugi, čuvanje se odbija
  (ništa se ne prepisuje); program nudi da se vaš tekst kopira u clipboard.
- **Isti broj slučaja** dva puta: program pita (dozvoljeno za drugi tumor istog pacijenta).
- **Nova verzija programa**: sve radne stanice treba ažurirati zajedno. Starija verzija odbija da otvori bazu
  koju je nadogradila novija. Postupak: (1) svi zatvore program; (2) na računaru sa bazom zameniti folder
  programa novim (folder `C:\ProgramData\Sinoptik` sa podešavanjem i ključem ostaje); (3) pokrenuti novu
  verziju prvo na računaru sa bazom – ona nadogradi bazu i napravi kopiju pre nadogradnje; (4) zameniti program
  na radnim stanicama. Verzija se vidi u meniju korisnika (gore desno, uz ime) i u
  **Podešavanja → Provera i dijagnostika…**
- Lista slučajeva se osvežava svakog minuta.

## 6. Plan pilota (predlog: 2 nedelje)

**Učesnici:** 2–3 patologa i 1 lekar na specijalizaciji, na 3–4 računara; administrator programa; kontakt u IT službi.

**Prva nedelja – svakodnevni rad i ciljani testovi**

| # | Provera | Očekivano |
|---|---|---|
| 1 | Dva korisnika otvore isti nacrt (lekar na specijalizaciji i patolog kome je dodeljen, ili jedan od njih i administrator) | Drugi vidi 🔒 i ime prvog, ne može da menja |
| 2 | Prvi pređe na drugi slučaj | Drugi za ≤ 1 min može da uređuje |
| 3 | Izvući mrežni kabl dok je slučaj otvoren | Poruka „Baza trenutno nije dostupna”; posle povratka mreže rad se nastavlja; nesačuvano se ne gubi bez upozorenja |
| 4 | Ugasiti računar dok je slučaj otvoren | Slučaj se oslobađa posle 3 min (ili ga administrator preuzme) |
| 5 | Lekar na specijalizaciji pripremi i u polju „Patolog” izabere patologa; taj patolog potpiše | Slučaj se pojavi u listi izabranog patologa; potpis sa imenom i vremenom, potvrda lozinkom |
| 5a | Svako vidi samo svoje: patolog A traži slučaj patologa B u listi levo | A ga ne vidi; administrator vidi sve; lekar na specijalizaciji nema „Izvoz”, a ni on ni patolog nemaju „Pretragu” i „Podešavanja” |
| 5b | Patolog menja svoj potpisan izveštaj u roku od 3 dana, pa posle roka | U roku: „Izmeni izveštaj” radi, traka pokazuje do kada; posle roka dugme je sivo i izmenu otvara administrator |
| 5c | Raniji nalaz istog pacijenta: patolog A otvori svoj slučaj pacijenta kome je patolog B već potpisao nalaz, pa pogleda karticu „Pacijent” | Potpisan nalaz patologa B je u listi sa imenom i oznakom „samo čitanje”; tekst se čita ispod, dvoklik ga ne otvara; nacrt patologa B se ne vidi |
| 6 | Pretraga i izvoz u Excel sa šiframa pacijenata (administrator) | Ispravni rezultati, bez ID-ja pacijenata u datoteci |
| 7 | Noćna kopija | Novi .zip u `E:\SinoptikKopije` svako jutro; zapis „OK” u logu; zeleni status u programu |
| 8a | Dodatak potpisanom izveštaju (tekst i biomarkeri) | Potpisani izveštaj nepromenjen; dodatak sa potpisom; vidi se u istoriji |
| 8b | „Izmeni izveštaj” sa razlogom, ponovno potpisivanje | Nova verzija; stara ostaje u istoriji |
| 8c | Šifre ICD-O-3 / MKB-10 i kartica ICCR | Predlozi odgovaraju histološkom tipu i lokalizaciji; prijaviti svaku pogrešnu šifru |
| 8d | Izvoz za registar za rak (režim T) za nedelju pilota | Datoteka se prihvata u registru; izmenjeni slučajevi idu kao ispravka |
| 8e | Diktiranje makroskopskog opisa (🎤 iznad polja „Opis”), 5 slučajeva po patologu | Tekst se pojavljuje dok se govori; posle puštanja konačni tekst latinicom za ≤ 1 min; zabeležiti pogrešno prepoznate stručne reči (dodati ih u `diktiranje_recnik.txt`) i vreme konačnog prepisa |

**Druga nedelja – oporavak**

| # | Provera | Očekivano |
|---|---|---|
| 8 | Na posebnom računaru: vratiti jučerašnju kopiju pomoću koda za oporavak | Svi slučajevi do kopije su tu |
| 9 | Isključiti disk za kopije na 2 dana | Narandžasto upozorenje u programu posle 48 h |
| 10 | Brzina na mreži | Otvaranje i čuvanje slučaja ≤ 1–2 s |

**Beleženje:** za svaki problem – datum, vreme, računar, korisnik, broj slučaja, šta se desilo
(snimak ekrana ako je moguće). Ne beležiti imena pacijenata.

**Dnevnik pilota** (tabela „BRPIS – dnevnik problema u pilotu”, kod administratora programa) ima četiri lista:

| List | Šta se upisuje | Ko upisuje |
|---|---|---|
| Problemi | jedan red po problemu (polja iz „Beleženja” iznad), da li blokira rad, status | svaki korisnik; administrator dopunjava status |
| Testovi pilota | rezultat testova 1–10, 5a–5c, 8a–8e i L1–L19 (laboratorija, 6d): Prošlo / Delimično / Nije prošlo / Nije rađeno | administrator programa |
| Provera foldera | rezultat `provera_mreze.bat` (2a) po računaru | IT ili administrator |
| Noćne kopije | svako radno jutro: da li je noćna kopija uspela (test 7) | administrator programa |

Pre početka pilota dogovoriti ko je administrator programa i gde korisnici prijavljuju problem ako nemaju pristup tabeli
(npr. poruka administratoru sa brojem slučaja; administrator dodaje izveštaj iz *Provera i dijagnostika…*).

**Uslov za prelazak na redovan rad:** provera foldera (2a) bez grešaka na svim računarima; nijedan izgubljen ili
prepisan izveštaj; testovi 1–9 i 8a–8e prošli;
noćna kopija uspešna svih radnih dana; korisnici nemaju blokirajućih primedbi.

## 6a. Diktiranje: modeli na računarima

- Whisper modeli (~4,6 GB) su u folderu `modeli\` pored programa. Preuzimaju se **jednom**: „Preuzmi model za
  diktiranje.bat” (preko proxy-ja bolnice iz Windows podešavanja; drugi proxy: `--proxy http://adresa:port`),
  ili se folder `modeli` kopira sa računara gde je već preuzet (USB ili deljeni folder) – posle toga internet
  nije potreban.
- Preporuka: preuzeti jednom (npr. na računaru administratora) i kopirati na ostale računare; ne preuzimati
  na svakom računaru posebno.
- Bez modela dugme mikrofona je sivo i piše zašto. Na računaru sa grafičkom karticom (NVIDIA/CUDA) prepis je brži.
- Za konačni prepis na procesoru treba ~3 GB slobodne radne memorije; računari sa 8 GB RAM-a rade, sa 4 GB ne.
- **Izbor modela (jednom, pre pilota):** „Preuzmi modele za poredjenje.bat” preuzima i dva modela doučena za
  srpski (~3 GB svaki). Zatim Podešavanja → Poređenje modela za diktiranje: snimiti 5–10 pravih opisa
  (30–60 s, sa brojevima i merama) i uz svaki upisati tačan tekst, pa „Uporedi”. Izabrati model sa najmanje
  ponderisanih grešaka (ako je mnogo sporiji, i brzinu uzeti u obzir) i kliknuti „Koristi izabrani model”.
  Na ostale računare kopirati folder `modeli` i red `[diktiranje]` iz `sinoptik.ini`.

## 6b. Makroskopske fotografije (stanica Hiplaas DFB800)

Fotografije sa makroskopske stanice čuvaju se u deljenom folderu; BRPIS ih samo **čita** i prikazuje u
panelu **Fotografije** (levo, ispod liste slučajeva) za otvoreni slučaj. Ništa ne kopira, ne menja i ne briše na tom folderu.

**Raspored foldera** – jedan folder po slučaju, grupisano po godini:

```
\\SERVER\Makroskopija\
  2026\
    1234-26\
      1234-26_1_01.jpg
      1234-26_1_02_presek.jpg
      1234-26_2_01.jpg
  2027\
```

- Folder = broj slučaja, kosa crta zamenjena crticom: `1234/26` → `1234-26`, bez slovnog prefiksa
  (i kad je u BRPIS-u unet `C-1234/26`, folder je `1234-26`). Godina iz nastavka `/26`.
- Datoteka = `<slučaj>_<deo>_<redni broj>[_reč].jpg`; deo (1, 2, …) se izostavlja kod jednog uzorka
  (`1234-26_01.jpg`). Reč je opciona (`presek`, `blokovi`). Fotografije sa drugim imenom (npr. ime koje daje
  kamera) se i dalje prikazuju, samo bez dela; dozvoljen je i podfolder po delu (`1234-26\2\…`).
- Nova fotografija istog slučaja (dodatna obrada, dodatak) ide u isti folder sa sledećim rednim brojem.
- **U imenima nikada ID pacijenta, broj istorije, JMBG ni ime** – samo broj slučaja. Veza sa pacijentom je u
  šifrovanoj bazi. Uput i nalepnice sa imenom ne fotografisati (ili ih pokriti).

**IT:**
1. Share `\\SERVER\Makroskopija` (može na istom računaru kao baza, ali **ne** u folderu baze).
2. Dozvole: nalog makroskopske stanice – *Modify*; grupa `Sinoptik korisnici` – samo *Read*.
3. Fotografije nisu šifrovane (za razliku od baze): pristup samo navedenim nalozima. Rezervne kopije
   fotografija posebno od kopija baze (veličina: ~12 000 slučajeva godišnje).
4. Na stanici Hiplaas podesiti čuvanje u `\\SERVER\Makroskopija\<godina>\<broj slučaja>\` sa imenom
   `<broj slučaja>_<deo>_<redni broj>`; broj slučaja se unosi ili očitava bar-kodom. Ako softver stanice ne
   može da napravi taj raspored, javiti – BRPIS prihvata i `\\SERVER\Makroskopija\<broj slučaja>\` (bez godine).

**Administrator:** Podešavanja → **Folder makroskopskih fotografija…** (ili dugme „Folder fotografija…” u
panelu) → `\\SERVER\Makroskopija` (pun mrežni naziv, ne mapirano slovo), „Za sve računare”. Čuva se u
zajedničkoj bazi. Na pojedinačnom računaru može se izabrati drugi folder „Samo za ovaj računar” (npr. drugi
share ili probni folder); to podešavanje ima prednost dok se ne ukloni. Od v0.33 folder menja samo
administrator (i za sve računare i za jedan); ostali korisnici nemaju dugme za promenu foldera.

**Provera u pilotu:** na stanici fotografisati probni slučaj, otvoriti ga u BRPIS-u na drugom računaru –
panel *Fotografije (n)* pokazuje sve snimke po delovima; dvoklik otvara fotografiju u Windows pregledaču.

## 6c. Skenirani preparati (skener Pannoramic 250, 3DHISTECH)

Skener čuva svaki preparat kao folder u jednom velikom folderu, sa imenom samo po vremenu skeniranja i mestu u
skeneru, bez broja slučaja. BRPIS čita oba formata koja skener pravi:

```
F:\DICOM\Root directory\
  slide-2026-11-04T07-06-34-R1-S1\   1_Map, 2, 3, 4_0 … 13_0   (DICOM, bez ekstenzije)
  slide-2026-11-04T07-06-34-R1-S1.xml

…\
  slide-2026-11-04T07-06-34-R1-S1.mrxs
  slide-2026-11-04T07-06-34-R1-S1\   Slidedat.ini, Index.dat, Data0000.dat …   (.mrxs)
```

Broj slučaja je samo **odštampan na nalepnici** stakla (gore `10741/26`, dole kalup `000001`). BRPIS zato
čita samo sliku nalepnice (DICOM datoteka `2` ili jedna mala slika iz .mrxs, ~400 KB – nikad sam preparat), prepoznaje odštampani broj (OCR, na
računaru, bez interneta) i pamti „preparat → slučaj, kalup” u zajedničkoj bazi, tako da se svaka nalepnica
čita samo jednom za sve računare. Novi preparati se uzimaju na svaka 2 minuta. Nalepnica .mrxs preparata je u
datoteci okrenuta naglavačke; BRPIS to prepoznaje i sličicu prikazuje uspravno. Dvoklik SlideViewer-u daje
`.mrxs` datoteku, a kod DICOM-a folder preparata.

- Panel **Preparati** (desna trećina, dole) pokazuje preparate otvorenog slučaja po kalupima; sličica je uspravna:
  nalepnica (uvek okrenuta da se čita) iznad obrađenog skena tkiva, pa se pogrešna dodela odmah vidi. Preparati se
  traže i u svim podfolderima izabranog foldera, kako god da se zovu. Dvoklik otvara preparat u SlideViewer-u; desni klik → „Dodeli
  drugom slučaju…”. Razmak (ili desni klik → „Pregled preparata…”) otvara pregled u samom BRPIS-u: obrađen
  sken na malom uvećanju (kartica „Sken”), celo staklo, uvećana nalepnica i tkivo, i podaci skenera (objektiv, rezolucija, površina, trajanje) – korisno i za
  rukom pisane nalepnice u nerazvrstanim.
- Nalepnica koja se ne pročita (rukom pisana, razmazana, bez `/`) ide u **Nerazvrstani preparati**
  (dugme u panelu ili Podešavanja): izabrati jedan ili više uzastopnih preparata, upisati broj slučaja (i prvi
  kalup) → „Dodeli izabrane”. Ručna dodela uvek ima prednost nad OCR-om.
- Na nalepnici nikad ime pacijenta – slika nalepnice se vidi u BRPIS-u, a sličice se čuvaju samo lokalno
  (`%LOCALAPPDATA%\Sinoptik\cache\preparati`).

**IT:**
1. Folder skenera (`F:\DICOM\Root directory` na računaru skenera) podeliti na mreži kao share, samo *Read* za
   grupu `Sinoptik korisnici`. Skener ostaje jedini koji piše u folder.
2. Mreža: BRPIS čita samo nalepnice (~400 KB po preparatu), SlideViewer ceo preparat (stotine MB) – za
   pregled preko mreže potreban je bar 1 Gb/s do računara skenera ili servera.

**Administrator:** Podešavanja → **Folder skeniranih preparata…** → `\\SKENER\DICOM\Root directory` (pun mrežni
naziv), „Za sve računare”. **Program za preparate (SlideViewer)…** – podrazumevano se SlideViewer nalazi sam u
Program Files\3DHISTECH; drugi put se bira samo za taj računar.

**Provera u pilotu:** skenirati nekoliko preparata jednog slučaja, posle 2–3 minuta otvoriti slučaj u BRPIS-u
– panel *Preparati (n)* pokazuje ih po kalupima; dvoklik otvara u SlideViewer-u. Pogledati i listu
Nerazvrstanih i zapisati u dnevnik pilota koliko nalepnica OCR nije pročitao.

## 6d. Laboratorija (od v0.34)

Narudžbenice za dodatnu obradu materijala idu od lekara do laboratorije kroz istu zajedničku bazu. Opis rada je
u README-u (odeljak „Laboratorija”); ovde je samo ono što treba podesiti i proveriti.

**IT:**
1. Računar u svakoj laboratoriji (Imunolab, Histolab) je obična radna stanica: postupak iz tačke 4, isti deljeni
   folder i isti kod za oporavak ključa. Tehničari su članovi grupe `Sinoptik korisnici`.
2. Mrežni štampač svake laboratorije dodati u Windows na **svakom računaru sa kog lekari naručuju**
   (Podešavanja → Štampači i skeneri), po mogućstvu pod istim nazivom na svim računarima. Sa računara na kome
   štampač laboratorije nije dodat narudžbenica ide samo elektronski. Drugi način (od v0.40.1): štampaču dati
   stalnu IP adresu (rezervacija na DHCP-u) i dozvoliti vezu sa računara lekara na port **9100** štampača (na
   HP LaserJet Pro 4003dn / M404dn je štampa preko porta 9100 uključena fabrički); tada se u Windows ništa ne dodaje.
3. Sat računara u laboratoriji sinhronizovan sa domenom, kao i na ostalim stanicama (vremena na karticama).

**Administrator:**
1. **Podešavanja → Korisnici…**: nalog za svakog tehničara, nivo „Laboratorijski tehničar”, laboratorija
   Imunolab, Histolab ili obe. Tehničar posle prijave dobija tablu svoje laboratorije, bez pristupa nalazima.
2. **Podešavanja → Štampači laboratorija…**: za svaku laboratoriju naziv štampača „Za sve računare”; „Probna
   strana” na bar jednom računaru lekara. „Samo ovaj računar” samo tamo gde se štampač zove drugačije. Za štampač
   po IP adresi: „Način: Mrežni štampač (IP adresa i port)”, adresa i port 9100, pa „Probna strana”.
3. Spisak antitela: tehničar Imunolaba (ili administrator) na tabli → **Antitela… → Uvezi iz fajla…**
   (.txt, .csv ili .xlsx sa po jednim nazivom u redu ili u jednoj koloni) ili ručni unos. Bez spiska antitela
   imunohistohemija ne može da se naruči.
4. **Analize…** na tabli svake laboratorije: proveriti ponudu; analizu koju laboratorija ne radi ukloniti iz
   ponude.
5. Zalihe reagenasa (od v0.38, nije obavezno): fajl za uvoz antitela može da ima i kolone **Klon**, **Proizvođač**,
   **Lot** i **Rok trajanja**; program ih prepoznaje po naslovima, a mogu i da se izaberu ručno. Isti fajl može da
   se uveze ponovo kada stignu novi lotovi: menja samo ono što je u njemu upisano. Pojedinačno antitelo:
   **Antitela… → Podaci i lot…**. Antitelo kome je rok trajanja istekao lekari ne mogu da naruče dok se ne upiše
   novi lot.

**Provera u pilotu** (lekar i tehničar, svako za svojim računarom):

| # | Provera | Očekivano |
|---|---|---|
| L1 | Patolog iz trake „Dodatna obrada materijala” pošalje imunohistohemiju sa 3 antitela, „Samo elektronski” | Na tabli Imunolaba se za ≤ 20 s, bez ikakve radnje, pojavi žuta kartica u „Naručene”: patolog, PH broj, organ, kalup, ID pacijenta, antitela 1–3, vreme naručivanja; Histolab je ne vidi |
| L2 | Patolog pošalje „Histolab · Dodatno sečenje – n nivoa (dubine na po 50 µm)”, „Elektronski i odštampaj” | Narudžbenica izađe na štampaču Histolaba; kartica je na tabli Histolaba, ne i Imunolaba |
| L3 | Tehničar klikne „Preuzmi”, pa „Predviđeno vreme…” (imunohistohemija: tura i datum; ostalo: danas ili sutra i vreme) | Kartica je bela u „U radu” sa imenom tehničara i vremenom; patolog u traci otvorenog slučaja za ≤ 20 s vidi „u radu”, ko je preuzeo i predviđeni završetak |
| L4 | Tehničar klikne „Završeno i predato” | Zelena kartica u „Završeni preanalitički procesi” sa imenom i vremenom; patolog vidi „završeno i predato” |
| L5 | Lekar na specijalizaciji predloži analizu; patolog izabran u polju „Patolog” je potvrdi | Do potvrde laboratorija ne vidi ništa; patologu dugme pokazuje „Laboratorija (1)”; posle „Potvrdi i pošalji” kartica je na tabli, sa imenom patologa |
| L6 | Tehničar Imunolaba označi antitelo „Nije trenutno dostupno”, pa ga vrati na „Dostupno” | Kod lekara je antitelo za ≤ 20 s sivo i ne može da se izabere; posle vraćanja opet može |
| L7 | Dva tehničara iste laboratorije na dva računara kliknu „Preuzmi” na istoj kartici | Kartica pripada prvom; drugi dobija poruku ko ju je preuzeo i tabla mu pokaže novo stanje |
| L8 | Tabla ostane 15 minuta bez aktivnosti (ili Ctrl+L) | Tabla se i dalje vidi i osvežava, ali dugmad ne rade do „Prijava”; posle prijave drugog tehničara radnje nose njegovo ime |
| L9 | Administrator: Laboratorija → Evidencija laboratorije (Excel)… za dane pilota → „Izvezi u Excel…” | Jedan red po narudžbenici iz L1–L5, sa podacima sa kartice; kolone analiza i antitela su popunjene; ID pacijenta je sačuvao vodeće nule |
| L10 | Tehničar Imunolaba: Antitela… → dvoklik na antitelo → upiše klon, lot i rok trajanja koji je istekao juče | U spisku je antitelo tamnocrveno, stanje „istekao rok”; na tabli Imunolaba stoji „Reagensi: 1 istekao – prikaži”; kod lekara je za ≤ 20 s sivo, „(istekao rok)”, i ne može da se izabere |
| L11 | Isti tehničar upiše novi lot sa rokom u narednoj godini, pa stanje „Pri kraju” | Program pre zamene lota pita; red „Reagensi” nestaje; lekar antitelo vidi sa oznakom „(pri kraju)” i može da ga naruči |
| L12 | Patolog naruči imunohistohemiju sa tim antitelom, tehničar je završi; administrator izveze Evidenciju laboratorije u Excel | U listu „Antitela” je red za to antitelo, sa klonom i lotom iz L11 |
| L13 | Patolog naruči „Imunolab · Spoljna laboratorija”: kalup A3, šalje se kalup(i), tražena analiza EGFR, bez odredišta | Kartica je u „Naručene” sa „Šalje se” i traženom analizom; „Poslato…” traži odredište; posle toga kartica je u „U radu” kao „poslato, čeka se rezultat”, i patolog to vidi u traci |
| L14 | Tehničar: „Rezultat stigao…” sa tekstom rezultata; patolog u nacrtu klikne „U nalaz…” i sačuva | U pregledu izveštaja je odeljak „Rezultati spoljnih laboratorija” sa redom „EGFR – … (kalup A3), rezultat od …: …”, posle odeljaka protokola |
| L15 | Tehničar: „Ispravi rezultat…” i promeni tekst | Na kartici i u traci piše ko je i kada ispravio; red narudžbenice kaže „u nalazu je raniji tekst”; „U nalaz…” zameni raniji tekst ispravljenim |
| L16 | Patolog naruči imunohistohemiju sa 2 antitela, tehničar je završi; patolog otvori slučaj | U pregledu je tabela „Imunohistohemija” sa kalupom, antitelima i klonom, bez rezultata; slučaj ne traži čuvanje dok se ništa ne promeni |
| L17 | Patolog: „Imunohistohemija u nalazu…”, upiše rezultat i „Procenat / intenzitet” samo za jedno antitelo, sačuva, pa Finalizuj | Red u izveštaju glasi npr. „A3  CD3  LN10  pozitivno, 40%”; finalizacija pita „Imunohistohemija: 1 red nema upisan rezultat (…). Finalizovati ipak?” |
| L18 | Posle potpisa tehničar završi još jednu imunohistohemiju istog slučaja; patolog „Imunohistohemija u nalazu…” → „Potpiši kao dodatak…” | Potpisani tekst ostaje isti; ispod njega je dodatak sa tabelom; dugme posle toga nestaje |
| L19 | Administrator: Štampači laboratorija… → Imunolab „Mrežni štampač (IP adresa i port)”, IP adresa štampača, port 9100 → „Probna strana”; zatim isto sa pogrešnom adresom (npr. poslednji broj promenjen); pa Provera i dijagnostika | Probna strana izađe u Imunolabu sa nazivom laboratorije; sa pogrešnom adresom posle najviše 5 s poruka „ne odgovara” ili „odbio vezu”; u Proveri i dijagnostici red „Štampač – Imunolab: mrežni, … dostupan”. Narudžbenica sa „Elektronski i odštampaj” izađe na tom štampaču, a kada je štampač isključen, kartica je ipak na tabli i program nudi drugi štampač ili PDF |

Zabeležiti u dnevnik pilota i: koliko je narudžbenica otišlo samo elektronski, a koliko i na papir; svaku karticu
koju je laboratorija vratila („Vrati u naručene”) ili zatvorila kao „Nije moguće”, sa razlogom.

## 7. Ograničenja

- SQLite u deljenom folderu je predviđen za malo odeljenje (do ~10 istovremenih korisnika). Za više korisnika
  ili više odeljenja potreban je pravi server baze (kasnija faza).
- Bazu ne otvarati drugim programima dok BRPIS radi.
- Nedeljni izvoz čitljivih izveštaja: kod **šifrovane** baze (preporučeno) ide **šifrovan**, u rezervnu kopiju
  (`izvestaji.sifrovano` u .zip-u, vidi gore); nešifrovan je samo ručni izvoz administratora („Izvezi čitljive
  izveštaje…”). Samo kod **nešifrovane** baze nedeljni izvoz (`izvestaji\` u folderu kopija) **nije šifrovan** –
  namerno, da bi izveštaji bili čitljivi i bez programa. Zato folder kopija u svakom slučaju mora imati stroge dozvole
  (tačka 2.5).
- Nalozi, uloge i revizioni trag u BRPIS-u štite **samo rad kroz BRPIS** (tačka 7a).

## 7a. Šta štite nalozi u BRPIS-u, a šta ne (pročitati pre pilota)

Nalozi, uloge (patolog, specijalizant, tehničar, administrator…) i revizioni trag („ko je šta i kada promenio”)
**štite samo rad kroz program BRPIS**. Oni ne štite samu datoteku baze:

- Svaki računar otvara bazu direktno, kao datoteku u deljenom folderu. Ključ za šifrovanje baze čuva se na
  svakom računaru zaštićen **za ceo računar** (Windows DPAPI, nivo računara), ne za jednog korisnika.
- Zato **svako ko može da se prijavi u Windows na računaru sa BRPIS-om** (ili na računaru sa bazom) može da dođe
  do cele baze i bez BRPIS-a: da je pročita i da je izmeni bilo kojim SQLite alatom, mimo naloga i uloga
  u programu.
- Takva izmena **ne ostavlja trag** u revizionom tragu BRPIS-a. Revizioni trag nema potpis ni lanac kontrolnih
  zbirova, pa izmena ili brisanje njegovih redova van programa ne može naknadno da se otkrije.

Zato su **Windows nalozi na tim računarima deo zaštite podataka** i moraju biti ograničeni:

1. Na računare sa BRPIS-om i na računar sa bazom smeju da se prijavljuju **samo zaposleni odeljenja** koji rade
   u BRPIS-u (i IT). Bez zajedničkih naloga, bez naloga za goste, bez naloga studenata i spoljnih saradnika.
2. Svako ima **svoj** Windows nalog sa lozinkom; ekran se zaključava posle kratkog nerada.
3. Korisnici **nisu lokalni administratori**; programe na tim računarima instalira samo IT.
4. Grupa `Sinoptik korisnici` (tačka 2.2) sadrži samo te iste ljude; kada neko ode sa odeljenja, IT ga uklanja
   iz grupe istog dana, a administrator BRPIS-a isključuje njegov nalog u programu.
5. Daljinski pristup (Remote Desktop, programi za pomoć na daljinu) tim računarima samo za IT, po pravilima
   bolnice.

Ovo važi dok baza ostaje datoteka u deljenom folderu. Potpuna zaštita mimo Windows naloga traži pravi server baze
(vidi prvu tačku ograničenja).
