import csv, io, json, math, os, pathlib, random, sys, tempfile, threading, unittest, urllib.error, urllib.request, zipfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HIER = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HIER.parent), str(HIER)]
os.environ['NUR_INGRESS'] = '0'
import export, influx, rechnen, server, wetter
from speicher import Speicher, erfinde, zeilen

Z = ZoneInfo('Europe/Berlin')
LISTE = json.loads((HIER.parent / 'zaehler.json').read_text(encoding='utf-8'))
T = lambda *a: datetime(*a, tzinfo=Z)
JETZT = T(2026, 12, 31, 12)
MIN = timedelta(minutes=1)
PV, NETZ = 'pv_zaehlerstand', 'netzbezug_zaehlerstand'


def buch(daten, jetzt=JETZT, w=None): return rechnen.Buch(Speicher(daten), LISTE, Z, lambda: jetzt, w)


class Stand(unittest.TestCase):
    def test_letzter_wert_vor_der_minute(self):
        t = T(2026, 12, 10, 15)
        b = buch({NETZ: [(t - 20 * timedelta(seconds=1), 100.0), (t, 100.1), (t + timedelta(seconds=5), 100.2)]})
        s = b.stand('netzbezug', t)
        self.assertEqual((s['art'], s['wert'], s['gemessen']), ('genau', 100.1, t))
        self.assertEqual(b.stand('netzbezug', t - timedelta(seconds=1))['wert'], 100.0)

    def test_luecke_gibt_spanne_und_schaetzung(self):
        a = T(2026, 12, 10, 10)
        s = buch({PV: [(a, 500.0), (a + 10 * 60 * MIN, 510.0)]}).stand('pv', a + 5 * 60 * MIN)
        self.assertEqual((s['art'], s['min'], s['max']), ('geschaetzt', 500.0, 510.0)); self.assertAlmostEqual(s['wert'], 505)

    def test_stehender_zaehler_ist_keine_luecke(self):
        a = T(2026, 12, 10, 16)
        s = buch({PV: [(a, 500.0), (a + 16 * 60 * MIN, 500.1)]}).stand('pv', a + 5 * 60 * MIN)
        self.assertEqual((s['art'], s['wert']), ('genau', 500.0))

    def test_vor_dem_ersten_wert(self):
        self.assertEqual(buch({NETZ: [(T(2026, 1, 1), 5.0)]}).stand('netzbezug', T(2025, 1, 1))['art'], 'keiner')

    def test_vorgaenger(self):
        s = buch({PV: [(T(2024, 2, 1), 0.0)], PV + '_alt': [(T(2023, 1, 1), 10.0), (T(2024, 1, 31), 90.0)]}).stand('pv', T(2024, 1, 31, 12))
        self.assertEqual((s['wert'], s['alt']), (90.0, True))


class Verbrauch(unittest.TestCase):
    def test_ueber_zaehlertausch(self):
        b = buch({PV: [(T(2024, 2, 1), 3.0), (T(2024, 3, 1), 33.0)], PV + '_alt': [(T(2023, 12, 1), 70.0), (T(2024, 1, 31), 90.0)]})
        self.assertAlmostEqual(b.verbrauch('pv', T(2023, 12, 1), T(2024, 3, 1))['wert'], 20 + 30)
        r = b.verbrauch('pv', T(2020, 1, 1), T(2024, 3, 1))
        self.assertAlmostEqual(r['wert'], 50); self.assertTrue(r['unvollstaendig'])

    def test_zurueckgesetzt_gibt_keinen_falschen_wert(self):
        self.assertIsNone(buch({NETZ: [(T(2026, 1, 1), 50.0), (T(2026, 2, 1), 2.0)]}).verbrauch('netzbezug', T(2026, 1, 1), T(2026, 2, 1))['wert'])

    def test_formel(self):
        d = {k: [(T(2026, 1, 1), 0.0), (T(2026, 1, 2), v)] for k, v in ((NETZ, 10.0), (PV, 8.0), ('einspeisung_zaehlerstand', 3.0))}
        self.assertAlmostEqual(buch(d).verbrauch('gesamt', T(2026, 1, 1), T(2026, 1, 2))['wert'], 15)

    def test_zeitumstellung(self):
        b = buch({}); self.assertEqual([len(b.grenzen('tag', date(2026, *t))) - 1 for t in ((3, 29), (10, 25), (12, 1))], [23, 25, 24])

    def test_saeulen_ergeben_die_summe(self):
        b = buch(erfinde(Z, JETZT, 10)); g = b.grenzen('monat', date(2026, 12, 5)); s = b.saeulen('pv', g)
        self.assertEqual(len(s), 31); self.assertTrue(s[-1]['laeuft']); self.assertTrue(s[9]['geschaetzt'])
        self.assertAlmostEqual(sum(x['wert'] for x in s), b.verbrauch('pv', g[0], JETZT)['wert'], 6)
        self.assertIsNone(b.saeulen('pv', b.grenzen('monat', date(2027, 1, 5)))[0]['wert'])


class Verlauf(unittest.TestCase):
    def test_luecke_im_verlauf(self):
        v = buch(erfinde(Z, JETZT, 10)).verlauf('pv', T(2026, 12, 1), T(2027, 1, 1))
        self.assertEqual(len(v['luecken']), 1); self.assertEqual(v['punkte'][0][0][0], T(2026, 12, 1)); self.assertEqual(v['punkte'][-1][-1][0], JETZT)

    def test_zeitraum_mitten_in_der_luecke(self):
        b = buch({PV: [(T(2026, 12, 1), 1.0), (T(2026, 12, 9), 50.0)]})
        self.assertEqual(b.verlauf('pv', T(2026, 12, 4), T(2026, 12, 5))['luecken'], [(T(2026, 12, 1), T(2026, 12, 9), 49.0)])


class Prognose(unittest.TestCase):
    def reihe(self, von, bis, je_tag):
        r, v, t = [], 0.0, von
        while t <= bis: r.append((t, v)); v += je_tag(t); t += timedelta(days=1)
        return r

    def test_saisonal_mit_vorjahr(self):
        # Sommer 10 am Tag, Winter 30. Dieses Jahr überall 10 % mehr
        f = lambda t: (30 if t.month in (1, 2, 3, 10, 11, 12) else 10) * (1.1 if t.year == 2026 else 1)
        n = T(2026, 7, 1); p = buch({NETZ: self.reihe(T(2024, 1, 1), n, f)}, n).prognose('netzbezug', [])
        wahr = sum(f(T(2026, 1, 1) + timedelta(days=i)) for i in range(365))
        self.assertEqual(p['weg'], 'vorjahr'); self.assertAlmostEqual(p['faktor'], 1.1, 2); self.assertLess(abs(p['summe'] / wahr - 1), .01)

    def test_ohne_vorjahr_linear(self):
        n = T(2026, 7, 2, 12); p = buch({NETZ: self.reihe(T(2025, 12, 1), n + timedelta(days=1), lambda t: 10)}, n).prognose('netzbezug', [])
        self.assertEqual(p['weg'], 'linear'); self.assertAlmostEqual(p['summe'], 3650, delta=15)

    def test_kosten_mit_preiswechsel(self):
        n = T(2026, 12, 31, 23, 59); t = [{'ab': '2025-01-01', 'preis': .3, 'grund': 10, 'abschlag': 100}, {'ab': '2026-07-01', 'preis': .4, 'grund': 10, 'abschlag': 120}]
        k = buch({NETZ: self.reihe(T(2025, 12, 1), T(2027, 1, 2), lambda t: 10)}, n).prognose('netzbezug', t)['kosten']
        self.assertAlmostEqual(k['arbeit'], 181 * 3 + 184 * 4, delta=5); self.assertAlmostEqual(k['grund'], 120, 1)
        self.assertAlmostEqual(k['abschlag'], 1320, delta=6); self.assertAlmostEqual(k['bisher'], k['summe'], delta=1)

    def test_abrechnungsjahr_ab_oktober(self):
        p = buch({NETZ: self.reihe(T(2024, 1, 1), JETZT, lambda t: 10)}).prognose('netzbezug', [], (10, 1))
        self.assertEqual((p['von'], p['bis']), (T(2026, 10, 1), T(2027, 10, 1)))


def temperatur(d, versatz=lambda j: 0):
    """Erfundenes Wetter: Jahresgang mit Schwankung, je Jahr um versatz verschoben"""
    return round(9 - 10 * math.cos((d.timetuple().tm_yday - 20) / 365 * 2 * math.pi) + 3 * math.sin(d.toordinal() * .7) + versatz(d.year), 1)


def dwd(tage):
    """Stationsdatei im Format des DWD"""
    o = io.BytesIO()
    with zipfile.ZipFile(o, 'w') as z:
        z.writestr('Metadaten_Geographie_01234.txt', 'x'); z.writestr('produkt_klima_tag_x_01234.txt', 'STATIONS_ID;MESS_DATUM;QN_3;  FX;  FM;QN_4; RSK;RSKF; SDK;SHK_TAG;  NM; VPM;  PM; TMK; UPM; TXK; TNK; TGK;eor\r\n'
            + ''.join(f'       1234;{d:%Y%m%d};   10;-999;-999;    9;   0.0;   0;-999;   0;-999;   8.1;-999;{t:7.1f};  85.00;   9.1;   2.0;   1.0;eor\r\n' for d, t in tage.items()))
    return o.getvalue()


class Station:
    """Ersatz für den Server des DWD: 500 Tage aktuell, davor die Jahresdatei"""
    def __init__(self, bis, versatz=lambda j: 0):
        self.t = {d: temperatur(d, versatz) for d in (bis - timedelta(days=i) for i in range(5000))}; self.bis, self.rufe = bis, []
    def __call__(self, url):
        self.rufe.append(url); n = url.rsplit('/', 1)[-1]; grenze = self.bis - timedelta(days=500)
        if n.endswith('_akt.zip'): return dwd({d: t for d, t in self.t.items() if d > grenze})
        if not n: return b'<a href="tageswerte_KL_01233_19880219_20251231_hist.zip">x</a><a href="tageswerte_KL_01234_19800101_20251231_hist.zip">x</a>'
        return dwd({d: t for d, t in self.t.items() if d.year <= 2025})


class Aussen(unittest.TestCase):
    def setUp(self): self.dir = tempfile.TemporaryDirectory(); self.p = pathlib.Path(self.dir.name)
    def tearDown(self): self.dir.cleanup()
    def neu(self, s): w = wetter.Wetter('1234', self.p, s); w.aktualisiere(); return w

    def test_laden_und_merken(self):
        s = Station(date(2026, 12, 30)); w = self.neu(s); self.assertIsNone(w.fehler); self.assertEqual(w.letzter, date(2026, 12, 30)); self.assertEqual(len(s.rufe), 3)
        self.assertEqual(w.tage[date(2024, 2, 29)], s.t[date(2024, 2, 29)])
        w.aktualisiere(); self.assertEqual(len(s.rufe), 4)  # die alten Jahre nicht noch einmal
        self.assertEqual(wetter.Wetter('01234', self.p).tage, w.tage)

    def test_fehler_laesst_alte_daten_stehen(self):
        w = self.neu(Station(date(2026, 12, 30))); n = len(w.tage)
        def kaputt(u): raise OSError('kein Netz')
        w.hole = kaputt; w.aktualisiere(); self.assertEqual(len(w.tage), n); self.assertIn('kein Netz', w.fehler)

    def test_fehlwerte_und_luecken(self):
        t = {date(2026, 1, 1) + timedelta(days=i): (-999 if i == 3 else 5.0) for i in range(20)}
        self.assertEqual(len(wetter.lies(dwd(t))), 19)
        w = wetter.Wetter('1234', self.p); w.tage = wetter.lies(dwd(t)); a = date(2026, 1, 1)
        self.assertEqual(w.gradtage(a, a + timedelta(days=20)), 300); self.assertIsNone(w.gradtage(a, a + timedelta(days=40))); self.assertEqual(w.mittel(a, a + timedelta(days=10)), 5)
        w.tage = {a: 15.0, a + timedelta(days=1): 14.9}; self.assertAlmostEqual(w.gradtage(a, a + timedelta(days=2)), 5.1)

    def test_ohne_station_kein_abruf(self):
        w = wetter.Wetter('', self.p, lambda u: self.fail('Abruf')); w.starte(); self.assertIsNone(w.letzter)

    def test_prognose_nach_mildem_winter(self):
        # Voriger Winter 4 Grad kälter, davor und jetzt normal. Das Vorjahr allein führt in die Irre.
        kalt = lambda j: -4 if j == 2025 else 0; s = Station(date(2026, 6, 30), kalt); w = self.neu(s); n = T(2026, 7, 1)
        heiz = lambda d: 6 + 2 * (20 - temperatur(d, kalt) if temperatur(d, kalt) < 15 else 0)
        r = {k: [] for k in (NETZ, 'haushalt_zaehlerstand', 'wallbox_zaehlerstand')}; v = 0; h = 0
        for i in range(1300):
            d = date(2023, 6, 1) + timedelta(days=i)
            if d > date(2026, 7, 1): break
            r[NETZ].append((T(d.year, d.month, d.day), v + h)); r['haushalt_zaehlerstand'].append((T(d.year, d.month, d.day), h)); v += heiz(d); h += 8
            for k in list(r)[2:]: r[k].append((T(d.year, d.month, d.day), 1.0))
        wahr = sum(heiz(date(2026, 1, 1) + timedelta(days=i)) for i in range(365))
        mit, ohne = buch(r, n, w).prognose('waermepumpe', []), buch(r, n).prognose('waermepumpe', [])
        self.assertEqual((mit['weg'], ohne['weg']), ('gradtage', 'vorjahr')); self.assertLess(abs(mit['summe'] / wahr - 1), .03); self.assertLess(abs(mit['summe'] - wahr), abs(ohne['summe'] - wahr))
        self.assertAlmostEqual(mit['wetter']['je_gradtag'], 2, 1); self.assertAlmostEqual(mit['wetter']['fest'], 6, 0)
        netz = buch(r, n, w).prognose('netzbezug', []); self.assertEqual(netz['weg'], 'gradtage'); self.assertAlmostEqual(netz['summe'], mit['summe'] + 365 * 8, delta=5)

    def test_kurve_nur_wenn_sie_passt(self):
        self.assertIsNone(rechnen.heizkurve([(30, 100, 50)] * 11)); z = random.Random(3)
        self.assertIsNone(rechnen.heizkurve([(30, z.randint(0, 500), z.randint(0, 500)) for _ in range(36)]))


class Export(unittest.TestCase):
    def setUp(self): self.b = buch(erfinde(Z, JETZT, 10))

    def test_zeilen(self):
        s, v = export.tabellen(self.b, date(2026, 12, 9), date(2026, 12, 11), 'tag')
        self.assertEqual([z[0] for z in s[3]], [T(2026, 12, d) for d in (9, 10, 11, 12)]); k = s[1].index('PV-Erzeugung (kWh)'); self.assertEqual(s[3][0][k], self.b.stand('pv', T(2026, 12, 9))['wert'])
        self.assertIn('PV-Erzeugung', s[3][2][-1]); self.assertNotIn('PV-Erzeugung', s[3][0][-1])
        j = v[1].index('PV-Erzeugung (kWh)'); self.assertAlmostEqual(sum(z[j] for z in v[3]), s[3][-1][k] - s[3][0][k])

    def test_grenzen(self):
        z = lambda *a: export.zeiten(self.b, *a)
        self.assertEqual(len(z(date(2026, 10, 25), date(2026, 10, 25), 'stunde')), 26)
        self.assertEqual(z(date(2026, 11, 15), date(2027, 3, 1), 'monat'), [T(2026, 11, 15), T(2026, 12, 1), JETZT])
        self.assertIsNone(z(date(2025, 1, 1), date(2026, 12, 31), 'tag')); self.assertIsNone(z(date(2026, 1, 1), date(2026, 12, 31), 'stunde'))
        self.assertIsNotNone(z(date(2025, 12, 1), date(2026, 12, 31), 'tag')); self.assertIsNotNone(z(date(2026, 12, 1), date(2026, 12, 16), 'stunde'))

    def test_dateien(self):
        t = export.tabellen(self.b, date(2024, 1, 1), date(2026, 12, 31), 'monat'); c = list(csv.reader(io.StringIO(export.als_csv(t[0]).decode('utf-8-sig')), delimiter=';'))
        self.assertEqual(c[0][0], 'Zeitpunkt'); self.assertEqual(c[1][0], '01.01.2024 00:00'); self.assertRegex(c[-1][1], r'^\d+,\d{3}$')
        with zipfile.ZipFile(io.BytesIO(export.als_xlsx(t))) as z:
            import xml.etree.ElementTree as E
            for n in z.namelist(): E.fromstring(z.read(n))
            self.assertIn('Zählerstände', z.read('xl/workbook.xml').decode())
        self.assertEqual([export.spalte(n) for n in (0, 25, 26)], ['A', 'Z', 'AA'])


class Schnittstelle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory(); server.DATEN = pathlib.Path(cls.dir.name)
        server.Seite.buch = buch(erfinde(Z, JETZT, 10)); cls.d = server.Dienst(('127.0.0.1', 0), server.Seite)
        threading.Thread(target=cls.d.serve_forever, daemon=True).start(); cls.url = f'http://127.0.0.1:{cls.d.server_port}/'

    @classmethod
    def tearDownClass(cls): cls.d.shutdown(); cls.d.server_close(); cls.dir.cleanup()

    def hole(self, p, daten=None, typ='application/json'):
        r = urllib.request.Request(self.url + p, None if daten is None else json.dumps(daten).encode(), {'Content-Type': typ})
        try:
            with urllib.request.urlopen(r) as a: b = a.read(); return a.status, json.loads(b) if a.headers.get_content_type() == 'application/json' else b
        except urllib.error.HTTPError as e:
            with e: return e.code, json.loads(e.read())

    def test_lesen(self):
        self.assertIn(b'<title>Energiebuch', self.hole('')[1])
        self.assertEqual(self.hole('api/stand?t=2026-12-10T15:00')[1]['staende']['pv']['art'], 'geschaetzt')
        for p in ('verbrauch?zaehler=gesamt&raster=jahr&tag=2026-12-01T00:00', 'verbrauch?zaehler=pv&raster=jahre&tag=2026-12-01T00:00', 'prognose?zaehler=waermepumpe', 'verlauf?zaehler=pv&von=2026-12-10T00:00&bis=2026-12-11T00:00'): self.assertEqual(self.hole('api/' + p)[0], 200, p)
        b = self.hole('api/bilanz?raster=monat&tag=2026-12-01T00:00')[1]; self.assertTrue(0 < b['autarkie'] < 1)

    def test_ersparnis(self):
        p = 'api/bilanz?raster=jahr&tag=2026-12-01T00:00'; server.DATEN.joinpath('tarife.json').unlink(missing_ok=True); self.assertIsNone(self.hole(p)[1]['ersparnis'])
        f = lambda i, *t: self.hole('api/tarife', {'zaehler': i, 'beginn': '01-01', 'tarife': [{'ab': a, 'preis': x} for a, x in t]})
        f('netzbezug', ('2025-01-01', .3), ('2026-07-01', .4)); f('einspeisung', ('2020-01-01', .08)); b = self.hole(p)[1]; e = lambda a, z: server.Seite.buch.verbrauch('eigenverbrauch', a, z)['wert']
        self.assertAlmostEqual(b['ersparnis'], e(T(2026, 1, 1), T(2026, 7, 1)) * .3 + e(T(2026, 7, 1), JETZT) * .4, 4); self.assertAlmostEqual(b['verguetung'], b['einspeisung'] * .08, 4)
        f('netzbezug', ('2026-07-01', .4)); self.assertIsNone(self.hole(p)[1]['ersparnis'])  # Preis fehlt fürs erste Halbjahr

    def test_export(self):
        q = 'api/export?von=2026-12-01T00:00&bis=2026-12-31T00:00&schritt=tag&art='
        with urllib.request.urlopen(self.url + q + 'xlsx') as a: self.assertEqual(a.headers['Content-Disposition'], 'attachment; filename="energiebuch_2026-12-01_2026-12-31.xlsx"'); self.assertEqual(a.read(2), b'PK')
        for x in ('pdf', 'xlsx&schritt=x', 'xlsx&bis=2026-11-01T00:00', 'xlsx&von=2024-01-01T00:00'):
            k = q + x if '&' not in x else 'api/export?' + '&'.join(f'{a}={b}' for a, b in {**dict(y.split('=') for y in (q + 'xlsx').split('?')[1].split('&')), **dict([x.split('&')[1].split('=')])}.items())
            self.assertEqual(self.hole(k)[0], 400, x)

    def test_abweisen(self):
        for p in ('stand?t=morgen', 'stand?t=2027-12-10T15:00', 'verlauf?zaehler=gesamt&von=2026-12-10T00:00&bis=2026-12-11T00:00', 'verbrauch?zaehler=x&raster=jahr&tag=2026-12-01T00:00'): self.assertEqual(self.hole('api/' + p)[0], 400, p)
        self.assertEqual(self.hole('../server.py')[0], 404); self.assertEqual(self.hole('%2e%2e/server.py')[0], 404)

    def test_tarife(self):
        gut = {'zaehler': 'netzbezug', 'beginn': '03-01', 'tarife': [{'ab': '2025-01-01', 'preis': .32, 'grund': 12.5, 'abschlag': 150}]}
        self.assertEqual(self.hole('api/tarife', gut, 'text/plain')[0], 415)
        for x in ({'beginn': '13-01'}, {'zaehler': 'x'}, {'tarife': [{'ab': 'x'}]}, {'tarife': [{'ab': '2025-01-01', 'preis': -1}]}): self.assertEqual(self.hole('api/tarife', {**gut, **x})[0], 400, x)
        self.assertEqual(self.hole('api/tarife', gut)[0], 200); self.assertGreater(self.hole('api/prognose?zaehler=netzbezug')[1]['kosten']['summe'], 0)


@unittest.skipUnless(os.environ.get('INFLUX_TEST_URL'), 'braucht eine leere InfluxDB, siehe README')
class EchteInflux(unittest.TestCase):
    """Dieselben Fragen an InfluxDB und an den Ersatz müssen dieselben Antworten geben"""
    def test_gleich(self):
        url, tok = os.environ['INFLUX_TEST_URL'], os.environ['INFLUX_TEST_TOKEN']; d = erfinde(Z, JETZT); l = list(zeilen(d))
        for i in range(0, len(l), 20000):
            r = urllib.request.Request(f'{url}/api/v2/write?org=test&bucket=homeassistant&precision=ns', '\n'.join(l[i:i + 20000]).encode(), {'Authorization': f'Token {tok}'}); urllib.request.urlopen(r).close()
        echt = rechnen.Buch(influx.Influx(url, 'test', 'homeassistant', tok), LISTE, Z, lambda: JETZT); ersatz = buch(d)
        z = random.Random(2)
        for t in [T(2022, 6, 1), T(2024, 2, 29, 12), T(2026, 12, 10, 15)] + [T(2024, 1, 1) + MIN * z.randint(0, 1570000) for _ in range(40)]: self.assertEqual(echt.staende(t), ersatz.staende(t), t)
        for r in ('tag', 'monat', 'jahr', 'jahre'):
            for i in ('pv', 'gesamt'): self.assertEqual(echt.saeulen(i, echt.grenzen(r, date(2026, 12, 10))), ersatz.saeulen(i, ersatz.grenzen(r, date(2026, 12, 10))))
        self.assertEqual(echt.prognose('netzbezug', []), ersatz.prognose('netzbezug', []))
        for a, b, r in ((date(2022, 9, 1), date(2026, 12, 31), 'monat'), (date(2026, 2, 1), date(2026, 12, 31), 'tag'), (date(2026, 12, 5), date(2026, 12, 12), 'stunde')): self.assertEqual(export.tabellen(echt, a, b, r), export.tabellen(ersatz, a, b, r), r)
        for a, b in ((T(2026, 12, 10), T(2026, 12, 11)), (T(2026, 12, 11), T(2026, 12, 12)), (T(2026, 12, 1), T(2027, 1, 1)), (T(2026, 1, 1), T(2027, 1, 1))):
            v, w = echt.verlauf('pv', a, b), ersatz.verlauf('pv', a, b); self.assertEqual(v['luecken'], w['luecken'], a); self.assertEqual((v['punkte'][-1][0], v['punkte'][-1][-1]), (w['punkte'][-1][0], w['punkte'][-1][-1]), a)
        with self.assertRaises(influx.InfluxFehler): influx.Influx(url, 'test', 'homeassistant', 'falsch').raender({(PV, 'kWh')})


if __name__ == '__main__': unittest.main()
