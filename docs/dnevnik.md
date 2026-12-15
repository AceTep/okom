# Dnevnik rada

Kronološki zapis važnih radnji i odluka. Najnovije na dnu.

## 10.11.2026.

### Repozitorij
- Napravljen repozitorij na GitHubu (`AceTep/okom`). Glavna grana je `main`, a rad ide na granama nazvanim po temi (npr. `screen-switch`), bez imena osoba, jer oboje radimo na svemu.
- `.gitignore` izostavlja `data/` (snimke lica, kalibracije, logovi), `models/` (MediaPipe datoteke koje se preuzimaju skriptom) i `.venv/`.

### Podjela posla
- Mateo radi većinu posla u svim mapama, pa podjela vlasništva po mapama iz početnog plana ne vrijedi strogo.
- Arhitektura ostaje ista: dva procesa (`gaze/` i `app/`) koji komuniciraju samo preko UDP-a.

### Cilj za Napredak I (17.11.)
- Prebacivanje fokusa između dva ekrana pogledom. Postav: laptop dolje, monitor gore. Ekrani su razmaknuti okomito, pa se razlikuju po nagibu glave i položaju šarenice.
- Odluka: kad pogled prijeđe na drugi ekran, fokus dobiva **zadnji aktivni prozor na tom ekranu**, odnosno najviši u redoslijedu slaganja prozora. Tako se korisnik vraća točno tamo gdje je zadnji put radio.

### Okruženje
- Fedora 44, KDE Plasma 6.8.2, Wayland, dvije kamere (`/dev/video0`, `/dev/video1`).
- `uv` je instaliran u `~/.local` (`pip install --user uv`). Python 3.11 povlači `uv` jer MediaPipe nema wheel za Python 3.14.

### Protokol (`shared/protocol.py`)
- `GazeMessage` dataclass s `to_json()` i `from_json()`, a validacija se radi pri stvaranju objekta.
- Odluke:
  - Nepoznata polja se pri čitanju **ignoriraju**, tako da noviji pošiljatelj radi sa starijim primateljem. To je u skladu s pravilom da se polja smiju samo dodavati.
  - Cijeli brojevi se prihvaćaju za float polja (`t`, `x`, `y`, `conf`) jer JSON ne razlikuje `1` i `1.0`.
  - `bool` se ne prihvaća kao `int` i obrnuto (u Pythonu je `True` podtip `int`, pa se to mora eksplicitno provjeriti).
  - NaN i beskonačnost se odbijaju.
- Zadani port `5555` i adresa `127.0.0.1` su konstante u `shared/protocol.py` jer su dio protokola.

### Numeriranje ekrana (`shared/screens.py`)
- Protokol šalje indeks ekrana, pa obje strane moraju brojati ekrane jednako.
- Pravilo: ekrani se sortiraju po gornjem lijevom kutu u globalnom rasporedu, prvo odozgo prema dolje, zatim slijeva nadesno.
- Na demo postavu to daje: **0 = monitor (HDMI-A-1, gore)**, **1 = laptop (eDP-1, dolje)**.

### KDE Wayland backend (`app/backends/kde_wayland.py`)
- Na Waylandu obična aplikacija ne može vidjeti ni aktivirati tuđe prozore, pa posao radi sam KWin.
- Način rada: preko D-Bus-a (`org.kde.KWin /Scripting`) učita se kratka KWin JavaScript skripta i pokrene. Ona napravi popis prozora ili aktivira prozor, a rezultat vrati pozivom `callDBus()` na našu D-Bus vezu. Nakon toga se skripta ukloni.
- Za D-Bus se koristi `jeepney`: čisti Python, bez sistemskih biblioteka, sinkroni API.
- Popis sadrži samo normalne, neminimizirane prozore na trenutnoj virtualnoj radnoj površini, uz ekran, geometriju i položaj u slaganju.
- Izmjereno: jedan dohvat popisa traje oko **3 ms**, što je dovoljno brzo da se zove pri svakoj odluci.
- Ručno provjereno na Fedori 44: popis prozora je točan, prebacivanje fokusa radi u oba smjera, a nepostojeći ID vraća `False`.
- Ručna provjera: `python -m app.backends.kde_wayland` (popis) i `python -m app.backends.kde_wayland --focus <ID>`.

### Odabir backenda (`app/backends/detect.py`)
- `choose_backend(platform, env)` je čista funkcija s redoslijedom iz plana: Windows, Hyprland, Sway, X11, KDE, GNOME, dummy. Testirana je s lažnim varijablama okoline.
- `create_backend()` stvori backend i provjeri vidi li barem jedan prozor. Ako ne vidi, ili ako backend još nije napravljen, prelazi na `dummy` i ispisuje razlog.
- Na ovom računalu: `detected platform backend: kde_wayland`, `sees 4 windows`.

### Sljedeće
- `app/receiver.py`, `app/decision.py` (dwell i histereza na razini ekrana), `app/mock_gaze.py`, `app/main.py`.
- Zatim gaze engine: kamera, MediaPipe, značajke, kalibracija, klasifikator ekrana.

### Aplikacijska strana za prebacivanje ekrana

**Lažni izvor pogleda (`app/mock_gaze.py`)**
- Pozicija miša glumi pogled. Šalju se iste UDP poruke kao iz pravog gaze enginea, pa `app/main.py` ne zna razliku.
- Na Waylandu obična aplikacija ne vidi poziciju miša, pa je javlja KWin skripta (`workspace.cursorPos`).
- **Mjerenje koje je odlučilo pristup:** jednokratna skripta učitana 30 puta u sekundi traje oko 6 ms po upitu, ali KWinu uzima **oko 15 % jezgre**. To je previše za proces koji crta cijeli ekran.
- **Odluka:** jedna skripta ostaje učitana (`okom_cursor`). Ima tajmer od 33 ms i javlja poziciju samo kad se miš pomaknuo, pa miran miš ne troši ništa. Izmjereno uz cijeli sustav: KWin troši isto kao bez nas (oko 10 % jezgre, što je normalni rad), dakle naš trošak je zanemariv.
- Ako se proces sruši (provjereno s `kill -9`), skripta ostaje u KWinu. Zato ima stalno ime i uklanja se pri sljedećem pokretanju (provjereno).
- Šum: Gaussov, σ = 4 cm (preračunato grubo s 40 px/cm). Kašnjenje je 100 ms. Točka izvan svih ekrana pridružuje se najbližem ekranu, kao što bi to napravio klasifikator.
- Kursor se u backendu daje kao `open_cursor_stream()`, tako da je kod ovisan o platformi samo u `app/backends/`.

**Odluka o prebacivanju (`app/decision.py`)** je čista logika: vrijeme se uzima iz `t` u porukama.
- Novi ekran mora držati pogled **dwell = 0,4 s**.
- Nakon prebacivanja slijedi **pauza od 0,8 s** prije sljedećeg.
- Uzorci s treptajem, bez lica, sa `screen = null` ili s `conf < 0,6` se **preskaču**: ne pomiču dwell, ali ga ni ne poništavaju. Tako treptaj ne prekida odluku.
- Ako između upotrebljivih uzoraka prođe više od **0,5 s** (npr. korisnik je otišao), dwell kreće ispočetka. Bez toga bi stari početak dwella odmah okinuo prebacivanje.

**Koji prozor dobiva fokus (`app/mapping.py`)**
- Dobiva ga najviši prozor na ciljnom ekranu.
- Ako je aktivni prozor već na tom ekranu, ne radi se ništa, tako da se ne poništi ručni Alt+Tab.

**Ostale datoteke**
- `app/receiver.py`: UDP primanje. Neispravne poruke se broje i javljaju najviše svakih 5 s.
- `app/config.yaml` i `app/config.py`: sve vrijednosti iznad. Nepoznati ili nedostajući ključ je greška, da se tipfeler ne izgubi tiho.
- `app/main.py`: povezuje sve. Pri pokretanju pita KWin na kojem je ekranu aktivni prozor. U logu ispisuje svako prebacivanje i vrijeme od uzorka koji je odlučio.

**Testovi:** 56 testova prolazi (odluka, mapiranje, config, geometrija mocka, UDP na localhostu).

**Poznato ograničenje:** `app/main.py` zna aktivni ekran samo pri pokretanju i nakon vlastitog prebacivanja. Ako korisnik ručno klikne prozor na drugom ekranu, aplikacija to ne zna dok pogled ne prijeđe na drugi ekran i natrag. Moguće rješenje: KWin skripta javlja promjenu aktivnog prozora (`workspace.windowActivated`).

**Ručna proba (Mateo, Fedora 44, KDE Wayland)**
- `app.main` i `app.mock_gaze` su pokrenuti zajedno. Fokus je pet puta zaredom ispravno prešao na prozor na ekranu na koji je pomaknut miš, u oba smjera, bez ijednog neuspjeha.
- Kašnjenje od uzorka koji je odlučio do prebacivanja fokusa: 107–142 ms. Od toga je 100 ms namjerno kašnjenje mocka, a ostatak je čekanje na takt slanja, odluka i KWin. Ukupno od pogleda do promjene fokusa ≈ 0,4 s dwella + 0,1 s + ~0,04 s.
- Primijećeno je poznato ograničenje: korisnik je ručno kliknuo prozor na drugom ekranu. Pravilo "ne prebacuj ako si već tamo" ispravno nije napravilo ništa.
- U log je dodano ime ekrana ciljnog prozora, jer prozori s istim naslovom nisu bili razlučivi.

### Gaze engine, korak 1: kamera

**Ovisnosti**
- Dodan je `mediapipe` (1.2.2). On sam povlači `numpy` i `opencv-contrib-python` (5.0).
- Svjesno **nije** dodan poseban `opencv-python`: dva OpenCV paketa u istom okruženju prepisuju si datoteke, a to je poznat izvor teško uhvatljivih grešaka. OpenCV koristimo izravno za kameru, ali preko paketa koji dolazi s MediaPipeom.

**Model (`scripts/download_models.py`)**
- `face_landmarker.task` (3,7 MB) preuzima se sa službenog MediaPipe servera. Verzija (`float16/1`) je zakucana u URL-u.
- Nakon preuzimanja provjerava se SHA-256, a datoteka se preimenuje tek kad je provjera prošla, tako da prekinuto preuzimanje ne ostavi pokvarenu datoteku. Ponovno pokretanje preskače već ispravan model.
- `models/` je u `.gitignore`.

**Kamera (`gaze/camera.py`)**
- Na demo laptopu su dva uređaja: `/dev/video0` je prava kamera, a `/dev/video1` je metapodatkovni čvor iste kamere i ne daje slike (provjereno).
- Vrijeme snimanja `t` uzima se odmah nakon čitanja slike. Red slika u driveru postavljen je na 1, da se uvijek obrađuje svježa slika, a ne stara iz reda.
- Dijagnostika `python -m gaze.camera` samo broji slike: ne sprema ih i ne prikazuje.

**Mjerenje FPS-a (navečer, prigušeno svjetlo)**

| Traženo | Dobiveno | FPS |
| --- | --- | --- |
| 640×480, zadani format | 640×480 YUYV | 15,0 |
| 1280×720 MJPG | 1280×720 MJPG | 15,0–16,9 |
| 1280×720, zadani format | 1280×720 YUYV | 10,0 |

- Odabrano je **1280×720 MJPG**: više piksela na očima za isti FPS. Najdulja pauza između slika je 74 ms.
- 15 FPS i u maloj rezoluciji upućuje na to da kamera zbog slabog svjetla sama produljuje ekspoziciju. Treba ponoviti mjerenje uz dobro svjetlo.
- Za odluku na razini ekrana 15 FPS je dovoljno: u 0,4 s dwella stane oko 6 uzoraka.

**Zajednički učitavač configa (`shared/config.py`)**
- Strogo učitavanje YAML-a u dataclass premješteno je iz `app/config.py` u `shared/`, da ga `gaze/` koristi bez kopiranja koda i bez ovisnosti `gaze/` ↔ `app/`.
- Tipovi se sad čitaju preko `typing.get_type_hints`, a ne po imenima, pa je robusnije. Dodatno se odbija `bool` umjesto `int` i `int` umjesto `bool`.
- 64 testa prolaze.

**README** opisuje što projekt radi, arhitekturu, stanje, postavljanje i pokretanje.

### Kamera: pronađen i popravljen pad na 15 FPS

**Simptom:** `gaze.camera` je davao 15 FPS i uz ugašeno i uz upaljeno svjetlo.

**Dijagnoza, korak po korak** (sve provjere su samo čitale, osim jedne kratke probe čija je postavka vraćena):
1. Iz drivera su pročitani podržani načini rada (V4L2 `VIDIOC_ENUM_FRAMEINTERVALS`). MJPG 1280×720 i 640×480 podržavaju 30 FPS, a YUYV 1280×720 samo 10 FPS.
2. Postavke kamere: `exposure_auto = 3` (automatska ekspozicija) i `exposure_dynamic_framerate = 1`, što znači da kamera smije usporiti snimanje da dulje osvjetljava sliku.
3. Proba s privremeno ugašenim `exposure_dynamic_framerate` dala je 28,2 → 30,0 FPS. **Ali** 28,2 FPS i s tvorničkom postavkom nije objašnjavalo 15 FPS iz `gaze.camera`.
4. Jedina preostala razlika bila je `CAP_PROP_BUFFERSIZE = 1` u `gaze/camera.py`. Mjereno naizmjence u istom svjetlu:

| `BUFFERSIZE` | FPS |
| --- | --- |
| zadano (4) | 30,0 / 27,8 |
| 1 | 15,8 / 15,0 |

**Uzrok:** naša greška. `BUFFERSIZE = 1` je postavljen da se uvijek obrađuje svježa slika, ali s jednim međuspremnikom kamera nema kamo snimiti sljedeću sliku dok se trenutna čita, pa preskoči svaku drugu (30 / 2 = 15). Promjena nije bila izmjerena kad je uvedena. **Pouka:** svaku promjenu postavki kamere odmah izmjeriti.

Drugi, manji faktor je `exposure_dynamic_framerate`. Prvo mjerenje navečer, prije `camera.py`, dalo je 15 FPS i bez `BUFFERSIZE`, vjerojatno zbog slabog svjetla.

**Popravak**
- `BUFFERSIZE = 1` je maknut, a u kodu stoji komentar zašto se ne smije vratiti.
- **Svježina slike je riješena zasebnom niti.** Nit stalno čita kameru punom brzinom i čuva samo zadnju sliku. `read()` vraća najnoviju sliku koja još nije vraćena. Kad je obrada sporija od kamere, stare slike se preskaču (brojač `skipped`) umjesto da se gomilaju u redu, gdje bi bile stare i do ~130 ms (4 slike).
- **`camera.fixed_framerate`** (prekidač u `gaze/config.yaml`, zadano `true`): dok program radi, postavlja `exposure_dynamic_framerate = 0`, a na izlazu vraća staru vrijednost. To je Linux-only i radi se izravno preko V4L2 ioctla (`gaze/v4l2.py`), jer OpenCV tu postavku ne nudi. Na drugim platformama se samo zapiše u log. Ako se proces sruši s `kill -9`, postavka ostaje do ponovnog spajanja kamere ili restarta, što je bezopasno.
- Ako se kamera ne uspije otvoriti, postavka se i dalje vraća.

**Mjerenje nakon popravka** (1280×720 MJPG, uz upaljeno svjetlo):

| `fixed_framerate` | FPS | Najdulja pauza |
| --- | --- | --- |
| off | 29,9 | 40 ms |
| on | 29,9 | 41 ms |

Uz ovo svjetlo prekidač ne mijenja ništa. Razlika se očekuje navečer ili u tamnijoj sobi, što treba izmjeriti. Nakon oba pokretanja postavka kamere je vraćena na 1 (provjereno).

**Testovi:** 4 nova testa s lažnom kamerom provjeravaju svježe slike, preskakanje kod spore obrade, istek čekanja i uredno zatvaranje kad kamera ne daje slike. Ukupno 68 testova prolazi.

**Mjerenje u mraku** (Mateo, soba bez svjetla, 1280×720 MJPG):

| `fixed_framerate` | FPS | Najdulja pauza |
| --- | --- | --- |
| off | 15,0 | 74 ms |
| on | 29,9 | 39 ms |

Potvrđeno je da kamera u mraku sama prepolovi FPS i da je prekidač to sprječava. Zato je `fixed_framerate: true` zadana vrijednost. Otvoreno pitanje je je li tamnija i zrnatija slika u mraku dovoljna za pouzdano prepoznavanje šarenice. To se provjerava u koraku 2.

### Gaze engine, korak 2: značajke

**MediaPipe Face Landmarker** (`gaze/landmarks.py`)
- Način rada `VIDEO`, uz praćenje lica između slika. Vremenske oznake moraju strogo rasti, pa se po potrebi povećaju za 1 ms.
- Vraća 478 točaka (uključujući šarenice), 52 blendshapea i 4×4 matricu poze glave (rotacija + translacija u cm).
- `num_faces: 2`, da se primijeti druga osoba u kadru. Za značajke se uzima **najbliže lice**, ono s najvećim razmakom između zjenica.
- Izmjereno: **13–17 ms po slici** (p95 22 ms). To stane u 33 ms, pa se uz MediaPipe drži puna brzina od **30 FPS bez preskočenih slika**.

**Značajke** (`gaze/features.py`, čista matematika bez MediaPipea, 12 testova na umjetnim licima)
- **Poza glave:** pitch, yaw i roll (Eulerovi kutovi, R = Rz·Ry·Rx) i položaj glave x, y, z u cm. Predznak pitcha (je li gore + ili −) određuje se mjerenjem, ne pretpostavkom.
- **Položaj šarenice u oku**, za svako oko posebno:
  - `h`: položaj duž crte od kuta do kuta oka, od 0 do 1.
  - `v`: udaljenost od te crte, podijeljena sa širinom oka; pozitivno znači prema dolje u slici.
  - Ne ovisi o veličini lica ni o nagibu glave u ravnini slike (testirano).
- **Blendshapeovi:** `look_up`, `look_down` (prosjek oba oka) i `blink` po oku. Treptaj je `blink ≥ 0,5` (prekidač u configu).
- `eye_distance_px` služi kao mjera veličine lica, odnosno udaljenosti.
- `Face` je definiran u `features.py`, a ne u `landmarks.py`, da značajke i njihovi testovi ne uvoze MediaPipe.

**Alat za provjeru** (`python -m gaze.feature_probe`)
- Ispisuje vrijednosti uživo dvaput u sekundi. Slike se ne spremaju i ne prikazuju.
- `--compare` je vođeni test: 5 s gledanja u monitor, zatim 5 s u laptop. Zatim se za svaku značajku ispiše prosjek na oba ekrana i odvojivost **d′** = razlika prosjeka podijeljena sa zajedničkom standardnom devijacijom. d′ > 2 znači da se ekrani dobro razlikuju, a d′ > 4 vrlo dobro. Uzorci s treptajem se preskaču.
- Prva proba uživo: pitch od −15° do −20°, šarenica h ≈ 0,5, glava 46 cm od kamere.

**Prvo mjerenje odvojivosti ekrana** (`--compare`, Mateo, 5 s po ekranu, 151 uzorak po ekranu, bez treptaja i bez izgubljenog lica)

| Značajka | Monitor | Laptop | d′ |
| --- | --- | --- | --- |
| pitch | −19,6° | −6,5° | **7,7** |
| head_z | −41,5 cm | −39,7 cm | 6,0 |
| head_y | −15,0 | −16,2 | 4,0 |
| iris_v (L / D) | −0,110 / −0,115 | −0,049 / −0,052 | **3,5** |
| eye_distance_px | 95,6 | 99,2 | 2,8 |
| blink (L / D) | 0,04 | 0,10 / 0,11 | 2,4 / 1,5 |
| roll, yaw | | | 0,8 / 0,7 |
| look_up, look_down | | | 0,5 / 0,4 |
| head_x, iris_h | | | ≤ 0,3 |

Zaključci:
- **Poza glave (pitch) i položaj šarenice (iris_v) razlikuju ekrane neovisno jedno o drugome.** To je i više nego dovoljno za dva ekrana. Predznak pitcha je izmjeren: **pogled gore znači negativniji pitch**.
- head_z, head_y i eye_distance_px razlikuju ekrane samo zato što se korisnik pri gledanju laptopa nagne ~2 cm bliže. To je posljedica držanja tijela i ne mora se ponoviti u drugom snimanju. U koraku 3 treba usporediti model s tim značajkama i bez njih, na odvojenim snimanjima.
- Kad korisnik gleda dolje, `blink` raste, ali ostaje daleko od praga 0,5, pa nema lažnih treptaja.
- MediaPipeovi blendshapeovi za smjer pogleda (`eyeLookUp/Down`) gotovo ne razlikuju ekrane.
- d′ je ovdje vjerojatno optimističan: jedno kratko snimanje, a susjedne slike su jako slične. Pouzdan broj točnosti dat će kalibracija s točkama i provjera na odvojenom snimanju.

### Gaze engine, korak 3a: vodič preko cijelog ekrana

**Provjera prije gradnje:** zna li Qt na KDE Waylandu otvoriti prozor preko cijelog ekrana na zadanom ekranu i vidi li ekrane jednako kao KWin?
- Qt (platforma `wayland`) daje iste ekrane i koordinate kao KWin: 0 = HDMI-A-1 (0,0), 1 = eDP-1 (0,1080).
- Prozor otvoren preko cijelog ekrana na svakom ekranu provjeren je preko KWina, ne preko Qt-a. Oba su završila na traženom ekranu.

**Kako radi**
- `gaze/targets.py` (čista logika, 5 testova):
  - Mreža 5×3 točke po ekranu, s rubom od 8 %. Točke se obilaze zmijasto (red po red, naizmjeničnim smjerom), da pogled ne skače preko cijelog ekrana.
  - Raspored je izračunat unaprijed od trenutka početka: odbrojavanje 3 s, zatim za svaku točku 0,4 s smirivanja (oči putuju, ne snima se) i 0,6 s snimanja.
  - Uzorci se pridružuju točki po **vremenu snimanja slike**, a ne po vremenu obrade, pa kašnjenje MediaPipea ne kvari oznake.
- `gaze/overlay.py` (PySide6):
  - Ekran koji treba gledati ima osvijetljenu pozadinu, plavi rub, odbrojavanje u kutu i točku. Ostali ekrani su crni s uputom.
  - Dok se oči smiruju, oko točke je prsten koji se smanjuje. Kad prsten nestane i točka postane puna, snima se.
  - Kursor je skriven. Esc ili Ctrl+C prekida.
- `gaze/session.py`:
  - Kamera i MediaPipe rade u zasebnoj niti, jer Qt zauzima glavnu nit.
  - Vodič kreće tek kad kamera stvarno daje slike. Ako kamera zakaže usred rada, vodič se zaustavlja.
- `python -m gaze.feature_probe --compare` sad koristi ovaj vodič na svim ekranima.
- Postavke su u `gaze/config.yaml`, odjeljak `calibration`.

**Proba (skraćena mreža 2×1, bez gledanja):**
- Proba je došla do kraja i snimala je 30,1 uzorak u sekundi.
- Označeno je 59 uzoraka, a očekivano je 4 točke × 0,5 s × 30 = 60.
- KWin je vidio prozore na ispravnim ekranima, a postavka kamere je vraćena.

**Pronađena greška u PySide6 6.12.0**
- Simptom: `feature_probe --compare` se rušio (segmentation fault, `Fatal Python error: none_dealloc`) i kad bi se prekinuo i kad bi došao do kraja. Prva proba je prošla samo slučajno.
- Dijagnoza:
  - `coredumpctl` je pokazao pad unutar Qt crtanja.
  - `faulthandler` je pokazao `paintEvent` i poruku "deallocating None: bug likely caused by a refcount error in a C extension".
  - Mjereno crtanjem u memoriju, bez prozora: u PySide6 6.12.0 **svaki poziv Qt funkcije koja ne vraća vrijednost smanji brojač referenci na `None` za 1** (`fillRect`, `setPen`, `drawRect`, `drawEllipse`... −1000 na 1000 poziva). Uz 60 osvježavanja u sekundi brojač padne na nulu za nekoliko sekundi.
  - U Pythonu 3.12+ `None` je "besmrtan" i greška se ne vidi. Mi koristimo 3.11 zbog MediaPipea, pa nas pogađa.
- Provjereno: 6.11.3 i 6.10.3 nemaju grešku (brojač stalan, +17, ne raste s brojem poziva).
- **Odluka:** `PySide6-Essentials==6.11.3`, zakucano u `requirements.txt` uz obrazloženje. `Essentials` sadrži samo osnovne Qt module i zauzima ~244 MB (procjena prije mjerenja bila je ~100 MB).
- Nakon zamjene sva tri načina završetka rade uredno: normalni kraj, prekid iz koda jer kamera ne radi, i Ctrl+C. Postavka kamere se svaki put vraća.

**Pouka (druga danas):** jedna uspješna proba nije dokaz. Prekid i normalni kraj treba isprobati namjerno i više puta. Ovdje je to otkrilo grešku koja bi se inače pojavila usred demoa.

**Prvo pravo snimanje s vodičem** (Mateo, bez naočala, 5×3 točke po ekranu)
- 540 označenih uzoraka (očekivano 2 × 15 × 0,6 s × 30 = 540), nijedan bez lica, 1 treptaj.
- Razlike prosjeka: pitch −21,9° naspram −5,8° (16°), iris_v −0,10 naspram −0,04.
- d′ je pao na 2,1–2,5 (prije 7,7). To nije pogoršanje: točke sad pokrivaju cijeli ekran, pa je raspršenje unutar jednog ekrana veliko (vrh i dno istog ekrana). d′ preko cijelog ekrana zato ne predviđa točnost. Ono što odlučuje je preklapanje donjeg reda monitora i gornjeg reda laptopa, a to mjeri model u koraku 3b.
- Ponovno se vidi naginjanje prema laptopu (eye_distance_px 98 → 109, head_z −39,8 → −37,6 cm). Kod ovog korisnika je dosljedno, ali je to navika, a ne pogled.

### Gaze engine, korak 3b: kalibracija i model za ekran

**Što se sprema** (`gaze/calibration.py`, `python -m gaze.calibration --condition normal`)
- Jedno snimanje je jedna mapa u `data/calibration/<datum-vrijeme>_<uvjet>/` s dvije datoteke:
  - `meta.json`: uvjet, ekrani, korištena konfiguracija, broj uzoraka
  - `samples.npz`: po označenom uzorku cilj (ekran, x, y, broj točke) i sirovi izlaz MediaPipea (478 točaka, blendshapeovi, matrica glave)
- **Odluka: slike se ne spremaju, ali sprema se više od samih značajki.**
  - Slike nisu potrebne za model, a slike lica su osobni podaci, što je posebno važno kod korisničkog testa.
  - Sirove točke lica omogućuju ponovni izračun bilo koje značajke bez novog snimanja, a lice se iz njih ne može rekonstruirati kao slika.
  - Veličina: ~2 MB po punom snimanju (izmjereno 142 KB za skraćeno od 120 uzoraka), naspram ~50 MB sa slikama.
- Postojeće snimanje se nikad ne prepisuje. Oznaka uvjeta smije sadržavati samo mala slova, brojke, `_` i `-`.

**Modeli** (`gaze/models.py`)
- `threshold(pitch)`: jedan prag na nagibu glave. To je najjednostavnija osnova, za usporedbu s ML-om.
- `logreg`: logistička regresija na standardiziranim značajkama (nova ovisnost: `scikit-learn`).
- Skupovi značajki:
  - `head`: pitch, yaw, roll
  - `eyes`: iris h i v za oba oka
  - `head+eyes`
  - `head+eyes+posture`: plus head_x, head_y, head_z i eye_distance_px. To su značajke koje ovise o tome kako korisnik sjedi.

**Pošteno mjerenje točnosti** (`python -m eval.screen_accuracy`)
- Uzastopne slike s iste točke gotovo su jednake. Nasumična podjela na učenje i test zato bi "procurila" i napuhala točnost.
- Zato se drži van **cijela točka**: model se uči na svim ostalim točkama i testira na izostavljenoj (leave-one-point-out), i tako za svaku od 30 točaka.
- Ispis daje točnost za svaki model i skup značajki, a za najbolji i točnost po redu točaka. Tako se vidi koliko se griješi blizu ruba između ekrana.
- S dva ili više snimanja dodatno se uči na jednom i testira na drugom (npr. `normal` → `naocale`).
- Točnost je po slici s kamere, prije dwella i histereze u `app/`. Stvarnih krivih prebacivanja fokusa bit će manje.
- Snimanje koje se ne može pošteno izmjeriti odbija se s jasnom porukom, umjesto da se program sruši. To je slučaj kad neki ekran nema lice na barem dvije točke. Ako više od 20 % uzoraka nema lice, ispisuje se upozorenje.

**Proba:** skraćeno snimanje (2×2 točke) pokrenuto bez najave, dok korisnik nije gledao, imalo je lice na samo 41 od 120 uzoraka, i to samo na jednom ekranu. To je otkrilo pad u mjerenju kad za neki ekran nema podataka, pa je dodana provjera iznad. Snimanje je spremljeno u privremenu mapu, ne u `data/`.

`Sample` iz `gaze/session.py` sad čuva sirovo lice (`Face`) umjesto izračunatih značajki, da se pri spremanju ništa ne izgubi.

92 testa prolaze.

**Prvi broj točnosti** (Mateo, uvjet `normal`, bez naočala, 10.11.2026. 20:47)
- Snimanje `20261110-204709_normal`: 539 uzoraka, svi s licem. 10 treptaja je preskočeno, 529 je korišteno.
- Točnost po slici, leave-one-point-out:

| Model | Značajke | Točnost |
| --- | --- | --- |
| prag | pitch | 99,6 % |
| logreg | head | **99,8 %** |
| logreg | eyes | 97,2 % |
| logreg | head+eyes | 98,9 % |
| logreg | head+eyes+posture | 99,6 % |

- Po redovima točaka (logreg head): svi redovi imaju 100 %, osim donjeg reda monitora (98,9 %, 1 greška od 90). Kao što se očekivalo, griješi se samo uz rub između ekrana.
- Zaključci:
  - Za ovog korisnika u ovim uvjetima i **jedan prag na nagibu glave** razlikuje ekrane skoro savršeno. U skladu s pravilom "jednostavno ima prednost" to je ozbiljan kandidat za demo.
  - Oči same daju 97 %, što znači da se i korisnik koji manje pomiče glavu može dobro razlikovati. Dodavanje očiju glavi ovdje malo smanjuje točnost (98,9 % naspram 99,8 %), jer je šarenica šumovitija od poze glave.
  - **Oprez:** ovo je jedan korisnik, jedno snimanje i isti uvjeti za učenje i test. Ovaj korisnik pomiče glavu za 13–16°. Pravu sliku robusnosti dat će snimanja u drugim uvjetima (naočale, prigušeno svjetlo, drukčije držanje, drugi dan) i uz druge ljude. Izbor između praga i logreg-a ostavlja se za taj trenutak.
  - Točnost je po slici. U `app/` odluku donosi tek pogled koji traje 0,4 s, pa se pojedinačna kriva slika ne pretvara u krivo prebacivanje.

**Naočale kao uvjet** (Mateo, nedioptrijske naočale, 20:50, isto držanje)
- Snimanje `20261110-205000_naocale`: 540 uzoraka, svi s licem, 3 treptaja preskočena.

| Model | Značajke | naočale (LOPO) | normal → naočale | naočale → normal |
| --- | --- | --- | --- | --- |
| prag | pitch | 99,8 % | **99,8 %** | **99,8 %** |
| logreg | head | 100,0 % | 98,7 % | 100,0 % |
| logreg | eyes | 89,4 % | **76,9 %** | 88,7 % |
| logreg | head+eyes | 98,5 % | 96,3 % | 98,9 % |
| logreg | head+eyes+posture | 99,6 % | 96,6 % | 98,9 % |

Zaključci:
- **Značajke očiju su osjetljive na naočale.** Unutar snimanja s naočalama padaju sa 97,2 % na 89,4 %. Kad se model nauči bez naočala, a testira s njima, padaju na **76,9 %**. Vjerojatno okvir i odsjaji pomiču točke šarenice ili kutova oka koje MediaPipe pronalazi. Ovo je nalaz za dio rada o robusnosti.
- **Poza glave je robusna.** Prag na pitchu drži 99,8 % u oba smjera, a izgleda da je **najrobusniji od svih**. logreg na glavi gubi malo pri prijelazu bez naočala → s naočalama (98,7 %), vjerojatno zato što koristi i yaw i roll, koji se između snimanja malo pomaknu.
- Dodavanje očiju glavi pri prijelazu između uvjeta šteti (96,3 % naspram 98,7 % i 99,8 %).
- **Odluka za demo (spajanje 1):** zadani model je **prag na pitchu**. Najjednostavniji je, determinističan i najrobusniji na izmjerenim podacima. logreg ostaje kao opcija u configu.
- **Oprez:** dva snimanja iste večeri, jedan korisnik koji puno pomiče glavu. Za korisnika koji pomiče samo oči prag na glavi bi bio lošiji, a upravo su oči osjetljive na naočale. To treba provjeriti na korisničkom testu.

### Gaze engine, korak 4: `gaze/main.py`, kamera prebacuje fokus

**Tok:** kamera → MediaPipe → značajke → One Euro zaglađivanje → model → UDP poruka. `app.main` ostaje nepromijenjen i ne zna razliku između kamere i mocka.

**Odluke**
- **Model se uči pri pokretanju** iz spremljene kalibracije. To traje manje od sekunde, pa nema zasebne datoteke modela koja bi mogla zastarjeti. Zadano se uzima najnovije snimanje, a `--condition normal` uzima najnovije s tim uvjetom, `--recording DIR` točno zadano.
- **Zadani model je prag na pitchu** (vidi mjerenja s naočalama). `model.kind: logreg` je opcija.
- **`conf` za prag** = sigmoid(udaljenost od praga / 2°). Na samom pragu je 0,5. To je ispod praga aplikacije (0,6), pa se odluka na samom rubu između ekrana namjerno ignorira. Pri 2° od praga `conf` je 0,73, a pri 6° 0,95.
- **`screen = null`** kad je `conf < 0,55` ("nije siguran", prema protokolu) ili kad nema lica.
- **One Euro filter** (Casiez i sur., 2012) na vektoru značajki: jako zaglađuje dok glava miruje, malo dok se brzo pomiče. Kad se lice izgubi na više od 0,5 s, filter kreće ispočetka. Ima prekidač `smoothing.enabled`, da se može mjeriti sa zaglađivanjem i bez njega.
- `x` i `y` se zasad šalju kao sredina ekrana (0,5). Trebaju tek za prebacivanje po prozorima (spajanje 2).
- Slanje UDP-a nikad ne zaustavlja engine. Greška se samo broji i zapiše u log jednom.

**Proba (bez `app.main`, poruke je hvatao obični slušač)**
- Prag naučen iz `normal`: −9,4°. Iz `naocale`: −8,5°. Na podacima za učenje oba daju 100 %.
- 30 FPS, MediaPipe 13 ms po slici. U 6 s stiglo je 179 poruka, sve ispravne prema `shared/protocol.py`.
- **Kašnjenje od snimanja slike do primanja poruke: medijan 12 ms, p95 19 ms.**
- Postavka kamere je nakon Ctrl+C vraćena.

97 testova prolazi. Novi testovi pokrivaju One Euro filter (uklanja šum, prati skok, kreće ispočetka nakon prekida), `conf` za prag (0,5 na pragu) i izgled poruke (nesiguran, bez lica, treptaj).

**Prvi pravi demo: pogled prebacuje fokus** (Mateo, 10.11.2026. 21:09)
- `app.main` i `gaze.main --condition normal`, uz OBS koji istovremeno snima kameru. Na svakom ekranu je bio po jedan VS Code prozor, u koji se tipkalo da se provjeri kamo ide fokus.
- U 37 s bilo je 9 prebacivanja fokusa između ekrana, sva ispravna (potvrđeno tekstom utipkanim u prozor na svakom ekranu). Od uzorka koji je odlučio do prebacivanja prošlo je 13–26 ms.
- 1 neuspjeh na kraju: `focus '' [HDMI-A-1] -> FAILED`. Ciljni prozor bez naslova nakon toga više nije postojao, pa je to bio privremeni prozor (dijalog koji se otvarao ili zatvarao). KWin ga nije htio aktivirati.

**Dijeljenje kamere s OBS-om**
- Preko V4L2 kameru može otvoriti samo jedan program: kad je OBS koristi, `gaze.main` javlja `cannot open camera 0`.
- Rješenje: OBS (Flatpak) čita kameru preko PipeWirea, a naš program se pokreće kroz `pw-v4l2` (paket `pipewire-v4l2`), koji V4L2 pozive preusmjerava na PipeWire. Tada oba programa dijele kameru.
- Rješenje s `v4l2loopback` odbačeno je jer je Secure Boot uključen, pa bi kernel modul trebalo potpisivati.
- Ograničenje: svi korisnici dijeljene kamere dobivaju format koji je dogovorio prvi (OBS: **640×480 YUYV**). Uz to je izmjereno 30 FPS i MediaPipe 14–18 ms. Prag naučen na kalibraciji u 1280×720 radio je bez vidljivog pogoršanja, ali točnost u 640×480 nije posebno izmjerena.
- `exposure_dynamic_framerate` je dok je OBS radio bio 0. Postavio ga je OBS, ne mi. Naš program vraća vrijednost koju je zatekao, pa je ne mijenja.

### Dorade za demo

**Rezerva kad aktivacija ne uspije** (`app/mapping.py`, `app/main.py`)
- Kandidati su svi prozori na ciljnom ekranu, poredani od gornjeg prema donjem. Ako KWin odbije aktivirati prvi (npr. dijalog koji se upravo zatvara), pokušava se sljedeći, najviše 3 prozora.
- Kašnjenje u logu sad se mjeri **nakon** uspješnog prebacivanja, a ne prije.
- `GazeReceiver` se stvara prije backenda, pa zauzet port ne ostavlja otvoren backend.

**Isticanje fokusiranog prozora**
- Prvo je isproban vlastiti okvir kao Qt prozor preko cijelog ekrana (Tool, Frameless, StaysOnTop, WindowDoesNotAcceptFocus, TransparentForInput). **Na KWin Waylandu to ne radi:** prozor je pri otvaranju ukrao fokus, pao je ispod sljedećeg aktiviranog prozora, a KWin ga vidi kao normalan prozor, pa bi ga naša aplikacija mogla pokušati fokusirati. Sve je provjereno preko KWina.
- **Odluka:** koristi se ugrađeni KWin efekt **"Dim Inactive"** (`diminactive`), koji zatamni sve prozore osim aktivnog. Nema crtanja i nema novih prozora.
  - Efekt se uključuje preko D-Bus-a (`org.kde.KWin /Effects loadEffect`) samo dok `app.main` radi. Ne zapisuje se u korisnikove postavke (`kwinrc` ostaje nepromijenjen, provjereno).
  - Na izlazu se isključuje **samo ako ga je uključio `app.main`**. Ako ga korisnik već koristi, ostaje kako je bio (provjereno).
  - Isključuje se i na Ctrl+C i na `kill` (SIGTERM), provjereno. Nakon `kill -9` ostaje uključen do odjave ili do: `busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects unloadEffect s diminactive`.
  - Ima prekidač `highlight.dim_inactive` u `app/config.yaml`. Kod je u KDE backendu (`start_highlight` / `stop_highlight`). Na drugim platformama zasad nema isticanja.
- Vlastiti okvir ostaje ideja za platforme bez takvog efekta.

**Ideja za budućnost (Mateo):** zbog privatnosti bi dok OKOM radi samo on smio koristiti kameru, da nitko drugi ne može snimati korisnika sa strane. Tijekom razvoja to nije potrebno: sad se kamera namjerno dijeli s OBS-om preko `pw-v4l2`. U radu ide pod buduće značajke, kao prekidač u konfiguraciji.

99 testova prolazi.

### Dorade prebacivanja ekrana (prije Napretka I)

**Aplikacija prati promjene fokusa izvana**
- Dosad `app.main` nije znao kad korisnik sam klikne prozor na drugom ekranu ili napravi Alt+Tab. To je bilo poznato ograničenje iz koraka 3.
- Sad stalno učitana KWin skripta (`okom_focus`) javlja svaku promjenu aktivnog prozora (`workspace.windowActivated`), zajedno s ekranom na kojem je prozor. `ScreenDecider.set_current()` time drži stanje u skladu sa stvarnošću. Dwell prema ekranu koji je upravo dobio fokus se odbacuje.
- Kod za stalno učitane skripte (miš i fokus) spojen je u jednu klasu `_PersistentScript`: vlastita D-Bus veza, uklanjanje zaostale skripte nakon pada, potvrda primljenih poruka.
- Provjereno na sustavu: fokus prebačen izvana tamo i natrag oba je puta prepoznat ("focus moved to screen 1/0 outside OKOM"). Obje skripte se na izlazu uklone, a miš za `mock_gaze` i dalje radi.
- Ponašanje koje treba znati: ako korisnik klikne prozor na jednom ekranu, a dulje od dwella gleda drugi, fokus se vraća na ekran koji gleda. Upravo to aplikacija i treba raditi.

**Čišći ispis**
- MediaPipe pri učitavanju modela ispisuje pet bezopasnih C++ poruka (`Logging before InitGoogle`, `XNNPACK delegate`, `inference_feedback_manager`). Mjerenjem je utvrđeno da sve nastaju pri učitavanju, a nijedna tijekom obrade slika.
- Zato se samo za vrijeme učitavanja C-razinski stderr (fd 2) preusmjerava u privremenu datoteku. Ako učitavanje ne uspije, uhvaćeni tekst se ispiše kao greška. Ispisuje se tek nakon što je fd 2 vraćen, jer bi inače i sama poruka o grešci završila u datoteci (greška uočena pri pregledu koda, prije pokretanja).
- Prekidač `landmarks.quiet_native_logs` (zadano `true`).

102 testa prolaze.

### Uredno gašenje na SIGTERM i Ctrl+C

Pronađeno pri planiranju launchera, koji programe zaustavlja signalom SIGTERM:
- `gaze.main` i `gaze.calibration` na SIGTERM se nisu gasili uredno, pa postavka kamere nije bila vraćena. Sad SIGTERM radi isto što i Ctrl+C (`shared/signals.py`, zajedničko i za `app.main`).
- **Pad Qt-a pri prekidu kalibracije signalom** (segmentation fault u 3 od 16 pokušaja, s nasumičnim trenutkom prekida). Uzrok: Python obradi signal između bilo koje dvije naredbe u glavnoj niti, dakle i usred `paintEvent`, a gašenje Qt-a odatle ruši Qt-ov Wayland kod. Popravak: obrada signala samo postavlja zastavicu, a stvarno gašenje radi tajmer od 16 ms, izvan crtanja. Nakon toga je bilo 0 padova u 30 pokušaja, a s kamerom 12 od 12 prekida u raznim trenucima bez pada i uz vraćenu postavku kamere.
- Ako se kalibracija prekine dok se kamera još pokreće, nit kamere se sad uredno zaustavi prije izlaza.

### Launcher: jedan prozor za kalibraciju i pokretanje (`python -m okom`)

**Zašto:** dosad su trebala dva terminala i tri naredbe. Na novom računalu (npr. u učionici) ili za sudionika korisničkog testa to je nepraktično, a lako pokretanje je i samo po sebi tema komunikacije čovjeka i stroja. Ideja je Mateova.

**Kako radi**
- Mali prozor (PySide6, tekst na engleskom kao i vodič) prikazuje stanje: ekrane u protokolnom redoslijedu, backend za fokus, je li MediaPipe model preuzet i zadnju kalibraciju za upisani uvjet. Ako je kalibracija snimljena s drukčijim ekranima, prikazuje se upozorenje.
- Gumbi: **Calibrate** (vodič s točkama), **Start / Stop**, **Hide to tray** (ikona u traci sustava s izbornikom Show / Start / Quit). Kvačica **Share camera (OBS)** pokreće kameru kroz `pw-v4l2`.
- **Launcher samo pokreće postojeće programe** (`app.main`, `gaze.main`, `gaze.calibration`) kao zasebne procese, preko `QProcess`. Arhitektura s dva procesa i UDP-om ostaje ista, a svaki program i dalje radi i sam iz terminala.
- Gumbi su onemogućeni kad nemaju smisla: Start bez kalibracije, Calibrate dok program radi, jer oba trebaju kameru.
- **Stop** šalje SIGTERM, a nakon 5 s SIGKILL ako proces još radi. Ako se jedan od dva programa sam ugasi, launcher zaustavi i drugog, prikaže grešku i otvori log. Zatvaranje prozora zaustavlja sve i gasi launcher.
- Logovi oba procesa vide se u skrivenom prikazu "Show log" (zadnjih 1000 redaka, s oznakom `[app]` / `[gaze]` / `[calibration]`).
- Logika bez Qt-a (naredbe, zadnja kalibracija po uvjetu, opis starosti) je u `okom/commands.py` i ima testove.

Za uredno zaustavljanje launcher se oslanja na gašenje na SIGTERM (odjeljak iznad).

**Provjereno (launcher upravljan iz skripte, slike prozora pregledane):**
- Start pokreće oba procesa i uključuje zatamnjenje.
- Stop ih gasi, isključuje zatamnjenje i vraća postavku kamere.
- Calibrate s uvjetom bez snimanja: Start je onemogućen. Prekinuta kalibracija ništa ne sprema i vraća launcher u stanje mirovanja.

105 testova prolazi.

### Povratna informacija pri kalibraciji

**Problem (Mateo):** ako se tijekom kalibracije ne gleda pravi ekran ili kamera ne vidi lice, kalibracija se spremi, a greška se vidi tek kad `gaze.main` ne može naučiti model ili radi loše.

**Upozorenje uživo** (`gaze/overlay.py`, `gaze/session.py`)
- Nit kamere pamti kad je zadnji put vidjela lice. Ako lica nema dulje od `calibration.face_warning_s` (0,5 s), rub aktivnog ekrana postaje crven, a na dnu piše *"Can't see your face: face the camera and check the light"*. Korisnik problem vidi odmah i može ga ispraviti dok snimanje traje.
- Snimanje se ne prekida: uzorci bez lica se ionako ne koriste.
- Je li korisnik gledao **pravi** ekran ne može se pouzdano znati za vrijeme snimanja, jer model tada još ne postoji. Zato postoji ocjena na kraju.

**Ocjena kvalitete nakon snimanja** (`gaze.models.assess`, `gaze.calibration.record_quality`)
- Odmah nakon spremanja snimanje se ocijeni istom metodom kao `eval.screen_accuracy` (leave-one-point-out), s modelom iz konfiguracije. Rezultat se zapisuje u `meta.json` kao polje `quality`.
- Tri ishoda, s porukom koja kaže što napraviti:
  - **good** (≥ `calibration.good_accuracy`, 95 %): npr. *"screens told apart in 99.6 % of frames"*
  - **weak**: *"screens told apart in only 72 % of frames: they look too alike to the camera. Follow the dot on each screen and calibrate again"*
  - **unusable** (lice viđeno na manje od 2 točke nekog ekrana): *"face seen at only 0 of 15 points on screen 1 (eDP-1): look at that screen during its part…"*
  - Ako više od 20 % uzoraka nema lice, poruka dodaje *"check the light"*.
- Launcher uz kalibraciju prikazuje ocjenu u boji (zeleno, narančasto, crveno), a nakon kalibracije i poruku. **Start je onemogućen za neupotrebljivu kalibraciju.** Kod slabe kalibracije odluka je na korisniku.
- `gaze.main` za neupotrebljivu kalibraciju umjesto tracebacka javlja razlog i "calibrate again".

**Naknadno ocijenjena postojeća snimanja** (u `meta.json` dodano je samo polje `quality`, ostalo je provjereno nepromijenjeno):

| Snimanje | Ocjena |
| --- | --- |
| `20261110-204709_normal` | good, 99,6 % |
| `20261110-205000_naocale` | good, 99,8 % |
| `20261110-215841_normal` (snimljeno preko launchera) | good, **96,5 %** |

Treće snimanje je primjetno slabije od prvog u istim uvjetima: donji red monitora ima 86,7 %, a donji red laptopa 94,4 %. **Točnost dakle varira između kalibracija iste osobe**, za ~3 postotna boda. To je argument za prikaz ocjene u GUI-ju i nalaz za rad: jedna kalibracija nije dovoljna za pouzdan broj, treba ih više.

**Greška pronađena pri prvoj probi (Mateo: "ne da mi kalibrirati"):** nit za snimanje dobila je atribut `_started`, a to ime već interno koristi Pythonov `threading.Thread`. `start()` se zato srušio (`'float' object has no attribute 'is_set'`), pa kalibracija nije ni krenula. Ista vrsta greške dogodila se danas već jednom (`_stop`). Test nije pomogao jer je objekt stvarao zaobilazeći konstruktor.
- Popravak: atribut je preimenovan u `_ready_at`.
- **Novi test** čita imena atributa koje koriste metode klase `_Recorder` i provjerava da se nijedno ne poklapa s privatnim atributima klase `Thread`. Provjereno je da test pada kad se greška vrati.
- Nakon popravka kalibracija na sustavu prolazi do kraja, sprema se i dobiva ocjenu.

112 testova prolazi.

### Zapisivanje logova u datoteke

**Zašto (Mateo):** lakše traženje grešaka. Današnji pad kalibracije vidio se samo u terminalu, a iz launchera se ne bi vidio ni toliko.

**Kako radi** (`shared/logs.py`)
- Svaki program (`app`, `gaze`, `calibration`, `mock_gaze`, `feature_probe`, `launcher`) uz terminal piše i u vlastitu datoteku po pokretanju: `data/logs/<datum-vrijeme>_<program>.log`.
- Prvi redak datoteke je točna naredba. Svaki zapis ima datum, milisekunde, razinu, nit i modul.
- **Neuhvaćene greške**, i u glavnoj i u pozadinskim nitima, upisuju se s cijelim tracebackom prije nego program završi (`sys.excepthook`, `threading.excepthook`).
- Čuva se zadnjih 30 datoteka po programu, a starije se brišu.
- Ako se datoteka ne može napisati (npr. disk samo za čitanje), program radi dalje i samo to javi.
- Launcher ima gumb **Open logs** koji otvara mapu. U svoju datoteku zapisuje koje je procese pokrenuo i s kojim su izlaznim kodom završili.
- Dijagnostički alati (`detect`, `kde_wayland`, `camera`, `eval`) i dalje pišu samo u terminal.

**Privatnost:** logovi aplikacije sadrže **naslove prozora**, a oni mogu biti osobni (npr. ime razgovora). `data/` se nikad ne commita. Prije korisničkog testa treba odlučiti hoće li se naslovi u logu skrivati.

**Provjereno na sustavu:** `app` i `gaze` napisali su svoje datoteke, a namjerni pad (nepostojeća kalibracija) završio je u datoteci kao `CRITICAL uncaught exception` s cijelim tracebackom.

115 testova prolazi.

### Kalibracija: krivi ekran i pauziranje

**Problem (Mateo):** kalibracija je krenula na ekranu 0, a on je gledao ekran 1, i ništa se nije dogodilo. Upozorenje "nema lica" pokriva samo slučaj kad kamera ne vidi lice. Kad korisnik gleda krivi ekran, lice se vidi. Uz to je poruka bila sitna i pri dnu ekrana.

**a) Ekran koji se ne kalibrira pokazuje kamo gledati.** Sad preko sredine ima veliku strelicu prema pravom ekranu, izračunatu iz rasporeda ekrana ("↑ Look at the screen ABOVE"), umjesto sitnog sivog "Look at screen 0". Korisnik koji gleda krivi ekran vidi uputu baš tamo gdje gleda. Ovo ne treba nikakvo prepoznavanje i radi i pri prvoj kalibraciji.

**b) Prepoznavanje krivog ekrana uživo, uz model prethodne kalibracije**
- Na početku kalibracije uzima se najnovija kalibracija ocijenjena kao **good**, snimljena s istim ekranima. Prednost ima isti uvjet, a ako takve nema, uzima se bilo koja dobra (`pick_prior`). Slaba ili neupotrebljiva kalibracija se nikad ne koristi, jer bi se njezine greške činile kao korisnikove.
- Nit kamere za svaku sliku procijeni koji ekran korisnik gleda. Kao "krivi ekran" računa se samo pouzdana procjena (`conf ≥ 0,9`) koja traje barem 0,7 s (`WrongScreenDetector`), pa kratki pogled u stranu i nesigurno područje uz rub između ekrana nikad ne aktiviraju upozorenje.
- Tada **točka čeka** (`PlaybackClock`: vrijeme rasporeda stoji). Ekran koji korisnik gleda postaje crven ("You are looking at this screen. The dot waits for you."), a aktivni ekran piše "Paused: look at this screen".
- Uzorci od trenutka kad je korisnik skrenuo pogled (a ne tek od potvrde, 0,7 s kasnije) do nastavka izbacuju se iz snimanja. Pauze i izbačeni intervali bilježe se u realnom vremenu, a `label_samples` ih koristi da vremena snimanja preslika na raspored.
- Bez prethodne dobre kalibracije provjere nema. Tada pomažu (a) i ocjena kvalitete na kraju.

**c) Upozorenje "nema lica"** je sad veliko i na sredini ekrana. I tada točka čeka, jer su uzorci bez lica ionako beskorisni.

**Zaštita:** pauza dulja od `max_pause_s` (30 s), npr. kad korisnik ode, prekida kalibraciju s jasnom porukom. Bez toga bi vodič čekao zauvijek. Ovo je uočeno pri planiranju probe, prije nego se dogodilo.

**Usput:** odbrojavanje i brojač točaka bili su u gornjem lijevom kutu i preklapali su prvu točku mreže (vidi se na slici ekrana). Sad su na sredini, između gornjeg i srednjeg reda točaka, gdje točke nikad nema.

**Pronađeno testom:** uzorci snimljeni za vrijeme pauze bili su pridruženi točki na kojoj je raspored stao. Sad se izbacuju.

**Prekidači** (`gaze/config.yaml`, `calibration`): `pause_on_problems`, `wrong_screen_check`, `wrong_screen_after_s`, `wrong_screen_conf`, `max_pause_s`.

**Provjereno**
- Bez kamere: slike svih stanja (krivi ekran, nema lica, pauza) su pregledane. Pauza i izbacivanje imaju točna vremena (krivi pogled od 0,2 s, pauza od 0,9 s). Dugo čekanje prekida kalibraciju.
- S kamerom i prethodnim modelom: tijekom dijela za laptop provjera je uhvatila pogled na monitor ("looking at screen 0 instead of 1"). Točka je čekala 1,6 s i nastavila kad je korisnik pogledao laptop. Kvaliteta skraćene kalibracije bila je 98,3 %.

122 testa prolaze.

### Uvjet kalibracije kao padajući izbornik

- Polje za uvjet u launcheru je sad padajući izbornik u koji se može i pisati. Nudi unaprijed zadane uvjete (`normal`, `glasses`, `dim`, `bright`, `posture`) i sve uvjete koji već postoje u snimanjima (npr. `naocale`). Može se upisati i nova oznaka (mala slova, brojke, `_`, `-`). Nova oznaka se nakon kalibracije pojavljuje na popisu.
- Unaprijed zadani uvjeti su u `okom/commands.py` (`PRESET_CONDITIONS`).

123 testa prolaze.

### Koja se kalibracija koristi

**Prijedlog (Mateo):** ako je nova kalibracija lošija od prošle, ne uzimati je.

**Odluka:** slaba i neupotrebljiva kalibracija se ne uzima, ali starija se ne bira samo zato što ima višu ocjenu:
- Ocjena mjeri koliko se kalibracija slaže **sama sa sobom** (leave-one-point-out na vlastitim podacima). Ocjene različitih snimanja zato se ne mogu pošteno uspoređivati.
- Najnovija kalibracija najbolje odražava **sadašnje** svjetlo i držanje.
- Poštena usporedba bila bi provjera svih kalibracija na istim novim podacima (brza provjera s 5 točaka, plan za Fazu 2).

**Pravilo** (`gaze/selection.py`, jedno mjesto za `gaze.main`, launcher i provjeru krivog ekrana):
1. najnovija kalibracija ocijenjena kao **good** (snimanja iz vremena prije ocjenjivanja računaju se kao dobra);
2. ako za uvjet postoje samo slabe, uzima se najnovija slaba, uz upozorenje;
3. neupotrebljiva se nikad ne uzima.
- Modul čita samo `meta.json` (bez numpyja, kamere i MediaPipea), pa ga launcher koristi bez učitavanja gaze enginea.
- **Launcher predaje točnu kalibraciju** `gaze.main` preko `--recording`, pa se pokreće upravo ona koja je prikazana u prozoru. Uz nju piše i koje su novije preskočene i zašto ("newer one from today 22:24 is weak, not used").
- Poruka nakon kalibracije gleda **najnovije** snimanje, a ne odabrano. Bez toga bi slaba nova kalibracija (uz stariju dobru) bila prijavljena kao "aborted". Ovo je uočeno pri pregledu koda, prije pokretanja.

**Provjereno na stvarnim podacima:** snimanje `20261110-222408_normal` (Mateo, pri isprobavanju) ocijenjeno je kao slabo (91,8 %). `gaze.main --condition normal` ga je preskočio ("not using … rated weak") i uzeo `20261110-215841_normal`. Launcher je prikazao isto i pokrenuo `gaze.main --recording …215841_normal`.

**Za kasnije (u planu rada):** profili za korisnički test (`P01` + uvjet) s odabirom određenog snimanja u GUI-ju, te brza provjera s 5 točaka koja pošteno uspoređuje kalibracije.

131 test prolazi.

### X11 backend (dwm)

**Cilj:** prebacivanje fokusa pogledom na X11, prvo za dwm (tiling, dva monitora).

**Problem:** standardni način, poruka `_NET_ACTIVE_WINDOW`, u dwm-u ne daje fokus. dwm je samo označi kao "urgent". Zato `app/backends/x11.py` ima dvije metode (`x11.focus_method` u `app/config.yaml`):
- `ewmh`: poruka `_NET_ACTIVE_WINDOW`, za upravitelje koji je podržavaju.
- `pointer`: pokazivač miša se pomakne na sredinu ciljnog prozora (`XWarpPointer`). dwm fokusira prozor ispod pokazivača i bira njegov monitor. Prozori u tilingu se ne preklapaju, pa je cilj jednoznačan.
- `auto` bira `pointer` za dwm, a `ewmh` za ostale.

**Odbačeno:** simuliranje tipki `MODKEY+,` / `MODKEY+.` (`focusmon`). Treba ručno pratiti trenutni monitor (prazan monitor nema aktivan prozor), ne zna fokusirati određeni prozor i puca ako se promijene tipke.

**Detalji**
- Popis prozora iz `_NET_CLIENT_LIST` i `_NET_CLIENT_LIST_STACKING`, ekrani iz RandR-a (python-xlib, nova ovisnost jer je čisti Python).
- dwm prozore drugih tagova ne skriva, nego ih miče daleko izvan ekrana. Zato se prozor pridružuje ekranu s kojim se najviše preklapa, a prozori bez preklapanja se izbacuju.
- dwm zna isti klijent navesti dvaput u `_NET_CLIENT_LIST`, pa se popis deduplicira.
- Promjene fokusa izvan OKOM-a čitaju se preko `PropertyNotify` na `_NET_ACTIVE_WINDOW`.

**Ograničenja:** prazan monitor nema prozor u koji bi se pokazivač mogao pomaknuti, pa pogled na njega ništa ne radi. Pokazivač vidljivo skoči pri svakom prebacivanju. Na X11 nema isticanja aktivnog prozora ("Dim Inactive" je samo za KDE).

**Provjereno:** na stvarnom dwm-u s dva monitora (DP-2 i DP-0): popis ekrana i prozora, fokus na drugi monitor trajao je 11 ms, događaj fokusa javlja ispravan ekran, povratak na prvi prozor radi. Testovi za čistu logiku (pridruživanje ekranu, izbor metode) rade bez X poslužitelja. Cijeli tok s `app.main` i pogledom još nije isprobavan.

146 testova prolazi.

### Kalibracija na dwm-u: oba prozora na istom monitoru

**Pronađeno (Dominik, dwm, dva monitora):** kalibracija je pokazala "Look at the screen on the LEFT" na prednjem monitoru, a lijevi monitor je ostao običan desktop bez točaka. Točke su se zatim pojavile na prednjem monitoru.

**Uzrok:** dwm ne poštuje položaj koji prozor traži, nego svaki novi prozor stavlja na monitor koji ima pokazivač (`c->mon = selmon` u `manage()`). Oba preklopna prozora (`ScreenWindow`) završila su na prednjem monitoru, jedan preko drugog. Izmjereno: `okom calibration 0` i `okom calibration 1` bila su oba na `DP-2`. Brojanje ekrana i smjer strelice bili su ispravni.

**Popravak** (`gaze/overlay.py`, samo kad je Qt platforma `xcb`): prije prikaza svakog prozora pokazivač se pomakne na sredinu njegovog ekrana (`QCursor.setPos`), pa dwm odabere taj monitor. Nakon prikaza čeka se 150 ms u Qt petlji događaja, jer Qt šalje zahtjev za prikaz tek iz petlje. Pokazivač se na kraju vraća na staro mjesto.

**Zamka:** prvi pokušaj čekao je s `time.sleep()`. To ne radi, jer je prvi prozor još bio neprikazan kad se pokazivač pomaknuo na drugi monitor, pa su oba opet završila na istom. Čekanje mora biti u petlji događaja.

**Provjereno:** `run_overlay` na stvarnom dwm-u: `okom calibration 0` na `DP-0` (2560x1440), `okom calibration 1` na `DP-2` (3840x2160), pokazivač vraćen na isto mjesto. Cijela kalibracija s kamerom još nije ponovno pokrenuta. 146 testova prolazi.

### Ekrani jedan pokraj drugog (model gleda yaw, ne pitch)

**Pronađeno (Dominik):** kalibracija s monitorom ispred i drugim lijevo dala je ocjenu WEAK (52,4 %), iako su točke slijeđene. Dosad dokumentirani i mjereni postav (Mateo) je laptop dolje i monitor gore, pa je zadani model **prag na pitchu** (nagib glave gore-dolje). Pri gledanju ulijevo glava se ne naginje, nego okreće.

**Uzrok (mjereno na snimanju `20261116-191329_normal`, 525 uzoraka, slaba svjetlost i naočale):**

| Značajka | Lijevi (ekran 0) | Prednji (ekran 1) | d′ |
| --- | --- | --- | --- |
| pitch | 15,2° | 15,8° | **0,12** |
| yaw | 33,2° | −2,8° | **4,16** |

| Model | Točnost (leave-one-point-out) |
| --- | --- |
| prag na pitchu | 52,4 % (nasumično) |
| prag na yawu | 100 % |
| logreg [head] | 99,6 % |

Dakle slaba ocjena nije bila (samo) zbog svjetla: model je gledao krivu os.

**Popravak:** `model.threshold_feature` u `gaze/config.yaml` (`auto` | `pitch` | `yaw`). `auto` odlučuje po rasporedu ekrana spremljenom uz snimanje (`gaze/models.py: threshold_feature`, pravilo je isto kao za strelice, `gaze/targets.py: layout_axis`): ekrani jedan iznad drugog → pitch, jedan pokraj drugog → yaw. Mateov postav i dalje koristi pitch. Raspored se čita sam, korisnik ga ne mora upisivati. `eval.screen_accuracy` sad uspoređuje i `threshold(yaw)`.

**Ograničenja**
- Točnost je izmjerena unutar jednog snimanja (leave-one-point-out), što je optimistično. Provjera između dva snimanja (jedno za treniranje, drugo za test) još nije napravljena.
- Prag radi samo za dva ekrana. Tri ili više ekrana, ili dijagonalni raspored (npr. jedan lijevo i jedan gore), traže `logreg`, što nije mjereno.
- Okret glave ~35° mogao bi kod nekih korisnika izgubiti lice. Na ovom snimanju lice je bilo u svim uzorcima.
- Za kasnije: upit korisniku o fizičkom rasporedu monitora, ako se razlikuje od onog u postavkama sustava.

151 test prolazi.


### Launcher: Stop je ubijao kalibraciju pokrenutu odmah nakon njega

**Pronađeno (Mateo, 17.11.):** Start, Stop, pa odmah Calibrate. Nakon oko 4 s launcher javlja "Calibration failed (exit code 9)", a u logu kalibracije nema nikakve greške.

**Uzrok:** Stop šalje SIGTERM i postavlja timer od 5 s koji ubija (SIGKILL) procese koji se nisu ugasili. Timer je gledao procese koji rade **u trenutku kad istekne**, a ne one koje je Stop gasio. App i gaze ugasili su se za pola sekunde, a kalibracija pokrenuta sekundu kasnije bila je jedini pokrenuti proces kad je timer istekao, pa ju je ubio. Kod 9 je SIGKILL. Iz logova: Stop u 19:16:12,7, Calibrate u 19:16:14,3, kraj kalibracije u 19:16:18,1.

**Posljedica:** ubijena kalibracija nije stigla vratiti postavku kamere `exposure_dynamic_framerate` (ostala je 0).

**Popravak:** `kill_later()` u `okom/launcher.py` pamti procese koje Stop gasi i ubija samo njih. Ubijanje se sad zapisuje i u log datoteku, a ne samo u prozor launchera.

**Provjereno:** test `tests/test_launcher_stop.py` sa stvarnim procesima: proces pokrenut nakon Stopa preživi timer, a onaj koji se nije ugasio bude ubijen. 153 testa prolaze.

### Točka pogleda unutar ekrana i točka na ekranu

**Cilj:** osim ekrana procijeniti i **gdje na ekranu** korisnik gleda, te to prikazati točkom preko ekrana. Prof je na pregledu predložio prikaz onoga što sustav vidi. Točka je ujedno prvi korak prema prebacivanju po prozorima.

**Podaci:** nova kalibracija nije potrebna. Svako snimanje već ima 15 točaka po ekranu s poznatim položajem (`x`, `y`), pa se model uči iz postojećih snimanja. Protokol se ne mijenja, jer `x` i `y` već postoje (dosad su uvijek bili 0,5).

**Mjerenje** (`python -m eval.point_accuracy`, 7 snimanja, ekrani 1920×1080, promašaj u pikselima po slici, prije zaglađivanja u `app/`):

| Model [značajke] | Unutar snimanja (leave-one-point-out) | Između snimanja (uči na jednom, testiraj na drugom, 30 parova) |
| --- | --- | --- |
| uvijek sredina (donja granica) | 650 px | 608 px |
| ridge [glava] | 227 px | 440 px |
| **ridge [glava + oči]** | **207 px** | **428 px** |
| ridge s kvadratnim članovima [glava + oči] | 190 px | 432 px |
| ridge [glava + oči + položaj glave] | 147 px | **1055 px** (najgori par 4275 px) |
| MLP [glava + oči] | 321 px | – |
| ridge [samo oči] | 414 px | 563 px |

**Odluka:** zadani model je **ridge na glavi i očima, jedan po ekranu** (`point` u `gaze/config.yaml`).
- Značajke položaja glave (`head_x/y/z`, razmak očiju) najbolje su unutar jednog snimanja, ali između snimanja su daleko najgore. Svaki put sjediš malo drugačije, a model to pogrešno uči kao smjer pogleda. Bez testa između snimanja odabrali bismo krivi model.
- Kvadratni članovi i MLP nisu bolji od običnog ridgea, a imaju samo 14 točaka za učenje po ekranu.
- Samo oči su loše: šarenica je za web kameru premala i šumna.

**Što to znači:** unutar iste sesije točka promaši oko 200 px (oko 11 % širine ekrana), a sa starom kalibracijom oko 430 px (oko 22 %). To je dovoljno za "lijeva ili desna polovica ekrana" i velike prozore, ali ne za sitne gumbe. Prije prebacivanja po prozorima vrijedi kalibrirati u istoj sesiji. Brza rekalibracija u 5 točaka iz plana ovime dobiva jasan razlog.

**Izvedba**
- `gaze/models.py`: `PointPredictor`, `train_point_predictor`, `point_leave_one_point_out`. `x` i `y` šalju se samo kad je ekran siguran, inače ostaju 0,5. Rezultat je ograničen na 0–1.
- `gaze/main.py`: šalje svaku poruku i na `udp.monitor_port` (5556). Slanje na port na kojem nitko ne sluša ništa ne kvari (test).
- `gaze/monitor.py` (`python -m gaze.monitor`, u launcheru kvačica **Show gaze dot**) je poseban proces koji samo sluša, pa njegov pad ne dira engine ni `app/`. Ima jedan proziran prozor po ekranu. Narančasta točka znači siguran ekran, a siva kružnica nesiguran (na zadnjem sigurnom mjestu). Bez lica ili bez poruka točke nema. S `--csv` sprema poruke u `data/gaze/` za kasnija mjerenja.
- Na Linuxu prozor ide preko X11 (XWayland), kao override-redirect. Upravitelj prozora ga ne vodi, pa je uvijek na vrhu, ne prima klikove ni fokus, KWin ga ne zatamnjuje i `app/` ga ne vidi kao prozor za fokus. Na Waylandu Qt to ne može.
- Launcher: ako se ugasi samo točka, aplikacija i engine rade dalje.

**Provjereno**
- Točka se crta na točnom mjestu: lažne poruke za `x = 0,25`, `y = 0,5` na gornjem monitoru, provjereno snimkom ekrana.
- KDE backend ne vidi prozor točke (`python -m app.backends.kde_wayland`).
- `gaze.monitor` se uredno gasi na SIGTERM (5 od 5).
- `gaze.main` s modelom točke i dalje radi na 29,9 FPS. Kamera se nakon gašenja vraća u početno stanje.
- Točka uživo s licem tek treba isprobati.
- 162 testa prolaze.

**Pregled koda prije mergea** našao je 7 stvari. Sve su popravljene:
- Launcher je grešku "monitor stopped" odmah prebrisao porukom "Running…" (falio je `return`).
- Uz izvezen `QT_QPA_PLATFORM=wayland` ili bez XWaylanda, točka bi postala običan Wayland prozor preko cijelog ekrana, pa bi joj `app/` mogao dati fokus. Sad je na Linuxu uvijek X11, a bez X11 točka odbija pokretanje uz jasnu poruku. Provjereno uživo s `QT_QPA_PLATFORM=wayland`: KDE backend je i dalje ne vidi.
- `eval.point_accuracy` se rušio, ili tiho davao NaN, na snimanju bez lica na jednom ekranu. Takva snimanja sad se preskaču uz poruku.
- Pošiljatelj broji poruku kao poslanu samo ako je stigla barem na jedan port, a grešku javlja za svaki port posebno.
- CSV se piše redak po redak, pa i kad se točka sruši ostaju svi redovi.
- Vrijeme nestajanja točke i njezina veličina premješteni su u `gaze/config.yaml` (`monitor`).

166 testova prolazi.

### Prebacivanje po prozorima (prozor ispod točke pogleda)

**Cilj:** fokus dobiva prozor u koji korisnik gleda, a ne više samo gornji prozor ekrana. Ovo je bio cilj Spajanja 2, a sad je moguće jer `gaze.main` šalje točku pogleda (`x`, `y`).

**Način rada** (`target.mode` u `app/config.yaml`, `python -m app.main --mode window`, u launcheru kvačica **Focus window under gaze**):
- `screen` (zadano, kao dosad): gornji prozor ekrana u koji se gleda.
- `window`: najgornji prozor ispod točke pogleda.

**Mrtva zona:** točka promaši oko 200 px, pa je uz granicu između dva prozora odgovor slučajan. Točka se ne računa ako bi je pomak od `dead_zone_px` (zadano 100 px) u bilo kojem od četiri smjera stavio u drugi prozor ili na prazan desktop. Pomaci koji izlaze s ekrana se ne gledaju, pa rubovi ekrana nisu mrtvi. Isto pravilo pokriva prozore jedan pokraj drugog i prozor preko prozora, bez posebnih slučajeva.

**Odluka:** ista pravila kao za ekrane (dwell 0,4 s, pauza 0,8 s, razmak). Logika je sad općenita (`DwellDecider`), a meta je indeks ekrana ili ID prozora. Uzorak u mrtvoj zoni preskače se kao treptaj: ne pomiče dwell niti ga ponovno pokreće. Zato prelazak pogleda preko granice ne briše već skupljeno vrijeme.

**Popis prozora:** čita se iz backenda najviše svakih 0,5 s (`refresh_s`) i odmah nakon svake promjene fokusa, a ne za svaki od 30 uzoraka u sekundi. Iz tog popisa odluka zna i koji je prozor aktivan, pa radi i kad backend ne javlja promjene fokusa.

**Provjereno**
- Testovi s lažnim prozorima: polovice ekrana, mali prozor preko velikog, prazan desktop, rubovi ekrana.
- Cijela petlja s lažnim backendom: kratak pogled ne prebacuje, granica ne prebacuje, a pravi pogled prebacuje na desnu polovicu pa na mali prozor na drugom ekranu.
- Mapiranje na stvarnom popisu prozora s KDE-a, bez mijenjanja fokusa: sredina monitora daje Firefox, sredina laptopa VS Code, a donji panel ništa.
- S kamerom tek treba isprobati.
- 174 testa prolaze.

### Točnost po rasporedu prozora (`eval.window_accuracy`)

**Povod (Mateo):** prebacivanje po prozorima radi solidno, ali lošije kad su prozori jedan ispod drugog (pola ekrana + dvije četvrtine).

**Alat:** `python -m eval.window_accuracy` pušta snimanja kalibracije kroz pravi način rada po prozorima: točka iz modela `gaze.main` (leave-one-point-out), pa `app.mapping.window_under_gaze`, pa dwell iz `app/config.yaml`. Svaki ekran se dijeli na isti raspored. Za svaku točku kalibracije (0,6 s gledanja) bilježi se je li fokus otišao u pravi prozor, u krivi, ili ga nije bilo. Točke bliže granici od najveće mrtve zone (150 px) izostavljene su u svim retcima, pa retci uspoređuju iste točke. Ekran se uzima kao poznat.

**Pronađena greška:** pogled skroz do desnog ili donjeg ruba model ograniči na točno 1,0. `gaze_pixel` je to pretvarao u piksel tik izvan ekrana, gdje nema prozora. Zbog toga je 6–9 % slika bilo "ničije". Sad 1,0 znači zadnji piksel ekrana. S tim popravkom raspored jedan pokraj drugog skočio je s 91 % na 97 % točno.

**Kapci za okomiti smjer:** kad se gleda dolje, kapci se spuštaju. Blendshapeovi treptaja ispod praga treptaja (`blink_right`, `blink_left`) zato nose informaciju o okomitom smjeru, koju šarenica u web kameri slabo hvata. Novi skup značajki `head+eyes+lids` postao je zadani za točku. Provjereno i između snimanja, zbog lekcije s položajem glave:

| Značajke točke | Unutar snimanja | Između snimanja | Jedan ispod drugog: krivo | Četvrtine: krivo |
| --- | --- | --- | --- | --- |
| glava + oči | 201 px | 405 px | 4 % | 3 % |
| **glava + oči + kapci** | **195 px** | **392 px** | **0 %** | **0 %** |

**Rezultat** (8 snimanja, mrtva zona 100 px, dwell 0,4 s, po točki kalibracije):

| Raspored na svakom ekranu | Svježa kalibracija: točno / krivo / bez odluke | Stara kalibracija (drugo snimanje): točno / krivo / bez odluke |
| --- | --- | --- |
| 2 jedan pokraj drugog | 96 / 0 / 4 % | 85 / 10 / 5 % |
| 2 jedan ispod drugog | 92 / 0 / 8 % | 76 / 9 / 15 % |
| 3 stupca | 92 / 1 / 7 % | 71 / 14 / 15 % |
| pola + 2 jedan ispod drugog | 93 / 0 / 7 % | 75 / 13 / 12 % |
| 4 četvrtine | 87 / 0 / 13 % | 65 / 15 / 20 % |

**Zaključci**
- Sa svježom kalibracijom krivi fokus je gotovo nula. Okomiti rasporedi češće ne odluče (8–13 %), ali ne griješe.
- **Najveći uzrok krivog fokusa je stara kalibracija** (9–15 % krivo), a ne model. Između dana se mijenja kako se sjedi, pa točka dobije stalni pomak. Brza rekalibracija u 5 točaka iz plana mogla bi ispraviti upravo taj pomak, pa je ona sljedeći najvažniji korak.
- Mrtva zona od 100 px je dobar kompromis: s 0 px ima do 7 % krivih slika, a sa 150 px raste broj neodlučenih.
- Ograničenje: mreža 5×3 ima samo tri reda (8 %, 50 %, 92 % visine), pa za rasporede jedan ispod drugog ostaju samo gornji i donji red. Teški slučaj, gledanje blizu granice, slabo je zastupljen. Mreža 5×5 dala bi i više točaka za učenje okomitog smjera i pošteniju provjeru.
- Unutar jednog prozora (split view u Konsoli, VS Codeu) sustav vidi samo jedan prozor, pa OKOM dijelove ne razlikuje. Zapisano za kasnije.

177 testova prolazi.

### Brza rekalibracija u 5 točaka

**Povod:** `eval.window_accuracy` je pokazao da krivi fokus dolazi uglavnom od **stare kalibracije**: 9–15 % krivo, a sa svježom 0 %. Između dana se mijenja kako se sjedi, pa model dobije stalni pomak.

**Mjerenje prije gradnje** (8 snimanja, 42 para stara → nova; od novog snimanja 5 točaka po ekranu služi za ispravak, a preostalih 10 za test):

| Način | Promašaj točke | 2 jedan pokraj drugog | 2 jedan ispod drugog | 4 četvrtine (točno / krivo) |
| --- | --- | --- | --- | --- |
| stara, bez ispravka | 384 px | 84 / 11 % | 79 / 9 % | 65 / 17 % |
| pomak (prosječna razlika na 5 točaka) | 284 px | 94 / 1 % | 87 / 4 % | 80 / 3 % |
| afino po osi (nagib + pomak) | 282 px | 94 / 1 % | 87 / 4 % | 80 / 3 % |
| **ponovno učenje: stara + 5 novih točaka** | **218 px** | 92 / 2 % | 90 / 4 % | 81 / 3 % |
| potpuno svježa (15 točaka) | 166 px | 96 / 0 % | 94 / 0 % | 89 / 0 % |

**Odluka:** ponovno učenje na staroj i novoj snimci zajedno. Najbolje je po promašaju, a najjednostavnije, jer nema posebnog modela ispravka. Nove točke ponavljaju se toliko puta da zajedno teže koliko cijela stara snimka (`gaze/models.py: with_quick`). Uči se i ekran i točka, pa se ispravlja i prag za ekran.

**Izvedba**
- `python -m gaze.calibration --condition normal --quick` (u launcheru gumb **Quick calibrate**) pokazuje samo 4 kuta i sredinu na svakom ekranu, oko 16 s. Brojevi točaka ostaju isti kao u punoj mreži (`gaze/targets.py: quick_numbers`).
- Brza snimka sprema se kao obična, s `"quick": true` i `"base": <ime pune kalibracije>` u `meta.json`. Nije kalibracija sama za sebe: `choose()` je nikad ne bira kao osnovnu, a uz osnovnu se koristi najnovija upotrebljiva brza snimka za nju (`quick_for`). Nova puna kalibracija tako sama "zaboravi" staru brzu.
- Prije snimanja se provjerava da osnovna kalibracija postoji i da su ekrani isti. Inače program odbije i savjetuje punu kalibraciju.
- Nakon snimanja ocjena kaže koliko je stara kalibracija promašivala na novim točkama ("off by about N px today; corrected"). Brza snimka je neupotrebljiva ako na nekom ekranu lice nije viđeno na barem 3 točke.
- `gaze.main` sam pronađe brzu snimku za kalibraciju koju koristi (prekidač `calibration.use_quick`). Launcher pokazuje "corrected by a quick calibration …".
- `eval.*` i provjera krivog ekrana gledaju samo pune kalibracije (`list_recordings(quick=False)`, `pick_prior`).

**Provjereno:** testovi za odabir točaka, raspored, izbor kalibracije (brza nikad nije osnovna, nova puna je poništava), ponovno učenje (na sintetičkom korisniku koji danas sjedi 4° niže promašaj pada više od 40 %), ocjenu i popis snimanja. Launcher se pokreće s gumbom. S kamerom tek treba isprobati. 184 testa prolaze.

**Proba uživo (Mateo, 1.12. navečer):**
- Brza kalibracija `20261201-210308_normal` (179 slika, sve s licem) javila je da je današnja puna kalibracija promašivala za oko 244 px. `gaze.main` ju je pokupio ("correcting 20261201-191939_normal with the quick recalibration …").
- Način rada po prozorima: 8 prebacivanja između Konsole i VS Codea, 15–85 ms nakon odluke.

**Pronađena greška: isti prozor fokusiran dvaput** (VS Code u 21:04:14,6 pa opet u 21:04:15,4).
- **Uzrok:** odmah nakon našeg prebacivanja popis prozora se ponovno čita, a KWin još neko vrijeme javlja stari aktivni prozor. Odluka je to shvatila kao da je korisnik sam vratio fokus, pa je nakon pauze (0,8 s) prebacila ponovno.
- **Popravak:** nakon vlastitog prebacivanja popisu se ne vjeruje dok ne pokaže novi prozor kao aktivan, najdulje 1 s (`_SETTLE_S`).
- **Test:** lažni backend koji promjenu fokusa pokaže tek nakon 0,9 s. Stari kod je prebacio 4 puta, novi jednom.

### Kalibracija 5×5 umjesto 5×3

**Snimanje:** `20261201-210611_grid5`, jedna puna kalibracija 5×5 (25 točaka po ekranu, 897 slika, sve s licem). Iz nje su uspoređena dva modela na **istim** testnim točkama, leave-one-point-out. Jedan se uči samo na redovima 8 %, 50 % i 92 % (kao 5×3), a drugi na svih 5 redova.

| Model uči na | Promašaj točke | Redovi 29 % i 71 % (5×3 ih ne vidi) | Jedan ispod drugog | Pola + 2 | Četvrtine |
| --- | --- | --- | --- | --- | --- |
| 3 reda (5×3) | 176 px | 194 px | 92 % | 94 % | 91 % |
| 5 redova (5×5) | 153 px | 152 px | 95 % | 97 % | 94 % |

Krivih prozora nema ni u jednom slučaju. Okomita greška je gotovo ista (92 prema 88 px), a dobitak dolazi od više točaka za učenje općenito. To je **jedno snimanje iz jedne sesije**, pa je dokaz slabiji od mjerenja na 8 snimanja. Cijena je puna kalibracija od oko 56 s umjesto 36 s. Brza kalibracija ostaje 5 točaka po ekranu.

185 testova prolazi.

**Odluka (Mateo):** zadana mreža je sada **5×5** (`calibration.grid_rows: 5`). Puna kalibracija radi se rijetko, a za svaki dan postoji brza od 16 s, pa 20 s više jednom vrijedi 3 boda. 6×5 nije uzeto: šesti stupac pomaže samo vodoravno, gdje je točnost već 96–100 %, a nije ni izmjereno. Stare kalibracije 5×3 i dalje rade, a brza kalibracija ih ispravlja, jer kutovi i sredina leže na istim mjestima u obje mreže. Lažne kalibracije u testovima sad imaju vlastitu mrežu 5×3, neovisnu o zadanoj.

### Pregled koda prije mergea (prebacivanje po prozorima i brza kalibracija)

Pregled je našao 10 stvari. Sve su provjerene. Važne su dvije:

**1. Kapci nakon treptaja.** One Euro filter zaglađuje cijeli vektor značajki, pa i kapke, a oznaka treptaja dolazi iz sirovih značajki. Nekoliko slika nakon treptaja zato više nije označeno kao treptaj, a zaglađeni kapci još izgledaju zatvoreno. Model točke, koji treptaje nikad nije vidio, tada spušta točku prema dnu. Izmjereno na snimanjima uz zaglađivanje kao uživo: 0,1 % slika, do 100 ms nakon treptaja. **Popravak:** kapci ostaju sirovi (`gaze/main.py: smooth_features`), kao i u učenju.

**2. Loša brza kalibracija ocijeni se kao dobra.** Ako korisnik na nekim od 5 točaka gleda krivo mjesto, snimka je "good" i tiho kvari kalibraciju. Izmjerene su dvije provjere na 42 para snimanja, uz umjetno pokvarenu brzu snimku (na dva kuta oči gledaju sredinu):
- ostatak nakon ispravka (svaka brza točka predviđena iz osnove i ostale četiri): ispravne do 1222 px, pokvarene od 1147 px;
- odstupanje točke od zajedničkog pomaka: ispravne do 1136 px, pokvarene 929–1000 px. Svaka granica odbacila bi 30–75 % ispravnih brzih kalibracija.

**Zaključak:** s 5 točaka nije moguće pouzdano razlikovati "danas sjedim drugačije" od "gledao sam krivo mjesto", jer se kod promjene držanja mijenja i mjerilo, a ne samo pomak. Provjera se ne dodaje, a ograničenje se navodi u radu. Zaštite već postoje tijekom snimanja: točka čeka bez lica i kod krivog ekrana. Loša brza kalibracija lako se zamijeni novom (16 s) ili punom, a `calibration.use_quick: false` je potpuno isključuje.

**Sitnice, sve popravljene**
- Mrtva zona je provjeravala samo 4 smjera na punoj udaljenosti. Promašivala je kut prozora po dijagonali i prozor uži od mrtve zone. Sad provjerava 8 smjerova na pola i na punoj udaljenosti.
- Dwell je ubrajao vrijeme provedeno na granici ili desktopu: dvije slike na prozoru B, pa 0,4 s na granici, pa jedna slika na B prebacivale su fokus. Sad se dwell za to vrijeme pauzira.
- Kad backend ne odgovara, popis prozora se ponovno čita tek nakon `refresh_s`, a greška se zapisuje jednom u 10 s, ne 30 puta u sekundi.
- Tipfeler u `app/config.yaml` više ne ruši launcher prije otvaranja. Greška se zapiše, a javi je `app.main` na Startu.
- Launcher više ne kaže "corrected by a quick calibration" kad je `use_quick: false`.
- Kad za uvjet postoji samo brza snimka (osnova obrisana), poruka je sad "nema kalibracije", a ne "sve su neupotrebljive".
- Težina brze snimke računa se po ekranu, kao što je i izmjerena.
- Vrijeme čekanja nakon vlastitog prebacivanja je u configu (`target.settle_s`).

191 test prolazi. Modeli s brzom kalibracijom uče se bez greške i na pravim snimkama.

### Pauza kad nije jasno tko je korisnik (više lica u kadru)

**Problem:** MediaPipe traži do 2 lica, a `gaze` računa pogled iz većeg, tj. bližeg kameri. Kad netko sjedne pokraj korisnika ili se nagne do ekrana, lica su slične veličine. "Veće" lice tada može skakati s jednog na drugo, pa fokus ode kamo gleda netko drugi.

**Pravilo:** ako je drugo lice barem `users.other_face_ratio` (60 %) veličine najbližeg, mjereno razmakom zjenica, ne zna se tko je korisnik. `gaze` tada šalje `screen: null`, `conf: 0` (lice je tu, ali nema procjene). `app/` takve poruke već preskače, pa se fokus ne mijenja ni dwellom ni tipkanjem, a protokol i `app/` ostaju isti. Pauza traje još `hold_s` (0,5 s) nakon što drugo lice nestane, jer MediaPipe zna drugo lice izgubiti na jednu sliku. Početak i kraj pauze zapisuju se u log jednom, a statusni redak broji pauzirane slike (`paused`).

**Zašto omjer veličine, a ne "bilo koje drugo lice":** osoba daleko iza korisnika ili fotografija na zidu imaju puno manje lice. Korisnik je tad i dalje jasno najbliži, a pauza na svako lice mogla bi trajati stalno.

**Prekidač:** `users.pause_when_unclear` (pravilo za robusnost: mjeriti s pauzom i bez nje).

**Ograničenje:** pauza ne prepoznaje *tko* je korisnik. Ako on ode, a netko sjedne na njegovo mjesto, sustav nastavlja s pogledom te osobe. Pravo prepoznavanje lica nije u scopeu (teška ovisnost, biometrijski podatak). Lagani "potpis lica" iz MediaPipe točaka planiran je kao eksperiment, ako se na drugoj osobi pokaže da je pouzdan.

**Provjereno:** testovi s lažnim licima (bliski kolega, daleka osoba, tri lica), "rep" pauze, logiranje jednom, i da pauzirana poruka nikad ne pomiče fokus. Uživo dok je korisnik sam u kadru: nema pauze, 29,9 FPS. S dva lica tek treba isprobati. 194 testa prolaze.

**Proba uživo s dvije osobe (14.12., Mateo i druga osoba, način prozora):**
- Druga osoba sjedne pokraj korisnika, otprilike jednako blizu kameri: `gaze paused`. Kad ode: `gaze resumed`. Dok je sjedila pokraj, fokus se nijednom nije pomaknuo.
- Dok je sjedila pokraj, pauza je nekoliko puta popustila na 1–4 s (MediaPipe na trenutak izgubi drugo lice ili je ono, kad se okrene, ispod 60 %). Tada `gaze` šalje pogled bližeg lica, tj. korisnika, pa to ne šteti.
- Osoba koja stoji iza korisnika izazvala je dvije kratke pauze (1 i 3 s) dok je bila bliže. Daleko iza MediaPipe njeno lice ne nalazi ili je premalo, pa pauze nema.
- S dva lica kamera drži 30 FPS, a MediaPipe treba 13–18 ms po slici (sam korisnik: 12–14 ms).

### Alat za korisnički test: zadatak, izvještaj i dokumenti

**Zadatak** (`python -m eval.task --participant P01 --condition mouse|dwell|typing`) ima dva prozora, lijevi i desni: jedan pokraj drugog, ili po jedan na svakom ekranu (`--layout screens`). Svaki pokus prikaže kratku riječ u jednom prozoru, a u drugom strelicu prema njemu. Sudionik prebaci fokus metodom koja se testira i upiše riječ. Prve 3 riječi su vježba, slijedi jasna pauza s odbrojavanjem, pa 20 pravih. Oko četvrtine pokusa ostaje u istom prozoru, pa je svako prebacivanje u njima sigurno neželjeno.

**Mjeri se po pokusu:**
- vrijeme do fokusa u pravom prozoru;
- vrijeme do prvog točnog slova i do kraja riječi;
- slova u krivom prozoru (greške fokusa);
- tipfeleri u pravom prozoru (greške tipkanja, odvojeno od fokusa);
- neželjena prebacivanja.

Sprema se samo to, u `data/study/<šifra>_<uvjet>_<vrijeme>.csv`. Upisani tekst se ne sprema, a šifra mora biti oblika `P01`, pa se ime odbija.

**Izmjene nakon Mateove probe (mišem, 2 × 5 riječi):**
- Točna slova su zelena, a krivo je crveno i mora se obrisati Backspaceom prije nastavka, kao u pravom tipkanju. Backspace bez crvenog slova briše zadnje zeleno.
- Jasna pauza između vježbe i pravog testa ("Practice done – now comes the real test: 20 words", pa odbrojavanje), jer oznaka "practice" nije bila dovoljno uočljiva.
- **Greška:** Backspace, Enter i strelice brojali su se kao tipfeleri (jedan tipfeler s ispravkom brojao se dvaput). Sad se broje samo slova.
- **Greška u mjerenju:** klik tijekom pauze brojao se kao neželjeno prebacivanje zadnjeg pokusa, a sljedeći pokus je zato pokazivao vrijeme do fokusa 0,0 s. Sad se promjene fokusa između gotove riječi i sljedeće ne broje nikome. Pokus u kojem je fokus već bio u cilju, iako je trebalo prebacivanje, dobiva oznaku `prefocused`, a izvještaj ga izbacuje iz vremena prebacivanja.

**Prvi podaci, miš (Mateo, nisu dio testa):** vrijeme do fokusa 0,4–1,6 s, riječ gotova za 1,2–2,9 s, nula slova u krivom prozoru.

**Izvještaj** (`python -m eval.study_report`) daje jedan red po sudioniku i uvjetu, a zatim po uvjetu medijan preko sudionika, pa svaka osoba vrijedi jednako. Sadrži:
- medijan vremena do fokusa, samo za pokuse u kojima je trebalo prebacivanje;
- medijan vremena do riječi;
- slova u krivom prozoru po pokusu;
- neželjena prebacivanja po minuti pokusa.

Vježba i nedovršeni pokusi se ne broje. Koriste se medijani, da jedan rastreseni pokus ne pomakne rezultat.

**Dokumenti** (`docs/korisnicki-test/`):
- protokol: tijek, tekst za sudionika, redoslijed uvjeta mijenjan po sudionicima kroz svih 6 permutacija, što ako nešto zapne, što se gdje bilježi;
- SUS upitnik na hrvatskom, s bodovanjem;
- obrazac informiranog pristanka: što se bilježi (bez slika i videa, bez upisanog teksta, pod šifrom), čuvanje do 28. 2. 2027., dobrovoljnost, odustajanje i brisanje.

202 testa prolaze.
### Usporedba modela za ekran: kNN i MLP

**Pitanje:** jesu li fleksibilniji modeli bolji od jednog praga na nagibu glave? Uspoređeni su kNN (15 susjeda) i mali MLP (16 neurona), na glavi te na glavi i očima, uz postojeće modele (`eval.screen_accuracy`, 9 snimanja, ekrani jedan iznad drugog).

| Model [značajke] | Unutar snimanja: prosjek / najgore | Između snimanja (72 para): prosjek / najgori par |
| --- | --- | --- |
| **prag [nagib]** (zadano) | 98,4 / 91,8 % | **98,1 / 86,1 %** |
| logreg [glava] | 98,5 / 93,7 % | 94,2 / 63,7 % |
| logreg [glava + oči] | 98,0 / 93,7 % | 94,3 / 69,0 % |
| logreg [glava + oči + kapci] | 98,3 / 95,3 % | 93,9 / 62,5 % |
| logreg [glava + oči + položaj] | 99,3 / 96,7 % | 74,0 / 42,9 % |
| MLP [glava] | 97,5 / 91,4 % | 93,2 / 61,9 % |
| MLP [glava + oči] | 97,0 / 92,0 % | 93,3 / 70,0 % |
| kNN [glava] | 94,6 / 86,3 % | 92,1 / 63,9 % |
| kNN [glava + oči] | 94,8 / 85,9 % | 92,2 / 68,2 % |

**Zaključak:** zadani model ostaje **prag na nagibu glave**. Unutar snimanja svi modeli s glavom daju 95–99 %. Između snimanja jedan prag je jasno najbolji (98,1 %, a ostali 92–94 %) i najmanje se kvari u najgorem paru (86 %, a ostali 62–70 %). Fleksibilniji modeli (logreg s više značajki, MLP, kNN) više nauče posebnosti jednog snimanja, pa sljedeći dan griješe više. To je ista pojava kao kod položaja glave za točku (74 % između snimanja). Za rad: jednostavno i determinističko pobjeđuje, i to se vidi tek u testu između snimanja.

**Alat:** `eval.screen_accuracy` sad na kraju ispisuje sažetak, prosjek i najgore po modelu, unutar i između snimanja, umjesto 72 para po modelu. Između snimanja uspoređuje samo snimanja s istim ekranima. Mjerenje traje oko 4 min (MLP). 192 testa prolaze.

**Zašto ovisi o danu.** Između dva dana mijenja se ono što kamera vidi, iako se gledaju isti ekrani: kut ekrana laptopa (kamera je na njemu, pa nekoliko stupnjeva više ili manje pomakne sve kutove glave), način sjedenja (visina, udaljenost, zakrenutost tijela) i svjetlo (koliko točno MediaPipe nalazi oči). Isti pogled na monitor zato drugi dan daje malo pomaknute brojeve.

**Zašto to više šteti fleksibilnim modelima.** Prag gleda samo nagib glave, a razlika u nagibu između monitora i laptopa je oko 15°. Dnevni pomak od nekoliko stupnjeva zato većinu pogleda ostavlja na pravoj strani granice. Modeli s više značajki (logreg, MLP, kNN) uče granicu i iz okreta, nagiba u stranu i očiju, pa nauče i slučajnosti dana kalibracije, npr. malo okrenutu glavu dok se gleda gore. Te slučajnosti drugi dan ne vrijede. kNN uspoređuje s najbližim slikama iz kalibracije, koje su nakon pomaka često s krivog ekrana. MLP crta granicu tijesno oko podataka iz kalibracije, a pomaknuti podaci padaju tamo gdje ništa nije naučio.

**Što je dokazano, a što je objašnjenje.** Dokazano je da su fleksibilni modeli lošiji između snimanja (tablica gore), a isti obrazac vrijedi i za položaj glave kod točke. Objašnjenje se slaže sa svim mjerenjima, ali nije zasebno provjereno. Provjera bi bila MLP samo na nagibu glave: ako je jednako dobar kao prag, krive su dodatne značajke, a ne vrsta modela.

**Što se koristi:** prag na nagibu (ili okretu, kod ekrana jedan pokraj drugog), uz pouzdanost po udaljenosti od praga. Preostali dnevni pomak ne ispravlja složeniji model, nego brza kalibracija (16 s), nakon koje se prag nauči na staroj i novoj snimci zajedno. Ista logika vrijedi za točku unutar ekrana, gdje se koristi linearni ridge izabran po testu između snimanja.
### Način "prebaci kad počnem tipkati"

**Cilj:** fokus se ne prebacuje sam od sebe nakon dwella, nego tek kad korisnik počne tipkati, i to u prozor u koji gleda. To je rješenje Midas touch problema: pogled na drugi prozor ništa ne mijenja dok se ne počne tipkati.

**Odluke (s Mateom)**
- **Bez prečica.** Okidač je bilo koja tipka.
- **Samo prva tipka nakon pauze** (`typing.pause_s`, 1 s). Unutar tipkanja fokus se nikad ne miče. Inače bi pogled na dokumentaciju usred pisanja poslao iduće slovo u dokumentaciju.
- **Prva tipka ne smije otići u stari prozor.** Compositor tipku šalje odmah, a OKOM prebaci fokus tek ~20 ms kasnije. Zato OKOM preuzima tipkovnicu: na Linuxu `evdev` grab fizičkih tipkovnica, a sve tipke odmah idu dalje kroz virtualnu tipkovnicu (`/dev/uinput`). Samo prvu tipku nakon pauze zadrži dok se fokus ne prebaci, najdulje `hold_max_s` (0,3 s). Tipke pritisnute u međuvremenu čekaju u međuspremniku kernela, pa im se redoslijed ne mijenja.
- **Cilj:** prozor koji se gleda barem `look_s` (0,3 s), uz pogled ne stariji od `fresh_s` (0,5 s). U načinu po ekranu cilj je aktivni prozor tog ekrana ako ga ima (ručni Alt+Tab se ne poništava), inače gornji.
- Bilježi se samo **trenutak** pritiska, nikad koja je tipka.

**Sigurnost**
- Tipkovnica se preuzima tek kad nijedna tipka nije pritisnuta. Inače compositor ne bi vidio otpuštanje (npr. Entera kojim je app pokrenut) i tipka bi se ponavljala.
- Svaka greška u niti za tipke odmah vraća tipkovnicu, a app nastavlja s dwellom.
- Ako se proces sruši ili bude ubijen, kernel sam vraća tipkovnicu.
- Rizik koji ostaje: ako se proces zamrzne, tipkovnica ne radi dok se ne ugasi. Miš i dalje radi, pa **Stop** u launcheru ili zatvaranje prozora rješava stvar (SIGTERM, a nakon 5 s SIGKILL).

**Dozvole:** čitanje tipkovnice traži grupu `input` (`sudo usermod -aG input $USER`, pa odjava). Time svaki program tog korisnika može čitati tipkovnicu, što je poznata cijena za privatnost. Pisanje u `/dev/uinput` Fedora daje prijavljenom korisniku. Bez dozvole app javlja točne korake i radi s dwellom.

**Izvedba:** `app/typing.py` (logika, testirana), `app/backends/keys_evdev.py` (Linux), `KeyGate` u `app/backends/base.py`. Postavke su `target.trigger: dwell | typing` i `typing:`, a u launcheru kvačica **Switch when I start typing** (`app.main --trigger typing`). Windows još nije napravljen (low-level hook tipkovnice). Nova ovisnost je `evdev` (samo Linux).

**Provjereno:** testovi za "gledanje", prvu tipku nakon pauze, zadržavanje tipke (i da nikad ne čeka dulje od `hold_max_s`), cilj u načinu po ekranu, petlju s lažnim backendom i povratak na dwell bez dozvola. Na stvarnom sustavu: bez grupe `input` app ispravno javlja što treba i radi s dwellom. Samo preuzimanje tipkovnice još nije isprobano, jer treba grupu `input`. 200 testova prolazi.

**Proba uživo (Mateo, 4.12.):**
- Radi: 5 prebacivanja na prvu tipku nakon pauze, svako `ok`.
- Usput pronađena greška: preuzet je i miš **Logitech MX Master 3**, jer se njegov uređaj predstavlja s tipkama slova (za dodatne gumbe) uz pomake i klik. Pokreti miša su tako cijelo vrijeme išli kroz OKOM, pa bi zamrznuti OKOM uzeo i miš, a miš je jedini izlaz.
- **Popravak:** uređaj koji pomiče pokazivač (`EV_REL`, `EV_ABS`, `BTN_LEFT` ili `BTN_TOUCH`) nikad se ne preuzima (`is_keyboard`). Provjereno na stvarnim uređajima: preuzima se samo tipkovnica laptopa. Dodatni gumbi miša idu izravno, mimo OKOM-a, pa ne pokreću prebacivanje.

### Naznaka prozora u koji će otići tipkanje (okvir)

**Problem:** u načinu s tipkanjem fokus se ne mijenja dok se ne počne tipkati, pa korisnik ne vidi kamo će otići prvo slovo. To je povratna informacija koja nedostaje, a tema kolegija je baš interakcija.

**Rješenje:** tanki narančasti okvir oko prozora koji bi dobio fokus kad se počne tipkati, `app/preview.py` (`python -m app.preview`). Okvira nema dok se gleda prozor koji već ima fokus, dok pogled nije stabilan (`typing.look_s`) i kad nema lica (`typing.fresh_s`). Logika je u `TypingTrigger.preview()`, istoj kao za prvu tipku, pa okvir i tipkanje ne mogu pokazati različito.

**Izvedba**
- `app.main` (petlja s tipkanjem) šalje pravokutnik ciljnog prozora preko UDP-a (`typing.preview_port`, 5557) samo kad se promijeni, i još jednom svakih 1 s, za okvir pokrenut kasnije. Pri gašenju šalje "ništa", da okvir ne ostane.
- `app.preview` crta okvir u prozirnom X11 override-redirect prozoru, istom tehnikom kao točka pogleda: uvijek je na vrhu, ne prima klikove ni fokus i `app/` ga ne vidi kao prozor.
- Funkcija koja bira X11 za takve prozore premještena je iz `gaze/monitor.py` u `shared/overlay.py`. `app/` je sad koristi bez ovisnosti o `gaze/`.
- Launcher uz **Switch when I start typing** pokreće i `app.preview` kao neobavezan pomoćni proces: ako se ugasi, ostalo radi dalje. Prekidač je `typing.preview`.

**Odbačeno:** KDE-ov efekt "Highlight Window" (onaj kod prelaska mišem preko trake zadataka) zatamni cijeli ekran oko prozora. Pri svakom pogledu to bi bljesnulo, a okvir je diskretan.

**Provjereno:** testovi (okvir samo dok cilj nema fokus, poruke, slanje samo promjena, čišćenje pri gašenju, launcher). Uživo, sam okvir: pravokutnik poslan na poznato mjesto ima narančaste rubne piksele (233, 105, 56), nakon "ništa" okvir nestaje, KDE backend ga ne vidi, a SIGTERM ga uredno gasi. S cijelim tokom (Mateo, 4.12.): radi. Preuzeta je samo tipkovnica laptopa, a bilo je 3 prebacivanja na prvu tipku. 203 testa prolaze.

### Korisnički test u launcheru (profili sudionika)

**Cilj:** voditelj testa ne treba pamtiti naredbe, redoslijed uvjeta ni što koji uvjet pokreće.

**Launcher → User study:**
- **Participant:** šifra oblika `P01`. Ime se odbija već pri upisu.
- **Redoslijed po protokolu:** šest permutacija uvjeta, a `P01` dobiva prvu, `P07` opet prvu. Launcher prikazuje redoslijed, kvačicom označava gotove uvjete (po datotekama u `data/study/`) i sam predloži sljedeći.
- **Calibrate participant:** puna kalibracija pod uvjetom šifre (`p01`).
- **Run task:**
  - miš: pokreće samo zadatak;
  - dwell: `app.main --mode window --trigger dwell` s kalibracijom sudionika, pa zadatak;
  - tipkanje: isto s `--trigger typing` i okvirom (`app.preview`), pa zadatak.

  Bez kalibracije sudionika odbija uz savjet. Kad zadatak završi, launcher ugasi OKOM i javi "P03 dwell: done". Ako se OKOM sruši usred zadatka, gasi i zadatak, jer uvjet tada nije ono što bi trebao biti.
- Protokol (`docs/korisnicki-test/protokol.md`) sad opisuje ove korake.

**Provjereno:** testovi za redoslijed (P01, P03, P06, P07), sljedeći uvjet i naredbe po uvjetu. Launcher u nevidljivom načinu: za P03 predloži dwell, bez kalibracije odbije tipkanje, a nakon kraja zadatka ugasi OKOM i pokaže poruku (ne prebriše je "Ready."). Uživo tek treba isprobati.

### CLAHE pri slabom ili bočnom svjetlu (prekidač, mjerenje slijedi)

**Što je to:** CLAHE (contrast limited adaptive histogram equalisation) pojačava kontrast svakog dijela slike posebno (8 × 8 polja). Lice napola u sjeni tako dobiva kontrast i na tamnoj strani. Granica pojačanja (`clahe_clip`) sprečava da ravna tamna područja postanu šum. Radi samo na svjetlini (kanal L u Lab), a boje ostaju iste.

**Izvedba:** `gaze/landmarks.py: to_rgb` obrađuje sliku prije MediaPipea kad je `landmarks.clahe: true`. Zadano je **isključen**, dok mjerenje ne pokaže da pomaže. Postavka se sprema uz svaku kalibraciju (`meta.json → config.landmarks`). `gaze.main` upozori kad kalibracija i config nisu snimljeni s istom postavkom, jer CLAHE malo pomakne točke lica, pa model naučen bez njega može griješiti s njim.

**Cijena:** 4 ms po slici 1280×720. `gaze.main` s CLAHE-om radi na 30 FPS (MediaPipe 12–13 ms).

**Alat:** `python -m gaze.clahe_probe` pušta svaku sliku s kamere kroz MediaPipe dvaput, bez CLAHE-a i s njim, dok korisnik gleda u jednu točku. Izvještava koliko je slika s licem, drhtanje nagiba glave i šarenice od slike do slike, te trajanje. Ništa se ne sprema.

**Prvo mjerenje, dobro svjetlo (dnevno, 10 s):**

| | lice nađeno | drhtanje nagiba | drhtanje šarenice | ms po slici |
| --- | --- | --- | --- | --- |
| bez CLAHE | 100 % | 0,58° | 2,03 % | 10,9 |
| s CLAHE | 100 % | 0,74° | 2,10 % | 14,3 |

Pri dobrom svjetlu CLAHE ne pomaže, a drhtanje je malo veće (pojačan šum). To se i očekivalo, pa ostaje isključen.

**Sljedeće (ponedjeljak):** isto mjerenje pri slabom svjetlu i sa svjetlom sa strane, pa kalibracije u tim uvjetima s CLAHE-om i bez (uvjeti `dim` i `side-light`), za točnost ekrana i točke. Ovisno o rezultatu: CLAHE ostaje isključen, postaje zadan ili se uključuje samo kad je slika tamna.

### Mjerenja u Rijeci, generalna proba korisničkog testa i popravak typing triggera (14.12.)

**Usporedba modela za ekran (dva ekrana jedan iznad drugog, dvije kalibracije 5×5 u razmaku od par minuta):** unutar kalibracije prag na pitchu 100 %. Kad se model nauči na jednoj kalibraciji i testira na drugoj:

| model | prosjek | najgori par |
| --- | --- | --- |
| logreg [glava + oči + kapci] | 99,3 % | 98,6 % |
| logreg [glava + oči] | 98,9 % | 98,1 % |
| MLP [glava + oči] | 98,4 % | 98,2 % |
| prag na pitchu (zadano) | 97,6 % | 95,2 % |
| logreg [+ položaj glave u slici] | 75,9 % | 61,5 % |

Unutar istog dana oči malo pomažu. Između različitih dana (mjerenje 4.12.) bolji je bio prag, pa on ostaje zadan. Da se to razriješi, trebaju kalibracije iz više dana na istom rasporedu. Položaj glave u slici opet je najgori između snimanja.

**CLAHE pri slabom i bočnom svjetlu** (`gaze.clahe_probe`, 20 s, oko 600 slika):

| svjetlo | lice nađeno bez / s CLAHE | drhtanje nagiba bez / s | drhtanje šarenice bez / s | ms po slici bez / s |
| --- | --- | --- | --- | --- |
| normalno | 100 % / 100 % | 0,48° / 0,51° | 0,73 % / 0,84 % | 11,5 / 15,2 |
| prigušeno | 0 % / 70 % | – / 2,53° | – / 1,45 % | 2,7 / 15,2 |
| bočno | 98,5 % / 99,7 % | 1,70° / 2,07° | 2,77 % / 2,14 % | 11,0 / 15,3 |

Pri prigušenom svjetlu bez CLAHE-a MediaPipe ne nalazi lice ni na jednoj slici, a s CLAHE-om ga nalazi na 70 % slika, uz 5 puta veće drhtanje nego po danu. Pri normalnom i bočnom svjetlu nema jasne koristi. CLAHE ostaje isključen, a uključuje se u mraku. Ideja za dalje: uključiti ga samo kad se lice izgubi.

**Generalna proba korisničkog testa (Mateo, šifra T02, sva tri uvjeta):**

| uvjet | do fokusa | po riječi | krivih slova po riječi | neželjenih prebacivanja u minuti |
| --- | --- | --- | --- | --- |
| miš | 0,61 s | 1,65 s | 0 | 0 |
| dwell | 0,96 s | 1,84 s | 0,55 | 1,55 |
| typing | 1,04 s | 1,67 s | 1,45 | 0 |

Probni rezultati (T01, T02) premješteni su u `data/study/proba/`, da se ne miješaju s pravim sudionicima u `eval.study_report`.

**Dwell je bio prespor:** korisnik krene tipkati prije nego što se fokus prebaci (0,55 slova po riječi u krivom prozoru). `decision.dwell_s` je zato smanjen s 0,4 na 0,25 s. Cijena može biti više neželjenih prebacivanja, pa se to ponovno mjeri.

**Typing trigger, greška:** u 19 od 23 riječi prebacivanje je savršeno (fokus 3 ms prije prvog slova), a u 4 riječi u krivi prozor ode 5–12 slova. Uzroci:
1. Fokus se prebacuje samo na prvu tipku nakon `pause_s` (1,0 s) bez tipkanja. U zadatku se nova riječ pojavi 0,5 s nakon zadnjeg slova, a korisnik krene odmah, pa tipka često nije "početak tipkanja".
2. Zaključavanje: ako tipkanje krene prije nego što je pogled 0,3 s na prozoru (prije naznake okvirom), cilja nema. Svaka sljedeća tipka, i Backspace kojim se brišu kriva slova, produžuje isto tipkanje, pa se fokus ne prebaci dok korisnik slučajno ne stane na 1 s. Korisnik to doživi kao "više se ne može prebaciti, moram mišem".

**Popravak:**
- `typing.pause_s` 1,0 → 0,5 s.
- **Neriješeno tipkanje:** tipkanje koje je krenulo bez cilja ostaje otvoreno `typing.late_look_s` (1,0 s). Prva tipka kad pogled sjedne na drugi prozor prebaci fokus, i to najviše jednom po tipkanju. Tipkanje koje je krenulo dok korisnik gleda prozor s fokusom i dalje se ne prekida pogledom, pa zaštita od Midas toucha ostaje.
- **Prva tipka čeka pogled:** ako pogled upravo sjeda na drugi prozor, prva tipka tipkanja čeka najviše `typing.settle_hold_s` (0,3 s) da postane stabilan, a zatim prebacivanje ima svojih `hold_max_s`. Ostale tipke se ne zadržavaju.
- Tipke dobivaju vrijeme pritiska iz evdev događaja, a ne vrijeme obrade, pa tipke koje čekaju iza zadržane ne mijenjaju mjerenje pauze. Držanje tipke (autorepeat) računa se kao tipkanje, ali nikad ne prebacuje.
- Nakon vlastitog prebacivanja aplikacija vjeruje svom novom aktivnom prozoru dok ga popis prozora ne potvrdi, najviše `target.settle_s`, isto kao u načinu prozora.

**Postupak:** popravak je napisan prema preciznom opisu, zatim ga je pregledao neovisni review. Review je našao tri prave greške u zadržavanju tipke: zajednički budžet za čekanje pogleda i prebacivanja, zadržavanje svake tipke umjesto prve, i utrku između dvije provjere. Sve su popravljene prije commita.

**Provjereno:** 13 novih ili izmijenjenih testova za typing trigger (neriješeno tipkanje, zaštita od Midas toucha, istek nakon `late_look_s`, zadržavanje samo prve tipke, odvojeni budžeti, utrka, autorepeat, zastarjeli popis prozora). 235 testova prolazi. Uživo tek treba isprobati.

**Proba uživo nakon popravka (T03, Mateo):**

| uvjet | do fokusa | po riječi | krivih slova po riječi | neželjenih prebacivanja u minuti |
| --- | --- | --- | --- | --- |
| dwell (0,25 s) | 0,73 s (prije 0,96) | 1,69 s (prije 1,84) | 0,45 (prije 0,55) | 0 (prije 1,55) |
| typing | 0,81 s (prije 1,04) | 1,23 s (prije 1,67) | 0,35 (prije 1,45) | 0 (prije 0) |

Typing je sad brži po riječi i od miša u probi (1,65 s). Ostale su 2 od 23 riječi s 6–7 krivih slova, obje u lijevom prozoru: pogled nije stigao postati stabilan na lijevom prozoru unutar `late_look_s`. Kod dwella su sva kriva slova također u lijevom prozoru. Ostatak je dakle točnost pogleda prema lijevom prozoru, a ne logika okidača. Jedan sudionik, koji je zadatak već radio, pa su brojke samo orijentacijske.

### Prepoznavanje lica: pogled samo od kalibrirane osobe (15.12.)

Dosad je gaze.main pauzirao kad su u kadru dva podjednako bliska lica, jer nije znao čiji je pogled. Potpis lica iz točaka MediaPipea (9.12.) razlikovao je ljude samo po širini čeljusti, što nije dovoljno. Sad koristimo pravo prepoznavanje lica: **SFace**, koji je već ugrađen u OpenCV 5.0 (`cv2.FaceRecognizerSF`). Novi paket ne treba, samo model (38,7 MB, `scripts/download_models.py`, fiksna verzija i checksum).

**Kako radi:**
- **Prekidač** `users.recognize`, **zadano isključen**. Otisak lica je biometrijski podatak, pa se u korisničkom testu ne koristi. Prekidač služi i da se može mjeriti s prepoznavanjem i bez njega.
- **Otisak:** tijekom kalibracije uzima se uzorak svakih 0,5 s dok je u kadru samo jedno lice, i to samo na točkama koje se snimaju (ne dok se netko namješta). Prosjek najviše 30 uzoraka sprema se kao `face_print.npy` uz kalibraciju. To je vektor od 128 brojeva, a slike se nikad ne spremaju. Prednost ima otisak brze kalibracije, ako ga ima.
- **Poravnanje bez drugog detektora:** SFace treba 5 točaka lica. Uzimamo ih iz MediaPipea: središta šarenica, vrh nosa i kutove usana, poredane slijeva nadesno. Zato je lice koje se prepoznaje isto ono iz kojeg čitamo pogled.
- **Uživo, jedno lice:** ništa se ne računa, sve je kao prije.
- **Uživo, dva ili više lica:**
  - Sva lica se uspoređuju s otiskom najviše svakih `recheck_s` (0,3 s). Između toga korisnikovo lice se prati po položaju nosa, najviše `follow_max_eye` (1 razmak zjenica) po slici.
  - Korisnik je prepoznat kad je sličnost barem `match_threshold`, a barem `match_margin` (0,1) veća od svakog drugog lica. Tada se prati njegov pogled, i kad je dalje od kamere od druge osobe.
  - **Nije prepoznat:** vrijedi staro pravilo (najbliže lice, pauza kad su podjednako blizu). Prepoznavanje zato nikad nije gore od prijašnjeg ponašanja.
  - **Korisnika jednu sliku nema u kadru**, a ostalo je samo drugo lice: ta slika je pauzirana i vrijedi `hold_s`, pa pogled druge osobe ne prođe ni na tren.
- Zaglađivanje značajki (One Euro) kreće ispočetka kad se promijeni osoba koja se prati, da se značajke dvoje ljudi ne pomiješaju.
- **`python -m gaze.face_probe`** uživo ispisuje sličnost svakog lica s otiskom i na kraju daje sažetak. Ništa ne sprema.

**Postupak:** kod je napisan prema preciznom opisu, a zatim ga je pregledao neovisni review. Review je našao šest pravih grešaka:
- probe se rušio čim postoji otisak;
- kad MediaPipe na jednu sliku izgubi prepoznatog korisnika, pogled druge osobe prošao je bez pauze, što je bilo gore od starog pravila;
- zaglađivanje se nije resetiralo kad se promijeni praćena osoba;
- svako treptanje MediaPipea ponovno je pokretalo prepoznavanje;
- otisak se skupljao i izvan točaka kalibracije;
- granica praćenja bila je u apsolutnim pikselima.

Sve je popravljeno prije commita i pokriveno testovima.

**Mjerenje (Mateo i brat, isti stol, `gaze.face_probe`):**

| tko | sličnost s Mateovim otiskom |
| --- | --- |
| Mateo | medijan 0,91 (raspon u ispisu 0,79–0,94) |
| brat, pored Matea | medijan 0,44 (0,40–0,49) |
| brat sam u kadru | medijan 0,52; u 29 od 451 slike iznad 0,6 (medijan tih 0,71) |
| lice daleko u pozadini (37 px) | 0,05 |

- U svim slikama s dva lica (1679 slika s licem) prepoznat je Mateo, i kad je brat bio malo bliže kameri.
- **Prag autora SFacea (0,363) prenizak je za članove obitelji:** brat je redovito iznad njega. `match_threshold` je zato 0,6. Mateo je uvijek iznad, a brat samo u 6 % slika kad je sam.
- Pravi zaštitni sloj je razmak (`match_margin`). Kad je Mateo u kadru, razlika je oko 0,4. Bez Matea, brat uz treću osobu mogao bi u nekoliko slika biti uzet kao korisnik. Taj slučaj je rijedak, a posljedica je ista kao i prije prepoznavanja: prati se netko tko nije kalibriran.

**Proba uživo (OKOM, način prozora):**
- Dok je brat bio sam, OKOM je radio s njim (jedno lice, staro pravilo).
- Kad je Mateo ušao u kadar, prve provjere su ga promašile (sličnost 0,44 i 0,56, lice još okrenuto i djelomično u kadru). Za to vrijeme vrijedilo je staro pravilo (pauza ili najbliže lice).
- Oko 3 s nakon ulaska Mateo je prepoznat (0,81 naspram bratovih 0,52) i fokus je slijedio njegov pogled.
- FPS je ostao 29,8–30,1, a MediaPipe 9–20 ms po slici.

**Provjereno:** 271 test prolazi (prepoznavanje se testira s lažnim otiscima, bez modela i kamere).
