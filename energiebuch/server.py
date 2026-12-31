#!/usr/bin/env python3
"""Energiebuch: Zählerstände aus InfluxDB zu jeder Minute, Verbrauch, Kosten, Prognose.

Läuft als Home-Assistant-App hinter Ingress. Nur Python-Standardbibliothek.
Umgebungsvariablen (für Tests): DATEN, CONFIG, PORT, NUR_INGRESS=0
"""
import json, os, pathlib, re, threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import export
from influx import Influx, InfluxFehler
from rechnen import Buch
from wetter import Wetter

HIER = pathlib.Path(__file__).resolve().parent
WWW = HIER / 'www'
DATEN = pathlib.Path(os.environ.get('DATEN', '/data'))
CONFIG = pathlib.Path(os.environ.get('CONFIG', '/config'))
PORT = int(os.environ.get('PORT', 8099))
INGRESS = {'172.30.32.2'} if os.environ.get('NUR_INGRESS', '1') != '0' else None
ZONE = ZoneInfo(os.environ.get('TZ') or 'Europe/Berlin')
TYP = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8'}
schloss = threading.Lock()


class Fehler(Exception):
    def __init__(self, text, code=400): super().__init__(text); self.code = code


class Datei:
    def __init__(self, inhalt, typ, name): self.inhalt, self.typ, self.name = inhalt, typ, name


def lade_buch():
    o = json.loads((DATEN / 'options.json').read_text(encoding='utf-8'))
    eigene = CONFIG / 'zaehler.json'
    liste = json.loads((eigene if eigene.exists() else HIER / 'zaehler.json').read_text(encoding='utf-8'))
    return Buch(Influx(o['influx_url'], o['influx_org'], o['influx_bucket'], o.get('influx_token', '')), liste, ZONE, wetter=Wetter(o.get('wetterstation'), DATEN))


# ---------------------------------------------------------------- Tarife
def tarife():
    p = DATEN / 'tarife.json'
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}


def pruefe_tarife(buch, i, b):
    if i not in buch.alle: raise Fehler('Unbekannter Zähler')
    zahl = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e6 else None
    if not re.fullmatch(r'(0[1-9]|1[0-2])-(0[1-9]|1\d|2[0-8])', str(b.get('beginn'))): raise Fehler('Beginn des Abrechnungsjahres als Monat und Tag angeben, Tag höchstens 28')
    r = []
    for t in b.get('tarife') or []:
        try: ab = date.fromisoformat(str(t.get('ab'))).isoformat()
        except ValueError: raise Fehler('Jeder Tarif braucht ein Datum, ab dem er gilt')
        x = {'ab': ab, **{k: zahl(t.get(k, 0)) for k in ('preis', 'grund', 'abschlag')}}
        if None in x.values(): raise Fehler('Preise müssen Zahlen ab 0 sein')
        r.append(x)
    if len({t['ab'] for t in r}) != len(r): raise Fehler('Zwei Tarife mit demselben Datum')
    return {'beginn': b['beginn'], 'tarife': sorted(r, key=lambda t: t['ab'])}


def speichere_tarife(buch, b):
    i = b.get('zaehler'); neu = pruefe_tarife(buch, i, b)
    with schloss:
        alle = tarife(); alle[i] = neu
        t = DATEN / 'tarife.json.neu'
        t.write_text(json.dumps(alle, ensure_ascii=False, indent=1), encoding='utf-8'); t.replace(DATEN / 'tarife.json')
    return neu


# ---------------------------------------------------------------- Abfragen
def zeit(s):
    """Ortszeit wie 2026-12-10T15:00"""
    try: t = datetime.fromisoformat(s or '')
    except ValueError: raise Fehler('Zeitpunkt nicht lesbar')
    if t.tzinfo: raise Fehler('Zeitpunkt in Ortszeit angeben')
    if not 2000 <= t.year < 2100: raise Fehler('Jahr außerhalb des Bereichs')
    return t.replace(tzinfo=ZONE)


def waehle(buch, q, nur_echte=False):
    i = q.get('zaehler')
    if i not in (buch.zaehler if nur_echte else buch.alle): raise Fehler('Unbekannter Zähler')
    return i


def a_info(buch, q):
    felder = ('id', 'name', 'ort', 'einheit', 'ertrag', 'heizung')
    f = lambda z: {k: z[k] for k in felder if k in z}
    return {'zaehler': [f(z) for z in buch.zaehler.values()], 'berechnet': [f(z) for z in buch.berechnet.values()], 'zone': str(ZONE), 'jetzt': buch.jetzt(), 'tarife': tarife(),
            'wetter': {'station': w.station, 'bis': w.letzter, 'fehler': w.fehler} if (w := buch.wetter) and w.station else None}


def a_stand(buch, q):
    t = zeit(q.get('t'))
    if t > buch.jetzt() + timedelta(minutes=1): raise Fehler('Der Zeitpunkt liegt in der Zukunft')
    return {'t': t, 'staende': buch.staende(t)}


def a_verlauf(buch, q):
    von, bis = zeit(q.get('von')), zeit(q.get('bis'))
    if bis <= von: raise Fehler('Ende liegt vor dem Anfang')
    return buch.verlauf(waehle(buch, q, True), von, bis)


def vorjahr(d):
    try: return d.replace(year=d.year - 1)
    except ValueError: return d.replace(year=d.year - 1, day=28)


def a_verbrauch(buch, q):
    i, tag, raster = waehle(buch, q), zeit(q.get('tag')).date(), q.get('raster')
    if raster not in ('tag', 'monat', 'jahr', 'jahre'): raise Fehler('Unbekanntes Raster')
    g = buch.grenzen(raster, tag); n = buch.jetzt()
    r = {'saeulen': buch.saeulen(i, g), 'summe': buch.verbrauch(i, g[0], min(g[-1], n)) if g[0] < n else None}
    if buch.wetter and raster != 'tag':
        for s in r['saeulen']:
            if s['von'] < n: s['temperatur'] = buch.wetter.mittel(s['von'].date(), min(s['bis'].date(), n.date()))
    if raster != 'jahre': r['vorjahr'] = buch.saeulen(i, buch.grenzen(raster, vorjahr(tag)))
    return r


def a_bilanz(buch, q):
    """Strombilanz für den gewählten Zeitraum: Autarkiegrad und Eigenverbrauchsquote"""
    if not all(k in buch.alle for k in ('gesamt', 'eigenverbrauch', 'pv')): return {}
    g = buch.grenzen(q.get('raster') if q.get('raster') in ('tag', 'monat', 'jahr', 'jahre') else 'jahr', zeit(q.get('tag')).date()); n = buch.jetzt()
    if g[0] >= n: return {}
    w = {k: buch.verbrauch(k, g[0], min(g[-1], n)) for k in ('gesamt', 'eigenverbrauch', 'pv', 'netzbezug', 'einspeisung')}
    if any(x['wert'] is None or x['unvollstaendig'] for x in w.values()): return {}
    w = {k: x['wert'] for k, x in w.items()}
    teil = lambda a, b: min(1, max(0, a / b)) if b > 0 else None
    return {**w, 'autarkie': teil(w['eigenverbrauch'], w['gesamt']), 'quote': teil(w['eigenverbrauch'], w['pv']),
            'ersparnis': geld(buch, 'eigenverbrauch', 'netzbezug', g[0], min(g[-1], n)), 'verguetung': geld(buch, 'einspeisung', 'einspeisung', g[0], min(g[-1], n))}


def geld(buch, menge, tarif, a, b):
    """Menge mal Arbeitspreis eines Tarifs, an Preiswechseln geteilt. None ohne Tarif für den ganzen Zeitraum."""
    summe = 0
    for u, v, t in buch.abschnitte((tarife().get(tarif) or {}).get('tarife', []), a, b):
        x = buch.verbrauch(menge, u, v)['wert']
        if t is None or x is None: return None
        summe += x * t['preis']
    return summe


def a_export(buch, q):
    """Datei zum Herunterladen: art xlsx (beide Tabellen), staende oder verbrauch (CSV)"""
    von, bis, schritt, art = zeit(q.get('von')).date(), zeit(q.get('bis')).date(), q.get('schritt'), q.get('art')
    if schritt not in ('stunde', 'tag', 'monat') or art not in ('xlsx', 'staende', 'verbrauch'): raise Fehler('Unbekannte Auswahl')
    if bis < von: raise Fehler('Das Ende liegt vor dem Anfang')
    if von > buch.jetzt().date(): raise Fehler('Der Zeitraum liegt in der Zukunft')
    t = export.tabellen(buch, von, bis, schritt)
    if t is None: raise Fehler('Der Zeitraum ist zu lang. Je Stunde gehen 16 Tage, je Tag 13 Monate, je Monat 33 Jahre.')
    name = f'energiebuch_{von}_{bis}' + ('' if art == 'xlsx' else '_' + art)
    if art == 'xlsx': return Datei(export.als_xlsx(t), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', name + '.xlsx')
    return Datei(export.als_csv(t[art == 'verbrauch']), 'text/csv; charset=utf-8', name + '.csv')


def a_prognose(buch, q):
    i = waehle(buch, q); t = tarife().get(i) or {'beginn': '01-01', 'tarife': []}
    return buch.prognose(i, t['tarife'], tuple(map(int, t['beginn'].split('-'))))


HOLEN = {'info': a_info, 'stand': a_stand, 'verlauf': a_verlauf, 'verbrauch': a_verbrauch, 'prognose': a_prognose, 'bilanz': a_bilanz, 'export': a_export}


class Dienst(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True


class Seite(BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version = 'Energiebuch', '', 'HTTP/1.1'
    timeout = 60
    buch = None

    def log_message(self, f, *a): pass

    def sende(self, code, inhalt, typ=TYP['.json']):
        name = None
        if isinstance(inhalt, Datei): inhalt, typ, name = inhalt.inhalt, inhalt.typ, inhalt.name
        b = inhalt if isinstance(inhalt, bytes) else json.dumps(inhalt, ensure_ascii=False, default=lambda x: x.isoformat()).encode()
        self.send_response(code)
        for k, v in {'Content-Type': typ, 'Content-Length': len(b), 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache'}.items(): self.send_header(k, str(v))
        if name: self.send_header('Content-Disposition', f'attachment; filename="{name}"')
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(b)

    def antworte(self, tu):
        if INGRESS is not None and self.client_address[0] not in INGRESS:
            self.close_connection = True; return self.sende(403, {'fehler': 'Nur über Home Assistant erreichbar'})
        try: self.sende(200, *tu())
        except Fehler as e: self.sende(e.code, {'fehler': str(e)})
        except InfluxFehler as e: self.sende(502, {'fehler': str(e)})
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception as e:
            print(f'Fehler bei {self.path}: {e!r}', flush=True); self.sende(500, {'fehler': 'Interner Fehler, siehe Protokoll der App'})

    def do_GET(self):
        u = urlsplit(self.path); p = u.path.lstrip('/')
        def tu():
            if p.startswith('api/'):
                if p[4:] not in HOLEN: raise Fehler('Nicht gefunden', 404)
                return [HOLEN[p[4:]](self.buch, {k: v[0] for k, v in parse_qs(u.query).items()})]
            d = (WWW / (p or 'index.html')).resolve()
            if WWW not in d.parents or not d.is_file() or d.suffix not in TYP: raise Fehler('Nicht gefunden', 404)
            return d.read_bytes(), TYP[d.suffix]
        self.antworte(tu)

    do_HEAD = do_GET

    def do_POST(self):
        def tu():
            n = int(self.headers.get('Content-Length') or 0)
            if self.path.lstrip('/') != 'api/tarife' or not 0 < n <= 65536:
                self.close_connection = True; raise Fehler('Unbekannte oder zu große Anfrage')
            roh = self.rfile.read(n)
            # Formulare fremder Seiten können kein JSON schicken
            if self.headers.get_content_type() != 'application/json': raise Fehler('JSON erwartet', 415)
            try: b = json.loads(roh)
            except ValueError: b = None
            if not isinstance(b, dict): raise Fehler('Kein gültiges JSON')
            return [speichere_tarife(self.buch, b)]
        self.antworte(tu)


def main():
    Seite.buch = lade_buch(); Seite.buch.wetter.starte()
    print(f'Energiebuch läuft auf Port {PORT}, Zeitzone {ZONE}', flush=True)
    Dienst(('', PORT), Seite).serve_forever()


if __name__ == '__main__': main()
