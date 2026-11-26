# Otkrivanje veze sa BIRPIS-om

Alat koji pomaže da se sazna kako su LIS i apotekarski sistem povezani sa BIRPIS-om, da bi se Sinoptik povezao na isti način.
Samostalan je, nije deo aplikacije Sinoptik i ne menja njenu bazu.

**Pokreće ga bolnička IT služba, ili neko uz IT službu, na računaru koji IT odredi**, u okviru odobrenja IT službe i Etičkog odbora.
Izveštaj pre nego što napusti bolnicu pregledaju IT služba i odgovorni lekar.

## Šta radi

**Samo čita.** Ništa ne menja na računaru, ništa ne instalira, ne snima mrežni saobraćaj i ne otvara nikakvu mrežnu vezu.
Potreban je samo Windows PowerShell 5.1 (postoji na svakom Windows 10/11 i Windows Server 2016 i novijim).

**Deo 1: podešavanja na ovom računaru**
- veze i portovi: koji program sluša na kom portu i sa kojom adresom i portom je povezan (tako se vidi veza LIS -> BIRPIS);
- servisi, instalirani programi i procesi čiji naziv ili putanja sadrže ključne reči iz `kljucne_reci.txt` (BIRPIS, SRC, HL7, MLLP, LIS ...; dopišite proizvođače LIS-a i apoteke);
- smer svake veze: da li ovaj računar sluša (drugi se povezuje na njega) ili sam otvara vezu;
- `hosts` fajl, ODBC izvori podataka (veza preko baze), mapirani diskovi i deljeni folderi, zakazani zadaci van `\Microsoft\` (često prenose fajlove);
- fajlovi podešavanja (`.ini .xml .config .json .properties .conf .cfg .yaml`) u folderima koje navedete i u folderima pronađenih programa:
  izdvajaju se samo ključevi koji se tiču veze (host, server, port, HL7, MLLP, URL, endpoint, folderi i putanje za fajlove, baza, test/produkcija, potvrde, ponavljanje, vreme čekanja, kodiranje ...).
  **Lozinke, tokeni, ključevi i korisnička imena iz connection string-a se uvek zamenjuju sa `<sakriveno>`.**

**Deo 2: struktura HL7 poruka (samo iz fajlova)**
- ulaz je folder sa HL7 porukama ili logovima interfejsa koji pokaže IT (podfolderi se pregledaju), ili snimak mrežnog saobraćaja (`.pcap`/`.pcapng`) koji je IT sam napravio;
- izlaz je samo **struktura**: vrste poruka i broj, HL7 verzija, aplikacije i ustanove pošiljaoca i primaoca (MSH-3 do MSH-6), segmenti po vrsti poruke,
  koja polja i komponente su popunjeni i koliko često, dužine i vrste vrednosti, kodovi (OBR-4, OBX-3, jedinice, statusi ...), potvrde (ACK),
  kodiranje teksta i skup znakova, MLLP okviri, adrese i portovi iz snimka.
- veličina poruka po vrsti i broj poruka po podfolderu (npr. `ulaz`, `izlaz`, `greske`), što pokazuje prenos preko foldera.

Na početku `izvestaj.txt` je odeljak **Odgovori na pitanja iz plana**: HL7 verzija, vrste poruka, način prenosa (MLLP, fajlovi, web servis, baza), adresa i port i ko otvara vezu, test okruženje, potvrde, skup znakova, identifikatori pacijenta, naloga i posete, šifarnici i da li se šalje PDF. Organizaciona pitanja (specifikacija, odobrenja, cena) se ne mogu saznati skriptom.

## Zaštita podataka o pacijentima

Maskiranje je **uvek uključeno i ne može se isključiti**.
- Sve vrednosti u PID, PD1, NK1, PV1 (osim klase pacijenta), GT1, IN1, MRG, NTE i ostalim segmentima, kao i slobodan tekst u OBX,
  datumi, brojevi naloga i poruka zamenjuju se **oblikom**: `<9:13>` = 13 cifara, `<A:24>` = tekst od 24 znaka, `<X:8>` = mešovito, `<broj:4>` = broj.
- Zadržavaju se samo kodovi i nazivi sistema (npr. vrsta poruke, OBX-3, OBR-4, kodirane OBX vrednosti, ko izdaje broj pacijenta i vrsta broja, npr. `^^^BOLNICA^MR`).
- Sadržaj PDF-a u porukama (OBX tipa ED) se ne prepisuje, samo podatak da je PDF poslat.
- Nazivi ulaznih fajlova se ne upisuju u izveštaj (mogu da sadrže ime pacijenta). Ništa se ne kopira iz ulaznog foldera.
- Završna provera: reči iz imena i identifikatora pacijenata (pamte se samo u memoriji dok alat radi) uklanjaju se iz izveštaja ako bi se negde pojavile.
- Izveštaj se ne može upisati u ulazni folder.

## Pokretanje

1. Kopirati ceo folder `birpis-otkrivanje` na računar koji je IT odredio (npr. server interfejsa LIS-a ili računar sa LIS klijentom).
2. Dvoklik na **`Pokreni_otkrivanje.bat`** i odgovoriti na pitanja (deo 1, 2 ili oba; folderi; snimak).
   Za potpun spisak procesa i veza pokrenuti kao administrator (desni klik > Run as administrator).
3. Izveštaj je u novom folderu `izvestaj_<datum>_<vreme>` pored alata:
   - `izvestaj.txt` – pregled na srpskom;
   - `izvestaj.json` – isto, mašinski čitljivo, za izradu veze u Sinoptiku;
   - `uzorci_maskirani.txt` – najviše dve maskirane poruke po vrsti.
4. Pregledati izveštaj sa IT službom pre slanja van bolnice.

Bez pitanja (npr. iz komandne linije):

```
powershell -NoProfile -ExecutionPolicy Bypass -File Pokreni.ps1 -Deo 3 -KonfigFolderi "C:\Program Files\LIS" -PorukeFolderi "D:\LIS\hl7log" -BezPitanja
```

Parametri: `-Deo 1|2|3`, `-KonfigFolderi`, `-PorukeFolderi`, `-Snimci`, `-Izlaz`, `-KljucneReci`, `-BezFolderaPrograma` (ne pregledati foldere pronađenih programa), `-BezPitanja`.

Ako politika računara ne dozvoljava pokretanje skripti ni sa `-ExecutionPolicy Bypass`, IT može privremeno da dozvoli pokretanje za ovaj folder.

## Kako IT može da napravi snimak saobraćaja (ako nema logova)

Alat sam ne snima saobraćaj. Ako IT odluči da snimi, može ugrađenim alatom **pktmon** (Windows 10 2004+ / Windows Server 2022), kao administrator,
na serveru interfejsa, uz filter na port veze sa BIRPIS-om (u primeru 2575, pravi port se vidi u delu 1):

```
pktmon filter add BIRPIS -t TCP -p 2575
pktmon start --capture --pkt-size 0 --file-name C:\snimak\birpis.etl
   ... sačekati da prođe nekoliko poruka (npr. 15 minuta) ...
pktmon stop
pktmon etl2pcap C:\snimak\birpis.etl --out C:\snimak\birpis.pcapng
pktmon filter remove
```

Zatim u alatu, deo 2, navesti `C:\snimak\birpis.pcapng`. Snimak sadrži prave podatke o pacijentima: čuva ga IT i briše posle analize.
Može i Wireshark, ako ga IT koristi (sačuvati kao .pcapng). Šifrovan saobraćaj (TLS) se ne može pročitati iz snimka; tada su potrebni logovi interfejsa.

## Testovi

```
powershell -NoProfile -ExecutionPolicy Bypass -File tools\birpis-otkrivanje\testovi.ps1
```

Pokreću se i u Windows CI-ju (Windows PowerShell 5.1).
