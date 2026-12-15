# OKOM – fokus prozora pogledom

Aplikacija prati pogled korisnika običnom web kamerom i prebacuje fokus tipkovnice na ekran ili prozor u koji korisnik gleda, bez miša i bez Alt+Taba.

Seminarski projekt za kolegij Komunikacija čovjek–stroj, FIDIT, 2026./2027.

## Kako radi

Dva neovisna procesa razgovaraju samo preko UDP-a:

```
kamera → gaze/ ──UDP 127.0.0.1:5555, JSON──→ app/ → fokus prozora
```

- **`gaze/`** procjenjuje na koji ekran i u koju točku korisnik gleda. Ne zna ništa o prozorima.
- **`app/`** odlučuje kada prebaciti fokus i na koji prozor (dwell, pauza, preskakanje treptaja). Ne zna ništa o kameri.
- **`shared/protocol.py`** definira poruku koju obje strane koriste.

Dok gaze engine nije gotov, `app/mock_gaze.py` šalje iste poruke, a pogled glumi pozicija miša s dodanim šumom i kašnjenjem.

## Stanje

| Dio | Stanje |
| --- | --- |
| Protokol poruke | gotovo |
| Prebacivanje fokusa na KDE Plasma 6 (Wayland i X11) | gotovo |
| Odluka o prebacivanju između ekrana + lažni pogled mišem | gotovo, ručno isprobano |
| Kamera, značajke lica (poza glave, šarenica) | gotovo |
| Vodič preko cijelog ekrana (točke za kalibraciju) | gotovo |
| Kalibracija, model za ekran, mjerenje točnosti | gotovo (99,8 % po slici, i s naočalama). Dva ekrana jedan iznad drugog ili jedan pokraj drugog; tri i više ekrana nije isprobano |
| Prebacivanje ekrana pogledom, kamera → aplikacija (`gaze/main.py`) | gotovo |
| Launcher (`python -m okom`): kalibracija, start/stop, traka sustava | gotovo |
| Točka pogleda unutar ekrana + točka na ekranu (`gaze.monitor`) | gotovo; promašaj oko 200 px unutar snimanja, oko 430 px između snimanja |
| Prebacivanje po prozorima (prozor ispod točke, mrtva zona uz rubove) | gotovo, isprobano s testovima i na stvarnom popisu prozora; s kamerom tek treba |
| Prebacivanje fokusa na X11 (dwm i drugi EWMH upravitelji prozora) | gotovo, isprobano na dwm-u |
| Windows, Hyprland, Sway, GNOME | nije počelo |

Detaljan zapis odluka i mjerenja je u [`docs/dnevnik.md`](docs/dnevnik.md).

## Postavljanje

Treba Python 3.11 jer MediaPipe nema wheel za novije verzije. Najlakše je preko [`uv`](https://docs.astral.sh/uv/):

```bash
uv venv --python 3.11
source .venv/bin/activate          # Windows: .venv\Scripts\activate
uv pip install -r requirements.txt
python scripts/download_models.py  # MediaPipe model u models/
```

## Pokretanje

Okruženje mora biti aktivno (`source .venv/bin/activate`) u svakom terminalu.

**Najlakše, preko launchera:**

```bash
python -m okom
```

Otvara se prozor sa stanjem (ekrani, backend, model, kalibracija s ocjenom kvalitete) i gumbima **Calibrate**, **Quick calibrate**, **Start / Stop** i **Hide to tray**. **Quick calibrate** (5 točaka po ekranu, ~16 s) ispravlja postojeću kalibraciju za to kako danas sjediš; bez nje stara kalibracija daje 9–15 % krivih prozora, s njom 2–4 %. Tijekom kalibracije točka čeka ako kamera ne vidi lice ili (uz prethodnu dobru kalibraciju) gledaš krivi ekran, a nakon kalibracije launcher kaže je li dobra. Kvačica **Share camera (OBS)** dijeli kameru s OBS-om, **Focus window under gaze** daje fokus prozoru u koji gledaš (umjesto gornjem prozoru ekrana), a **Show gaze dot** crta točku tamo gdje program misli da gledaš, a **Switch when I start typing** prebacuje fokus tek na prvu tipku nakon pauze, u prozor u koji gledaš (narančasti okvir pokazuje koji će to biti) (na Linuxu traži grupu `input`: `sudo usermod -aG input $USER`, pa odjava). Launcher samo pokreće programe ispod, pa sve radi i iz terminala:

**Prebacivanje ekrana pogledom iz terminala**: prvo jednom kalibracija, zatim dva terminala:

```bash
python -m gaze.calibration --condition normal   # jednom: prati točku po oba ekrana
python -m gaze.calibration --condition normal --quick  # na početku dana: 5 točaka, ~16 s
python -m app.main                              # terminal 1: aplikacija
python -m gaze.main --condition normal          # terminal 2: kamera
```

Pogledaj drugi ekran i zadrži pogled četvrt sekunde. Fokus prelazi na gornji prozor na tom ekranu. S `python -m app.main --mode window` fokus dobiva prozor u koji gledaš, uz mrtvu zonu uz rubove između prozora (`target` u `app/config.yaml`). Na KDE-u su dok `app.main` radi svi ostali prozori zatamnjeni, da se vidi koji ima fokus.

Ako OBS istovremeno koristi kameru, pokreni `gaze` kroz PipeWire: `pw-v4l2 python -m gaze.main --condition normal` (paket `pipewire-v4l2`).

**Isto bez kamere, miš glumi pogled**, u dva terminala:

```bash
python -m app.main        # aplikacija
python -m app.mock_gaze   # lažni pogled
```

Pomakni miš na drugi ekran i zadrži ga tamo četvrt sekunde. Fokus prelazi na gornji prozor na tom ekranu.

**Točka pogleda** (dok `gaze.main` radi): `python -m gaze.monitor` crta točku preko ekrana. Klikovi i tipkanje prolaze kroz nju, a ne uzima fokus. S `--csv` sprema i sve poruke u `data/gaze/`.

**Točnost:**

```bash
python -m eval.screen_accuracy        # ekran: točnost na svim snimanjima iz data/calibration/
python -m eval.point_accuracy         # točka: promašaj u pikselima, i između snimanja
python -m eval.window_accuracy        # prozori: koliko često fokus ode u pravi prozor, po rasporedu
python -m eval.task --participant P01 --condition dwell   # zadatak za korisnički test (ili launcher → User study)
python -m eval.study_report           # rezultati korisničkog testa (data/study/)
```

**Provjere:**

```bash
python -m app.backends.detect        # koji je backend odabran i vidi li prozore
python -m app.backends.kde_wayland   # popis ekrana i prozora
python -m gaze.camera                # otvara kameru i mjeri FPS, ne sprema slike
python -m gaze.feature_probe         # značajke uživo u terminalu
python -m gaze.feature_probe --compare  # prati točku po ekranima, usporedi značajke
python -m gaze.clahe_probe           # pomaže li CLAHE (kontrast) pri ovom svjetlu
python -m gaze.face_probe            # sličnost lica s otiskom lica (users.recognize)
pytest                               # testovi
ruff check . && ruff format .        # lint i format
```

## Postavke

- `app/config.yaml`: dwell, pauza, prag pouzdanosti, port, način rada (ekran ili prozor) i mrtva zona, isticanje fokusiranog prozora, parametri lažnog pogleda.
- `gaze/config.yaml`: kamera, MediaPipe, prag treptaja, pauza kad su u kadru dva podjednako bliska lica (`users`), mreža i trajanje točaka, model za ekran, model za točku, zaglađivanje.

Kad su u kadru dva lica, OKOM po zadanom pauzira ako su podjednako blizu. Uz `users.recognize: true` u `gaze/config.yaml` (traži `python scripts/download_models.py`) kalibracija sprema i otisak lica (vektor brojeva, nikad slika, ostaje u `data/`), pa uz dvije osobe u kadru OKOM prati kalibriranu osobu umjesto da pauzira; ako je ne prepozna, ponaša se kao prije. `python -m gaze.face_probe` uživo pokazuje sličnost svakog lica s otiskom. Isključeno je po zadanom (biometrija, ne koristi se u korisničkom testu).

Nepoznat ili nedostajući ključ u konfiguraciji je greška, pa se tipfeler odmah vidi.

## Logovi

Svaki program piše log svakog pokretanja u `data/logs/<datum-vrijeme>_<program>.log`, zajedno s cijelim tracebackom ako se sruši. U launcheru ih otvara gumb **Open logs**.

## Privatnost

Snimke lica, kalibracijski podaci i logovi spremaju se u `data/` i nikad se ne commitaju. Logovi sadrže naslove prozora. Gaze engine ne sprema video, za modele su dovoljne značajke.
