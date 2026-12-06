# Program za instalaciju (.exe) za završenu verziju

Samo kada Bojan kaže da je neka verzija **završena**, u njen GitHub Release se, pored zip-a, dodaje
`BRPIS-<verzija>-setup-win64.exe`. Obične verzije imaju samo zip, kao i do sada.

## Kako se pravi

GitHub → Actions → **Windows .exe** → *Run workflow* → u polje **verzija** upisati npr. `0.122.0` (grana `main`).
Iz cloud-a:

```
gh api -X POST repos/Beardovanovic/Sinopticko_izvestavanje/actions/workflows/exe.yml/dispatches \
  -f ref=main -f 'inputs[verzija]=0.122.0'
```

Tok (`.github/workflows/exe.yml`, ~10–15 min):
1. proverava da Release `v<verzija>` postoji i da već ima `Sinoptik-<verzija>-portable-win64.zip`;
2. preuzima taj zip i od njega pravi `.exe` (Inno Setup, `tools/exe/brpis.iss`) – isti fajlovi kao u zip-u,
   bez Whisper modela, ništa se ne pravi ponovo;
3. na runner-u: tiha instalacija, provera instalirane verzije njenim Python-om (`smoke_test.py` te verzije),
   nadogradnja preko istog foldera (podaci korisnika ostaju, stari delovi programa nestaju), odbijanje tuđeg
   foldera, deinstalacija (ostaju podaci korisnika i sve van foldera programa);
4. tek kada sve prođe, `.exe` se dodaje u Release `v<verzija>`.

PR koji menja `exe.yml` ili `tools/exe/` pravi istu probu od najnovijeg Release-a, ali **ništa ne otprema**.

## Šta radi na računaru

- Ne traži administratorska prava (instalira za korisnika); administrator može izabrati „za sve korisnike”.
- Podrazumevani folder `C:\BRPIS`; sledeći put nudi folder iz prošle instalacije. Može se izabrati i stari folder
  programa (npr. `Desktop\Sinoptik`): menjaju se samo `python\`, `sinoptik\`, `protocols\`, `licence\`,
  `tesseract\` i fajlovi iz zip-a, a **ostaju** `modeli\`, `sinoptik.ini`, `diktiranje_recnik.txt`,
  `diktiranje_uzorci\` i `verzije\`. Tada ništa ne treba ručno prenositi, a zakazani zadaci (server_task.bat,
  obuka diktata, indeksiranje) zadržavaju putanju.
- Folder koji nije prazan, a nije folder programa (nema `main.py`), odbija se.
- Prečica **BRPIS** na Desktop-u i u Start meniju (isto što i `Sinoptik.bat`).
- Otvoren BRPIS iz tog foldera se ne gasi: traži se da se prvo zatvori.
- Deinstalacija briše samo delove programa; baza, ključ, dnevnici i indeksi su van foldera programa
  (`%APPDATA%\IOV\Sinoptik`, `C:\ProgramData\Sinoptik`, `%LOCALAPPDATA%\Sinoptik`, deljeni folder) i ne diraju se.
- `.exe` nije potpisan: Windows SmartScreen kaže „Windows je zaštitio vaš računar” → **Više informacija** →
  **Ipak pokreni**. Ako IT bolnice blokira nepotpisane programe, zip radi kao i do sada.
- Prinudno ažuriranje (v0.54.0) radi i posle ovakve instalacije: starter pokreće najnoviju od verzije u folderu,
  verzije iz `verzije\trenutna.txt` i objavljene verzije.

`SerbianLatin.isl` je srpski (latinica) prevod poruka Inno Setup-a (jrsoftware/issrc, Files/Languages/Unofficial),
pod licencom Inno Setup-a; traži Inno Setup 6.5 ili noviji.
