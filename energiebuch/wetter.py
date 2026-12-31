"""Tagesmittel der Außentemperatur vom Deutschen Wetterdienst (frei, CC BY 4.0) und Gradtage.
Lädt nur Dateien einer Station herunter, sendet nichts außer deren Nummer. Ohne Station bleibt alles aus."""
import csv, io, json, re, threading, time, urllib.request, zipfile
from datetime import date, datetime, timedelta

QUELLE = 'https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/kl/'
HEIZGRENZE, RAUM = 15, 20   # Gradtagzahl 20/15: an Tagen unter 15 °C zählt der Abstand zu 20 °C
JAHRE = 10                  # so viele Jahre gelten als übliches Wetter
TAG = timedelta(days=1)


def lade(url):
    with urllib.request.urlopen(url, timeout=60) as a: return a.read()


def lies(roh):
    """Tagesmittel aus einer Stationsdatei: {Datum: °C}"""
    with zipfile.ZipFile(io.BytesIO(roh)) as z:
        name = next((n for n in z.namelist() if n.rsplit('/', 1)[-1].startswith('produkt')), None)
        if not name: raise ValueError('keine Messwerte in der Datei')
        text = z.read(name).decode('latin-1')
    zeilen = csv.reader(io.StringIO(text), delimiter=';'); kopf = [k.strip() for k in next(zeilen)]
    d, t = kopf.index('MESS_DATUM'), kopf.index('TMK'); r = {}
    for z in zeilen:
        if len(z) <= t or not z[t].strip(): continue
        w = float(z[t])
        if -60 < w < 60: r[datetime.strptime(z[d].strip()[:8], '%Y%m%d').date()] = w  # Fehlwerte liegen weit außerhalb
    return r


class Wetter:
    def __init__(self, station, ordner, hole=lade):
        s = str(station or '').strip()
        if s and not re.fullmatch(r'\d{1,5}', s): raise ValueError('wetterstation: Nummer mit höchstens fünf Ziffern erwartet')
        self.station, self.hole, self.tage, self.fehler = s.zfill(5) if s else '', hole, {}, None
        self.datei = ordner / f'wetter_{self.station}.json'
        if self.station and self.datei.exists():
            try: self.tage = {date.fromisoformat(k): v for k, v in json.loads(self.datei.read_text()).items()}
            except ValueError: pass  # wird neu geladen

    def aktualisiere(self):
        """Holt die letzten 500 Tage, die Jahre davor nur, wenn sie noch fehlen"""
        try:
            neu = lies(self.hole(f'{QUELLE}recent/tageswerte_KL_{self.station}_akt.zip'))
            if not neu: raise ValueError('die Station misst keine Temperatur')
            alt = dict(self.tage); start = min(neu)
            if start - TAG not in alt or start - 365 * TAG not in alt:
                m = re.search(rf'tageswerte_KL_{self.station}_\d+_\d+_hist\.zip', self.hole(QUELLE + 'historical/').decode('latin-1'))
                if m: alt.update(lies(self.hole(QUELLE + 'historical/' + m[0])))
            ab = date(max(neu).year - JAHRE - 1, 1, 1)
            tage = {k: v for k, v in sorted({**alt, **neu}.items()) if k >= ab}
            t = self.datei.with_suffix('.neu'); t.write_text(json.dumps({k.isoformat(): v for k, v in tage.items()})); t.replace(self.datei)
            self.tage, self.fehler = tage, None
        except Exception as e:  # ohne Wetter rechnet die Prognose wie bisher weiter
            self.fehler = str(e); print(f'Wetterdaten der Station {self.station} nicht geladen: {e!r}', flush=True)

    def starte(self):
        if not self.station: return
        def immer():
            while True: self.aktualisiere(); time.sleep(3600 if self.fehler else 6 * 3600)
        threading.Thread(target=immer, daemon=True).start()

    @property
    def letzter(self): return max(self.tage, default=None)

    def mittel(self, von, bis):
        """Mittlere Temperatur, bis zählt nicht mit. None, wenn mehr als ein Zehntel der Tage fehlt."""
        n = (bis - von).days; w = [self.tage[d] for d in (von + i * TAG for i in range(n)) if d in self.tage]
        return sum(w) / len(w) if n > 0 and len(w) >= .9 * n else None

    def gradtage(self, von, bis):
        n = (bis - von).days
        if n <= 0: return 0
        w = [self.tage[d] for d in (von + i * TAG for i in range(n)) if d in self.tage]
        return sum(RAUM - t for t in w if t < HEIZGRENZE) / len(w) * n if len(w) >= .9 * n else None

    def ueblich(self, von, bis):
        """Gradtage desselben Zeitraums im Mittel der letzten Jahre, dazu die Zahl der Jahre"""
        def zurueck(d, j):
            try: return d.replace(year=d.year - j)
            except ValueError: return d.replace(year=d.year - j, day=28)
        w = [g for j in range(1, JAHRE + 1) if (g := self.gradtage(zurueck(von, j), zurueck(bis, j))) is not None]
        return (sum(w) / len(w), len(w)) if len(w) >= 3 else (None, len(w))
