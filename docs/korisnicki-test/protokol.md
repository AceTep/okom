# Korisnički test – protokol

**Cilj:** usporediti tri načina prebacivanja fokusa između dva prozora: miš (osnova), pogled s dwellom i pogled s tipkanjem. Mjere se brzina, greške fokusa i neželjena prebacivanja, a uz njih i doživljaj korisnika (SUS).

**Sudionici:** 5–8 kolega, svaki pod šifrom `P01`, `P02`… Imena se nigdje ne zapisuju, osim na potpisanom obrascu pristanka, koji se čuva odvojeno od rezultata.

**Trajanje:** oko 25 minuta po osobi.

## Oprema

- Laptop s web kamerom i monitor iznad njega. Raspored ekrana u postavkama sustava mora odgovarati stvarnom.
- OKOM na grani `main`, s launcherom (`python -m okom`).
- Prostorija s ravnomjernim svjetlom. Isto svjetlo za sve sudionike zapisati u bilješke.
- Ispisani obrazac pristanka i SUS upitnik (tri primjerka po osobi), ili ista pitanja u obrascu na računalu.

## Uvjeti i redoslijed

| Oznaka | Uvjet | Kako se prebacuje fokus |
| --- | --- | --- |
| A | `mouse` | klik mišem u prozor |
| B | `dwell` | pogled na prozor ~0,25 s |
| C | `typing` | pogled na prozor, pa početak tipkanja |

Da redoslijed (umor, uvježbanost) ne utječe na rezultat, svaki sudionik ima drugi redoslijed:

| Sudionik | Redoslijed |
| --- | --- |
| P01, P07 | A B C |
| P02, P08 | A C B |
| P03 | B A C |
| P04 | B C A |
| P05 | C A B |
| P06 | C B A |

## Tijek

1. **Dobrodošlica i pristanak (3 min).** Ukratko objasni o čemu je projekt (tekst ispod). Sudionik pročita i potpiše obrazac pristanka. Bez potpisa nema testa.
2. **Šifra.** Dodijeli sljedeću slobodnu šifru i zapiši je u bilješke. Ime ne ide nigdje drugdje. U launcheru (`python -m okom`) upiši šifru u **User study → Participant**. Launcher pokaže redoslijed uvjeta za tu šifru i predloži sljedeći.
3. **Kalibracija (1–2 min).** Klikni **Calibrate participant**. Sudionik prati točku po oba ekrana. Kalibracija mora biti ocijenjena kao `good`, inače je ponovi.
4. **Za svaki uvjet, redom kako ga launcher predloži (oko 5 min svaki):**
    1. Objasni uvjet (tekst ispod).
    2. Klikni **Run task**. Launcher pokrene OKOM u pravom načinu (za miš ga ne pokreće) i zadatak: 3 riječi za vježbu, zatim 20 pravih. Kad zadatak završi, launcher sam ugasi OKOM.
    3. Nakon zadatka sudionik ispuni **SUS** za taj uvjet.
5. **Kratki razgovor (3 min).** Postavi pitanja s kraja dokumenta. Odgovore zapiši u bilješke pod šifrom.
6. **Kraj.** Zahvali. Launcher mora pisati "all three conditions done" za tu šifru.

## Što se govori sudioniku

**Uvod:** "Radimo program koji web kamerom prati gdje gledaš i sam prebacuje tipkovnicu u prozor koji gledaš, bez miša. Testiramo program, ne tebe. Ako nešto ne radi, to je naša greška. Kamera ne snima video ni slike, samo položaj točaka lica, i to se ne povezuje s tvojim imenom."

**Zadatak:** "Pojavit će se dva prozora. U jednom piše riječ, a u drugom strelica prema njemu. Prebaci se u prozor s riječi i upiši je. Krivo slovo postaje crveno: obriši ga Backspaceom. Prve tri riječi su za vježbu. Radi normalnim tempom, ne žuri."

**Uvjet A (miš):** "Prebacuješ se klikom miša u prozor."

**Uvjet B (dwell):** "Ne koristiš miš. Samo pogledaj prozor s riječi i zadrži pogled na trenutak (četvrt sekunde), pa će se fokus prebaciti sam. Zatim tipkaj."

**Uvjet C (tipkanje):** "Ne koristiš miš. Pogledaj prozor s riječi i jednostavno počni tipkati. Prvo slovo će otići u prozor koji gledaš."

## Ako nešto zapne

- **Fokus stalno bježi ili se ne prebacuje:** prekini zadatak (**Esc**), napravi **Quick calibrate** i ponovi taj uvjet od početka. Zapiši to u bilješke.
- **Tipkovnica ne reagira (uvjet C):** klikni **Stop** u launcheru mišem. Tipkovnica se vraća čim OKOM stane.
- **Sudionik želi prekinuti:** prekini bez pitanja. Rezultati dotad spremljeni brišu se ako sudionik to traži.

## Pitanja na kraju

1. Koji ti je način bio najugodniji, i zašto?
2. Je li se fokus ikad prebacio kad to nisi htio? Kad?
3. Bi li koristio ovakav program u svakodnevnom radu? Za što?

## Što se bilježi i gdje

| Što | Gdje | Sadrži |
| --- | --- | --- |
| Rezultati zadatka | `data/study/<šifra>_<uvjet>_<vrijeme>.csv` | vremena i brojeve grešaka po pokusu, bez upisanog teksta |
| Kalibracija | `data/calibration/` | samo položaje točaka lica, nikad slike |
| Logovi | `data/logs/` | tijek programa i naslove prozora zadatka |
| SUS i bilješke | papir ili tablica pod šifrom | odgovore, bez imena |
| Potpisani pristanak | odvojeno od svega ostalog | ime i potpis |

Ništa iz `data/` ne ide na GitHub. Analiza: `python -m eval.study_report`.
