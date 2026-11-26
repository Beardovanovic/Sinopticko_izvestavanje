# Test diktiranja: osnovni Whisper prema modelima doučenim za srpski

Cilj: na pravim makroskopskim opisima, koje čita više patologa, izmeriti koliko greši osnovni Whisper
(large-v3 i large-v3-turbo) u odnosu na modele doučene za srpski.

## Folder testa

```
Test diktiranja\
    Description1.txt ... Description40.txt     tačan tekst opisa (UTF-8)
    Reader1\Audio1.wav ... Audio40.m4a         snimci prvog čitača (wav, mp3, m4a, ogg, flac)
    Reader2\Audio1.mp3 ...                     isti opisi, drugi glas
    ...
```

Opis i snimak se spajaju po broju. Snimci mogu biti i direktno u folderu testa (jedan čitač).

## Pokretanje

- U programu: **Podešavanja → Poređenje modela za diktiranje → Paketni test iz foldera…** (porede se štiklirani
  modeli).
- Bez programa: `Test diktiranja (paketno).bat` u folderu programa (prevucite folder testa), ili
  `python\python.exe -m sinoptik.dictation_batch "D:\Test diktiranja" --modeli whisper-large-v3,whisper-large-v3-sr`.
  `--samo-provera` samo proverava imena fajlova.

Modeli se učitavaju jedan po jedan. Na procesoru (bez grafičke kartice) large-v3 prepisuje otprilike
1 do 2 puta sporije od trajanja snimka, pa 40 opisa × 5 čitača × 4 modela traje i više od jednog dana;
pustite ga preko noći. Gotovi prepisi se pišu u `prepisi.jsonl` i test se posle prekida nastavlja gde je stao.

## Rezultat

`rezultati_diktiranja_<datum>.xlsx` u folderu testa: Sažetak (po modelu), Po čitaču, Po opisu, Snimci (svaki
prepis sa greškama), Kritične greške, Težine i Upozorenja (npr. snimak bez teksta).

- **WER**: pogrešne, izostavljene i višak reči / broj reči tačnog teksta.
- **CER**: isto, po slovima.
- **Ponderisano**: svaka reč tačnog teksta ima težinu; greška = zbir težina pogrešnih reči / zbir svih težina.
  - 5: brojevi i mere (cm, mm, g, %, x), oznake kaseta (A1), negacije (ne, nije, nisu, nema, bez, negativan),
    strana i položaj (levo, desno, proksimalni, distalni, gornji, donji, medijalni, lateralni, cirkumferentni, ...)
  - 3: stručne reči (rečnik za diktiranje i reči za kolon: karcinom, mezokolon, resekciona margina, limfni čvor, ...)
  - 1: ostale reči; 0,5: male reči (i, u, na, je, se, ...)
- **Kritične greške**: pogrešan ili izgubljen broj ili mera, izgubljena ili dodata negacija, pogrešna strana.

Pre poređenja oba teksta se svode na isti oblik: ćirilica u latinicu, mala slova, bez interpunkcije,
„tri koma pet” = 3,5, „centimetara” = cm, „A jedan” = A1. Ijekavski oblici (lijevo) se računaju kao greška,
jer bi ih patolog morao ispraviti.

## Modeli

`Preuzmi modele za poredjenje.bat` preuzima sve kandidate. Dva najnovija (whisper-large-v3-sr-cmb i hrvatski
whisper-large-v3-turbo-hr) objavljena su samo u formatu transformers i pretvaraju se pri preuzimanju; za to su
jednom potrebni paketi `transformers` i `torch` (uputstvo ispiše preuzimanje). Nezavisno istraživanje
(VarDial 2026) nije našlo da doučeni srpski modeli pobeđuju osnovni large-v3, pa je moguće da osnovni ostane
najbolji; ovaj test to proverava na patološkim opisima.

## Uputstvo za snimanje makroskopskih opisa (test diktiranja)

Hvala što pomažete. Snimci služe samo za poređenje programa za prepoznavanje govora; ništa se ne šalje na internet.

### Šta snimate
- Svaki opis je jedan poseban snimak. Opis broj 1 (Description1) snimate kao **Audio1**, opis 2 kao **Audio2** i tako redom.
- Pročitajte ceo opis od početka do kraja. Ako pogrešite, ponovite **celu rečenicu**, ne samo reč; još bolje, snimite taj opis ponovo.
- Ne preskačite i ne menjate reči. Ako je u tekstu greška, pročitajte je kako piše i javite Bojanu.

### Kako čitate
- **Normalnim tempom diktiranja**, kao kad diktirate pravi opis. Ne usporavajte veštački i ne naglašavajte slogove.
- Brojeve čitajte kako ih inače izgovarate: „tri koma pet puta dva centimetra”, „kaseta A1”.
- **Interpunkciju ne izgovarajte** (ne govorite „zarez”, „tačka”). Kratka pauza na kraju rečenice je dovoljna.
- Ako uz opis postoji „novi red” u pravom radu, ovde ga ne izgovarajte.

### Gde i čime
- Tiha prostorija, zatvorena vrata, bez razgovora, telefona i ventilatora u blizini.
- Mikrofon (ili telefon) oko 15 do 30 cm od usta, uvek na istoj udaljenosti. Slušalice sa mikrofonom su najbolje.
- Telefon: aplikacija za diktafon je dovoljna. Isključite „poboljšanje zvuka” ili „uklanjanje šuma” ako postoji.
- Format: **WAV** je najbolji; **MP3 ili M4A** su takođe u redu. Mono, 16 kHz ili više.
- Sačekajte 1 sekundu tišine pre prvog i posle poslednjeg izgovorenog slova.

### Imena fajlova
- `Audio1.wav`, `Audio2.wav`, ... (ili `.mp3`, `.m4a`), broj mora odgovarati broju opisa.
- Sve snimke jednog čitača stavite u jedan folder; Bojan ih raspoređuje u `Reader1`, `Reader2`, ...
- Na kraju javite koji uređaj ste koristili (npr. „telefon Samsung, diktafon”, „slušalice USB”).
