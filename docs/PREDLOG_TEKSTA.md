# Predlog teksta iz potpisanih izveštaja (v0.50)

Sinoptik uči iz izveštaja koje je patolog potpisao i predlaže **Makroskopski opis**, a na netumorskim
šablonima i **Mikroskopski opis**, rečima koje taj patolog obično koristi. Podaci iz protokola (dimenzije,
masa, dužina, broj fragmenata, broj kaseta) upisuju se sami. Sve radi bez interneta, u bolničkoj mreži.

## Kako se koristi

1. Pored polja **Opis** u Makroskopskom opisu (i pored **Mikroskopski opis** na netumorskim šablonima) kliknite
   **✎ Predlog…**.
2. Izaberite **stil**: *Moj stil* (tekstovi koje ste vi potpisali) ili *Odeljenje* (svi patolozi), i **period**:
   poslednjih 6, 12 ili 24 meseca.
3. Kartica **Predlog** pokazuje najtipičniji vaš tekst za isti protokol i isti (ili najsličniji) nalaz, sa
   podacima ovog slučaja. *Sledeći ▶* nudi drugi tekst.
4. Kartica **Najčešće formulacije** pokazuje rečenice sa brojem tekstova u kojima su korišćene u poslednjih 6, 12
   i 24 meseca. Dvoklik dodaje rečenicu u predlog.
5. **Zameni tekst** ili **Dodaj na kraj** upisuje predlog u polje. Tekst se dalje menja kao i svaki drugi.

Podatak koji program ne zna ostaje označen kao **[___ …]** (npr. veličina tumora, šifra kasete). Izveštaj se
ne može potpisati dok takva oznaka postoji: upišite podatak ili obrišite oznaku.

Upozorenje „Proverite stranu” se javlja ako predlog pominje levu stranu, a preparat je desni (ili obrnuto).
Reči „levi/desni” se ne menjaju same, jer često označavaju marginu, a ne stranu preparata.

## Čiji stil

- Potpisan tekst uvek se računa kao stil **patologa koji je potpisao** izveštaj, ma ko ga je otkucao.
- Patolog (i administrator) dobija svoj stil.
- Lekar na specijalizaciji i laboratorijski tehničar dobijaju stil **patologa kome je slučaj dodeljen**.
  Slučaj bez patologa („nedodeljen”) dobija stil odeljenja.

## Šta se pamti (bez podataka o pacijentu)

Pre nego što se tekst sačuva za učenje, svaki broj, mera, broj slučaja, datum i šifra kasete zamenjuju se
oznakom. Zato nijedan podatak jednog pacijenta ne može da pređe u izveštaj drugog. Pamti se:

- jedan tekst po potpisanom slučaju i polju. Ponovno potpisivanje (izmena izveštaja) zamenjuje stari tekst.
  Ex tempore slučaj i povezani redovni slučaj imaju zajednički makroskopski opis, pa se on računa jednom;
- svaki prihvaćeni predlog i tekst koji je na kraju potpisan (oba bez brojeva). To su podaci za kasnije učenje
  sopstvenog modela odeljenja (treća faza, kada bude nekoliko stotina izveštaja po patologu).

Obrisan slučaj se briše i iz učenja.

## Administrator (Podešavanja → Predlog teksta)

Sve osim samog predloga podešava samo administrator. Program to proverava i kada je dugme skriveno.

- **Obnovi učenje iz potpisanih izveštaja**: sve se ponovo nauči iz potpisanih slučajeva. Pri prelasku na ovu
  verziju (šema 13) to se radi samo jednom.
- **Uvezi MKB-10 listu (srpski)**: CSV sa šiframa i nazivima, npr. sa portala otvorenih podataka
  (data.gov.rs, „Međunarodna klasifikacija bolesti MKB-10”), preuzet na računaru sa internetom. Nazivi ulaze u
  rečnik stručnih termina koji dobija jezički model.
- **Lokalni jezički model** („Prepiši mojim stilom”): *Isključeno*, *Na ovom računaru* ili *Na računaru u
  bolnici* (adresa, npr. `http://192.168.1.50:8080`). Prihvata se samo adresa u bolničkoj mreži. Program nikada
  ne koristi proxy za vezu sa modelom.

## Prepiši mojim stilom (lokalni model, nije obavezno)

Kada administrator uključi model, svaki korisnik vidi dugme **✨ Prepiši mojim stilom** u prozoru predloga.
Model prepisuje predlog slobodnije, po uzoru na vaše ranije tekstove:

- model vidi samo tekst bez brojeva; podatke vidi kao {A}, {B} … i mora svaki da zadrži tačno jednom;
- model ne sme da napiše brojku ni ćirilicu (gramatika modela to sprečava i odgovor se ponovo proverava),
  a podatke upisuje program iz protokola;
- odgovor koji prekrši pravilo se ne prikazuje; ostaje predlog iz statistike;
- reči u ijekavici se označavaju („Proverite ekavicu”).

Tri nivoa jezika: opšti srpski daje osnovni model, medicinski srpski rečnik (MKB-10 nazivi i izabrani
odgovori protokola), a stil patologa njegovi potpisani tekstovi.

### Na ovom računaru

`Preuzmi model za predlog teksta.bat` (jednom, potreban je internet, ~5 GB) preuzima u `modeli\predlog\`:

- llama.cpp za Windows (procesor, `llama-server.exe` sa DLL datotekama);
- model **Gemma 4 E4B-it** (Apache 2.0, ~4,5 GB, kvantizacija Q4).

Drugi model: `--repo <Hugging Face GGUF repozitorijum>` (npr. Qwen3.5-4B). Folder `modeli\predlog` se može
kopirati na druge računare. Na običnom računaru prepis traje desetine sekundi.

### Na jačem računaru u bolnici

Kopirajte `modeli\predlog` na taj računar i pokrenite:

```
llama-server.exe -m <model>.gguf --host 0.0.0.0 --port 8080 -c 4096 -ngl 99
```

(`-ngl 99` stavlja model na grafičku karticu; za NVIDIA karticu preuzmite CUDA izdanje llama.cpp.) Zatim
administrator upiše adresu tog računara u Podešavanja → Predlog teksta i klikne **Proveri vezu sa modelom**.
Sa 64 GB memorije taj računar može da pokreće i modele od 7–9B parametara (npr. Qwen3.5-9B). Veličinu modela
koji se može **učiti** (treća faza) ograničava memorija grafičke kartice, a ne RAM.

Antivirus ponekad pogrešno prijavi llama.cpp; IT služba treba da dozvoli folder `modeli\predlog`.
