# Biblioteka fraza

Fraza je kratak tekst sa nazivom koji se jednim klikom umeće u **Makroskopski opis** ili **Mikroskopski opis**
(ista polja u kojima radi „✎ Predlog…”, i u svakom polju raspona brojeva).

## Tri vrste fraza

| Vrsta | Ko je vidi | Ko je pravi |
|---|---|---|
| **Moje** | samo autor | patolog, lekar na specijalizaciji (i administrator) |
| **Grupa organa** | svi, u protokolima jedne grupe organa (npr. „debelo crevo i rektum”) | administrator odobrava |
| **Odeljenje** | svi, u svim protokolima | administrator odobrava |

Fraza može da važi samo za jedno polje i/ili samo za jedan protokol; bez toga važi za oba polja i za sve protokole
svoje vrste. Grupe organa su iste kao kod provere organa na fotografijama (`sinoptik/data/organ_groups.json`);
biopsije i citologija dobijaju grupu iz `sinoptik/data/fraze_grupe.json`. Protokoli iz grupe „ostalo” nemaju frazu
grupe organa (samo Moje i Odeljenje).

## Umetanje

„✎ Predlog…” pored polja → kartica **Fraze**: Moje / Grupa organa / Odeljenje, sa pretragom (naziv ili tekst, bez
obzira na velika slova i kvačice). Dvoklik ili **„Umetni na mesto kursora”** umeće frazu tamo gde je kursor u polju;
postojeći tekst ostaje (ništa se ne briše ni ne zamenjuje). Tehničar vidi zajedničke fraze, ali ne čuva svoje.

## Čuvanje i predlaganje

- Desni klik u polju → **„Sačuvaj kao frazu…”** (označeni tekst, a bez oznake ceo tekst polja), ili na kartici
  Fraze **„Nova fraza…”**.
- U prozoru: naziv, tekst, polje, „Samo u protokolu …”, i **Deljenje**: Samo za mene / Predloži za grupu organa /
  Predloži za odeljenje.
- Fraza ne sme da sadrži podatke o pacijentu (ime, matični broj, broj protokola, datume). Program upozorava kad
  tekst liči na broj protokola, datum ili dug broj, ali ne zabranjuje; zajedničku frazu pre objave pregleda
  administrator.
- Svoje fraze autor menja, briše i predlaže na kartici Fraze (Izmeni…, Obriši, Predloži ▾). Stanje se vidi u koloni
  „Stanje”: predloženo, odbijeno.

## Administrator: Podešavanja → „Biblioteka fraza…”

- **Predlozi**: Odobri (fraza postaje zajednička, autor ostaje upisan), Izmeni i odobri…, Odbij (fraza ostaje
  autoru kao njegova, sa oznakom „odbijeno”).
- **Zajedničke fraze**: Nova…, Izmeni…, Povuci / Vrati (povučena fraza se ne briše, samo se ne nudi), ▲ ▼
  redosled u grupi, „Prikaži povučene”.
- **Izvoz u Excel / Uvoz iz Excela**: kolone ID, Opseg, Grupa organa, Protokol, Polje, Naziv, Tekst, Redosled,
  Povučena. Red sa ID-jem postojeće zajedničke fraze je menja; red bez ID-ja dodaje novu. Neispravni redovi se
  preskaču i navode posle uvoza.
- Prozor se sam osvežava kada neko na drugom računaru predloži frazu (živo osvežavanje, oblast „phrases”).

## Tehnički

Tabela `phrases` u zajedničkoj bazi (pravi se sama, bez promene šeme). Logika: `sinoptik/phrases.py`, prozori:
`sinoptik/ui/phrases.py`, kartica u `sinoptik/ui/wording.py`.
