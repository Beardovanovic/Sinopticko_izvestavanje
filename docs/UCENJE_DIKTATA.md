# Učenje diktata – model koji uči vaš glas (v0.51) i model odeljenja (v0.59)

Diktiranje (Whisper large-v3, bez interneta) do sada je uvek radilo istim modelom. Od v0.51 BRPIS čuva
diktate i iz njih uči **posebno za svakog korisnika**: diktati jednog patologa uče samo njegov lični model.
Diktira se na običnim računarima, a uči na jednom jačem računaru u bolnici; naučeno se samo vraća na
računare za diktiranje. Od v0.59 postoji i **model odeljenja**: jedan zajednički model obučen na ispravljenim
diktatima svih korisnika, kojim novi korisnik (npr. novi specijalizant) diktira od prvog dana.

## Koji model diktira (v0.59)

Pri prijavi program bira model za konačni prolaz (brzi prikaz uživo ostaje na osnovnom turbo modelu):

1. **lični model**, ako postoji i na test skupu tog korisnika pravi manje grešaka od modela odeljenja
   (poređenje iz poslednje obuke, sa tim istim verzijama oba modela);
2. inače **model odeljenja**, ako postoji i administrator ga nije isključio;
3. inače **osnovni Whisper** (large-v3).

Novi korisnik nema ni lični model ni test skup, pa diktira modelom odeljenja. Lični model i dalje uči **samo** iz
diktata svog korisnika, na osnovnom modelu (ne nadovezuje se na model odeljenja), pa izbor uvek uzima boljeg od
ta dva za tog korisnika.

## Za korisnika

- **🎤 Diktiraj** radi kao i ranije. Prvi put se pojavi obaveštenje da se diktati čuvaju za učenje.
- **▶ Reprodukuj** (desno od Diktiraj) pušta poslednji diktat ovog polja; i kada se slučaj ponovo otvori,
  pušta poslednji sačuvan snimak tog slučaja. Ponovni klik (⏹ Zaustavi) prekida.
- **🎓 Treniraj…** otvara prozor **Treniraj naš model (prekucaj tačan diktat)**: vaši snimci (prvo oni iz
  vašeg test skupa 🧪), dugme **▶ Reprodukuj** i tekst koji ispravite tako da bude *tačno* ono što ste
  izgovorili. **Sačuvaj tačan tekst** prelazi na sledeći. Takvi tekstovi najviše uče model.
- Od prvog dana, i bez obuke, program uči iz vaših potpisanih tekstova:
  - **stručne reči** koje potpisujete (i one koje Whisper najčešće promaši) idu u Whisperov početni tekst;
  - **ispravke**: reč koju Whisper kod vas uporno piše pogrešno (bar 3 puta, u bar 80% slučajeva istu
    ispravku) program sam ispravlja posle prepisa. Administrator može svaku ispravku da isključi.
    Program nikada ne uči niti primenjuje ispravku reči strane i položaja (levi/desni, gornji/donji,
    prednji/zadnji…), negacije i potvrde (nije/jeste, ne/da, bez/sa, negativan/pozitivan…), broja, jedinice
    mere ni gradusa i stadijuma; ranije naučene takve ispravke se ne primenjuju. Posle diktata dugme
    **✎ Ispravke (n)** pored „Diktiraj” pokazuje koje su reči zamenjene i svaku može da vrati na ono što je
    Whisper napisao.
- Kad stigne vaš novi model (posle obuke), preuzima se sam pri prijavi; u statusnoj traci piše
  „Diktiranje: lični model vN”. Brzi prikaz teksta uživo ostaje na osnovnom turbo modelu, tačniji konačni
  prolaz koristi vaš model.

## Šta se čuva i gde

| Šta | Gde | Koliko dugo |
|---|---|---|
| Snimak, FLAC 16 kHz mono, šifrovan (AES-GCM, ključ izveden iz ključa baze) | `<folder baze>\diktati\` (podešava se), nasumično ime fajla, bez broja slučaja i pacijenta | do obuke koja ga je iskoristila, zatim se briše; snimak koji se ne iskoristi za obuku briše se posle 30 dana |
| Snimci test skupa (sa tačnim ili potpisanim tekstom) | isto | stalno, do 20 h po korisniku |
| Whisperov tekst, delovi sa vremenima, potpisan tekst, tačan tekst | šifrovana baza (`dictation_clips`) | stalno (bez glasa) |
| Lični modeli | `<folder baze>\diktat_modeli\<korisnik>\vNNNN\` | trenutna i prethodna verzija |
| Model odeljenja (v0.59) | `<folder baze>\diktat_modeli\@odeljenje\vNNNN\` | trenutna i prethodna verzija |

Veza snimka sa korisnikom i slučajem postoji samo u šifrovanoj bazi. Snimak slučaja koji nikada nije
sačuvan briše se odmah. Snimak koji za 30 dana nije iskorišćen za obuku (slučaj nije potpisan ili je obrisan,
tekst nije odgovarao nijednom polju, obuka nije pokrenuta) briše se pri sledećoj prijavi na bilo kom računaru
ili na kraju obuke; snimci test skupa ostaju. Snimak se označi kao obrisan tek kad fajla zaista više nema.
Jedan diktat traje najviše 10 minuta; tada se završava sam, a tekst se prepisuje kao i inače. Kad server nije dostupan, snimak sačeka na računaru
(`%LOCALAPPDATA%\Sinoptik\diktati_na_cekanju`) i prebaci se pri sledećoj prijavi.

**Zauzeće (mereno 27.11.2026, FLAC 16 kHz mono 16 bit):** čist govor 60 MB po satu, sa šumom sobe i mikrofona
78–85 MB po satu; računajte **~80 MB po satu**. Pri 4–8 h diktata dnevno, 5 dana nedeljno, između dve obuke
na 14 dana čeka 40–80 h = **3,2–6,4 GB**. Pun test skup (20 h) je oko **1,6 GB po korisniku**. Lični model
(CTranslate2, int8) je oko **1,6 GB po verziji**; server čuva dve verzije (≈3,2 GB po korisniku), računar za
diktiranje kopiju za korisnike koji se na njemu prijavljuju.

## Test skup i bezbednost

- Svaki snimak sa tekstom (potpisan ili prekucan) jednom i zauvek ide u **test** ili u **obuku**: prvih 15 minuta
  u test, zatim svaki peti minut potpisanog teksta (samo snimci koji se dobro poklapaju sa potpisanim tekstom) i
  svaki drugi minut prekucanog teksta, do 20 h po korisniku. Test skup se nikada ne koristi za obuku i ne briše se.
- Novi model zamenjuje stari **samo ako na test skupu tog korisnika pravi manje grešaka** (težinska stopa grešaka
  iz „Poređenja modela za diktiranje”: brojevi, mere, negacije i strana se računaju 5×). Inače ostaje stari.
- Prethodna verzija se čuva: **Vrati prethodni model** (jedan korak).
- Novi korisnik diktira modelom odeljenja (ako postoji; inače osnovnim modelom) dok njegov lični model ne bude
  bolji. Za ličnu obuku je potrebno bar 10 minuta test snimaka; diktati korisnika sa manje test snimaka ipak ulaze
  u obuku modela odeljenja.
- Iz običnog diktata obuka koristi samo delove koji se sa potpisanim tekstom poklapaju bar 65%; sa
  prekucanim tekstom koristi ceo snimak.

## Model odeljenja (v0.59)

- **Obuka**: u istom zadatku „Obuka diktata”, pre ličnih modela. Isti način kao lični (LoRA na osnovnom modelu
  whisper-large-v3, nastavlja prethodni adapter odeljenja), ali na snimcima za obuku svih korisnika zajedno.
  Test snimci se ne koriste ni za jednu obuku.
- **Granica po korisniku** (da jedan korisnik koji mnogo diktira ne preovlada): po obuci svako daje najviše
  max(2 h, medijana sati korisnika), a ukupno najviše `[obuka] odeljenje_sati` (40 h; kad je više, svako dobija
  jednak deo, a ko ima manje daje sve). Prvo idu prekucani diktati, zatim slučajan izbor. Snimci koji ne stanu
  računaju se kao viđeni (ne čekaju sledeću obuku).
- **Merenje i usvajanje**: na prvih `[obuka] odeljenje_test_sati` (1 h) test skupa svakog korisnika sa bar 10 minuta
  testa; novi model se usvaja samo ako je prosečna težinska greška po korisniku manja od prethodnog modela
  odeljenja (prvi: od osnovnog). Zatim se na istim snimcima mere osnovni model, model odeljenja i lični model
  svakog korisnika; rezultat vidi administrator i po njemu se bira model pri prijavi.
- **Brisanje**: snimak za obuku se briše tek kad su ga iskoristile obe obuke (lična i odeljenja). Kad je model
  odeljenja isključen, briše se posle lične obuke, kao u v0.51. Obuka jednog korisnika (`--korisnik`) ne obučava
  model odeljenja, pa njeni snimci čekaju sledeću punu obuku.

## Za administratora (Podešavanja → Učenje diktata…)

- **Čuvaj diktate za učenje** (uključeno/isključeno za sve).
- **Obuka**: svaki dan, jednom nedeljno, **na 14 dana** (podrazumevano) ili jednom mesečno.
- **Obuči model diktata**: zahtev za obuku odmah; računar za obuku ga izvršava pri sledećoj proveri.
- Folderi za snimke i modele (podrazumevano pored baze).
- Tabela po korisniku: koliko čeka (h), koliko je spremno, nepotpisano, test, prekucano, MB na serveru,
  trenutni model i poslednja obuka. Kad obuka kasni (interval + 2 dana) a snimci čekaju, administrator pri
  prijavi dobije upozorenje sa brojem sati i MB.
- **Ispravke…**, **Vrati prethodni model**, **Izvezi model…** (jedan fajl `.sinoptik-model` za USB) i
  **Uvezi model na ovaj računar…** (za računar koji ne vidi folder modela; paket se proverava kontrolnim zbirom).
- **Dnevnik obuke**: svaka obuka po korisniku – sati obuke i testa, greška pre i posle, ishod (i „Model
  odeljenja”).
- **Model odeljenja**: uključeno/isključeno (isključen se ne obučava i ne koristi), važeća verzija, tabela po
  korisniku (greška osnovnog, modela odeljenja i ličnog modela, i koji model korisnik koristi), **Vrati prethodni
  model odeljenja** i **Izvezi model odeljenja…** (USB; uvoz istim dugmetom „Uvezi model na ovaj računar…”).

## Računar za obuku (jači računar u bolnici)

Obuka radi bez prozora programa, kao zakazani zadatak, i bez interneta. Grafička kartica nije unapred poznata:
pri svakoj obuci program izmeri slobodnu memoriju kartice i izabere način (≥12 GB: puna preciznost; 7–12 GB:
manje memorije, sporije; <7 GB: 8-bitni model ako je `bitsandbytes` instaliran; bez kartice: procesor, vrlo
sporo). Ako memorije ipak nestane, sam spusti jedan nivo.

1. Na tom računaru raspakujte običnu prenosivu verziju i podesite bazu (Podešavanja → Baza podataka, kod za
   oporavak), kao na svakom računaru.
2. Jednom, sa internetom: **`Pripremi racunar za obuku diktata.bat`** – instalira torch, transformers, peft,
   accelerate (i bitsandbytes ako može) samo na tom računaru i preuzima osnovni model
   `openai/whisper-large-v3` (~3 GB) u `modeli\_obuka\`. Bez NVIDIA kartice: `... --cpu`.
3. Jednom, kao administrator: **`Zakazi obuku diktata.bat`** – zadatak „Sinoptik\Obuka diktata” svaki dan u
   22:00 proveri da li je obuka na redu (interval ili dugme **Obuči model diktata**) i tada obučava. Ako nalog
   SYSTEM tog računara ne vidi deljeni folder baze: `Zakazi obuku diktata.bat DOMEN\korisnik`.
4. Ručno: **`Obuka diktata.bat`**; provera bez obuke: `Obuka diktata.bat --suvo`; jedan korisnik:
   `--korisnik ime`. Dnevnik: `%PROGRAMDATA%\Sinoptik\obuka_diktata.log` i tabela u Učenju diktata.

Po korisniku, jedna obuka: stari model (osnovni + prethodni LoRA adapter) prepiše test skup; LoRA obuka nastavlja
prethodni adapter na novim snimcima; novi model prepiše isti test skup; usvaja se samo ako je bolji – tada se
spaja sa osnovnim modelom, pretvara u CTranslate2 (int8) i upisuje kao nova verzija paketa. Posle završene obuke
(usvojen ili zadržan stari) brišu se snimci koje je koristila i snimci iz kojih nije mogla ništa da upotrebi
(potpisan tekst se ne poklapa sa izgovorenim); test snimci ostaju. Obuka koja se prekine greškom ne briše ništa.

Podešavanja u `sinoptik.ini`, odeljak `[obuka]` (nije obavezno): `osnova` (folder osnovnog modela; mora biti isti
model kojim se diktira, podrazumevano whisper-large-v3), `lora_r` (32), `epohe` (2), `lr` (0.0001), `batch`,
`test_sati` (0 = ceo test skup), `rad` (radni folder, ~3 GB), `odeljenje_sati` (40), `odeljenje_test_sati` (1).

**Šta još nije isprobano:** prava obuka (lična i modela odeljenja, uključujući merenje sačuvanih adaptera i
osnovnog modela bez adaptera) nije pokrenuta (nema grafičke kartice ni torch-a u razvojnom okruženju);
nepoznato je koliko traje i koliko memorije zaista treba na bolničkom računaru i koliko se greške smanjuju.
Logika obuke (izbor snimaka, test, usvajanje, brisanje, paketi) proverena je testovima sa zamenskim modelom.
