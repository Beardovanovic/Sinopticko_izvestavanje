# Izvoz za registar za rak (NAACCR Volume V)

BRPIS pravi poruke prema standardu **NAACCR Standards for Cancer Registries, Volume V – Pathology Laboratory
Electronic Reporting**, verzija 5.1 (januar 2024): HL7 v2.5.1 ORU^R01, profil `VOL_V_51_ORU_R01^NAACCR_CP`.

## Šta se šalje

| Segment | Polje | Sadržaj |
|---|---|---|
| MSH | 3 / 4 | `BRPIS` (do verzije 0.68: `SINOPTIK`) / ustanova (+ šifra ustanove) |
| MSH | 5 / 6 | aplikacija / naziv registra (podešavanje) |
| MSH | 11, 12 | T (test) ili P (produkcija); 2.5.1 |
| MSH | 18, 19, 21 | `UNICODE UTF-8`; jezik (sr/en); `VOL_V_51_ORU_R01^NAACCR_CP` |
| PID | 3 | matični broj pacijenta iz bolničkog sistema, tip MR |
| PID | 5 | prazno (`^^^^^^U`) – BRPIS ne čuva ime |
| ORC | 1, 21 | RE; ustanova |
| OBR | 3 | broj slučaja (npr. `1234/26`) i ustanova |
| OBR | 4 | 60568-3 sinoptički izveštaj · 35265-8 tekstualni dodatak · 60569-1 biomarkerski dodatak · 60567-5 kolekcija |
| OBR | 7, 22 | datum otvaranja slučaja; vreme potpisivanja |
| OBR | 25 | F – konačan, C – ispravka (izmenjen izveštaj) |
| OBR | 32 | patolog koji je potpisao |
| OBX | 1–3 | `CAP Synoptic Segmented`; naziv CAP šablona; verzija šablona |
| OBX | dalje | `^Header` = naziv sekcije; `^pitanje` = odgovor; OBX-4 = broj sekcije |

Šifre ICD-O-3 (topografija, morfologija) i ICD-10 idu kao pitanja/odgovori iz sekcije šifara.

## Pre produkcije – dogovoriti sa registrom

1. **Identitet pacijenta.** Volume V očekuje ime, datum rođenja i JMBG u PID; BRPIS ih namerno nema.
   Registar treba da poveže matični broj (PID-3) sa BirPIS-om ili da se dogovori drugi identifikator.
2. **Šifra ustanove** (MSH-4, OBR-3, PID-3 autoritet) koju dodeljuje registar.
3. **Način prenosa** (fajl, SFTP, HTTPS) i da li žele paket (BHS/BTS) ili pojedinačne poruke.
4. **Jezik** pitanja i odgovora: srpski ili originalni CAP nazivi na engleskom.
5. Probno slanje u režimu **T** dok registar ne potvrdi prijem.
6. **Jedinice mera.** Od v0.57 BRPIS sve dužine beleži u **milimetrima** (pitanje kaže „u milimetrima (mm)”,
   OBX-5 je broj u mm; OBX-6 jedinica se ne šalje). CAP šabloni iste podatke (npr. najveća dimenzija tumora)
   definišu u centimetrima, pa registar koji pitanja mapira prema CAP-u očekuje cm. Dogovoriti da li registar
   prima mm (uz OBX-6 = `mm^millimeter^UCUM`) ili BRPIS pri izvozu deli sa 10. Izuzetak: dužina tela i
   telesne mere na obdukciji ostaju u cm.

CAP eCP kodirani format (CKey identifikatori) nije podržan, jer protokoli u BRPIS-u nisu iz CAP eCC kataloga;
CAP Synoptic Segmented je format koji Volume V predviđa upravo za takve šablone.
