#!/usr/bin/env python3
"""Leitungsplan: kleiner Webserver mit SQLite für Kabel, Rohre, Stromkreise und Orte.

Läuft als Home-Assistant-App hinter Ingress. Nur Python-Standardbibliothek.
Umgebungsvariablen (für Tests): DATEN, EXPORT, PORT, NUR_INGRESS=0
"""
import csv, io, json, os, pathlib, re, shutil, sqlite3, subprocess, sys, tempfile, threading, time, unicodedata, urllib.parse, zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import chat
from abgleich import FREIWILLIG, TABELLEN, ZAHLEN, csv_text, zusammen, DATEIEN, MIT_ALT, MIT_SCHLUESSEL, auffuellen, kennung, kuerzel_von, mit_schluessel, neue_id, neue_nummer, neuer_schluessel, ohne_schluessel, umbenannt, pruefsumme

HIER = pathlib.Path(__file__).resolve().parent
WWW = HIER / 'www'
DATEN = pathlib.Path(os.environ.get('DATEN', '/data'))
EXPORT = pathlib.Path(os.environ.get('EXPORT', '/share/leitungsplan'))
PORT = int(os.environ.get('PORT', 8099))
INGRESS = {'172.30.32.2'} if os.environ.get('NUR_INGRESS', '1') != '0' else None
MAX_BYTES = 8 * 1024 * 1024
MAX_SEITE = 32 * 1024 * 1024  # eigene Seiten bringen Bilder und 3D-Modelle mit

# Leitungsarten, Kürzel und Filter: eine Datei für Seite und Server
ARTENDATEI = json.loads((WWW / 'arten.json').read_text(encoding='utf-8'))
ARTEN = ARTENDATEI['arten']
NETZ = {a['name']: a for a in ARTENDATEI['netzgeraete']}
KABEL = {a['id'] for a in ARTEN if a['tabelle'] == 'kabel'}
ROHR = {a['id']: a['kuerzel'] for a in ARTEN if a['tabelle'] == 'rohre'}
KUERZEL = {k for a in ARTEN for k in (a['kuerzel'], a.get('kuerzel_glasfaser')) if k}
SCHEMA_VERSION = 2

schloss = threading.RLock()
geaendert = threading.Event()


class Fehler(Exception):
    def __init__(self, text, code=400):
        super().__init__(text); self.code = code


def jetzt(): return datetime.now().astimezone().isoformat(timespec='seconds')


def text(v, laenge=400):
    if v is None: return ''
    if not isinstance(v, (str, int, float)): raise Fehler('Ungültiger Wert')
    return re.sub(r'[\x00-\x1f\x7f]+', ' ', str(v)).strip()[:laenge]


# ---------------------------------------------------------------- Datenbank
def verbinde():
    db = sqlite3.connect(DATEN / 'leitungsplan.sqlite', timeout=20)
    db.row_factory = sqlite3.Row
    return db


def einrichten():
    DATEN.mkdir(parents=True, exist_ok=True)
    db = verbinde()
    with db:
        if db.execute('PRAGMA user_version').fetchone()[0] > SCHEMA_VERSION: sys.exit('Die Datenbank stammt von einer neueren Version der App.')
        for t, (_, sp) in TABELLEN.items():
            db.execute(f'CREATE TABLE IF NOT EXISTS {t} ({", ".join(s + (" REAL" if s in ZAHLEN else " TEXT NOT NULL DEFAULT \'\'") + (" PRIMARY KEY" if i == 0 else "") for i, s in enumerate(sp))})')
            da = {s[1] for s in db.execute(f'PRAGMA table_info({t})')}
            for s in sp:  # Spalten, die seit der ersten Version dazugekommen sind
                if s not in da: db.execute(f"ALTER TABLE {t} ADD COLUMN {s} {'REAL' if s in ZAHLEN else 'TEXT NOT NULL DEFAULT ' + chr(39) * 2}")
            if t in MIT_SCHLUESSEL: db.executemany(f'UPDATE {t} SET schluessel=? WHERE rowid=?', [(neuer_schluessel(), r[0]) for r in db.execute(f"SELECT rowid FROM {t} WHERE schluessel=''").fetchall()])
        db.execute('CREATE TABLE IF NOT EXISTS wege (nr INTEGER PRIMARY KEY, kabel TEXT NOT NULL, daten TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS notizen (id TEXT PRIMARY KEY, text TEXT NOT NULL, zeit TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS nummern (kuerzel TEXT PRIMARY KEY, letzte INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS seiten (id TEXT PRIMARY KEY, name TEXT NOT NULL, folge INTEGER NOT NULL)')  # 0.17.0, die Dateien liegen im Ordner SEITEN/id
        db.execute('CREATE TABLE IF NOT EXISTS ablage (name TEXT PRIMARY KEY, daten TEXT NOT NULL)')
        # Verlauf im Raum, siehe DOCS.md: x längs der Vorderwand, d Tiefe ab Vorderwand, h Höhe
        db.execute('CREATE TABLE IF NOT EXISTS objekte (id TEXT PRIMARY KEY, ebene TEXT NOT NULL, leitung TEXT, name TEXT NOT NULL, kurz TEXT, text TEXT NOT NULL, offen TEXT, quelle TEXT NOT NULL, stand TEXT, r REAL, label TEXT NOT NULL, kasten TEXT, filter TEXT)')
        if 'filter' not in [s[1] for s in db.execute('PRAGMA table_info(objekte)')]: db.execute('ALTER TABLE objekte ADD COLUMN filter TEXT')  # 0.4.0
        db.execute('CREATE TABLE IF NOT EXISTS wegstuecke (nr INTEGER PRIMARY KEY, objekt TEXT NOT NULL REFERENCES objekte(id), stand TEXT, breite REAL)')
        if 'geschoss' not in [s[1] for s in db.execute('PRAGMA table_info(wegstuecke)')]: db.execute('ALTER TABLE wegstuecke ADD COLUMN geschoss TEXT')  # 0.5.0
        db.execute('CREATE TABLE IF NOT EXISTS wegpunkte (stueck INTEGER NOT NULL REFERENCES wegstuecke(nr), folge INTEGER NOT NULL, x REAL NOT NULL, d REAL NOT NULL, h REAL NOT NULL, PRIMARY KEY (stueck, folge))')
        db.execute('CREATE TABLE IF NOT EXISTS aenderungen (nr INTEGER PRIMARY KEY, zeit TEXT NOT NULL, wer TEXT NOT NULL, tabelle TEXT NOT NULL, id TEXT NOT NULL, vorher TEXT, nachher TEXT)')
        db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
    db.close()


def hole(db, t, i):
    r = db.execute(f'SELECT * FROM {t} WHERE {TABELLEN[t][1][0]}=?', (i,)).fetchone()
    return dict(r) if r else None


def lege(db, t, neu, wer):
    """Datensatz anlegen oder ändern, dazu ein Eintrag in aenderungen"""
    sp = TABELLEN[t][1]; i = neu[sp[0]]; alt = hole(db, t, i)
    z = {**{s: None if s in ZAHLEN else '' for s in sp}, **(alt or {}), **{k: v for k, v in neu.items() if k in sp}}
    if t in MIT_SCHLUESSEL: z['schluessel'] = (alt or {}).get('schluessel') or neuer_schluessel()
    if z == alt: return z
    # Kein REPLACE: So bleibt die Reihenfolge der Zeilen im Export gleich
    db.execute(f'INSERT INTO {t} ({",".join(sp)}) VALUES ({",".join("?" * len(sp))}) ON CONFLICT({sp[0]}) DO UPDATE SET {",".join(f"{s}=excluded.{s}" for s in sp[1:])}', [z[s] for s in sp])
    protokoll(db, wer, t, i, alt, z)
    return z


def protokoll(db, wer, t, i, alt, neu):
    j = lambda x: json.dumps(x, ensure_ascii=False) if x else None
    db.execute('INSERT INTO aenderungen (zeit, wer, tabelle, id, vorher, nachher) VALUES (?,?,?,?,?,?)', (jetzt(), wer, t, i, j(alt), j(neu)))


def vergeben(db):
    """Alle Nummern, die es gibt oder je gab. Sie kommen nie wieder."""
    v = {x for t in MIT_ALT for r in db.execute(f'SELECT id, alt FROM {t} UNION SELECT id, \'\' FROM aenderungen WHERE tabelle=?', (t,)) for x in r if x}
    return v | {f"{r['kuerzel']}{r['letzte']:03d}" for r in db.execute('SELECT * FROM nummern')}  # Zählerstand aus Versionen bis 0.14


def naechste(db, kuerzel): return neue_nummer(kuerzel, vergeben(db))


def kuerzel_fuer(g, typ=''):
    """Präfix der Nummer aus Art und Material"""
    a = next(a for a in ARTEN if a['id'] == g)
    return a.get('kuerzel_glasfaser') and re.match(r'(OS|OM)\d|(Singlemode|Multimode|Glasfaser)\b', typ, re.I) and a['kuerzel_glasfaser'] or a['kuerzel']


def kuerzel_neu(db, g, typ=''):
    """Solange die Dateien noch W-Nummern haben, geht es damit weiter. Sonst träfen neue Nummern auf die, die beim Umstellen vergeben werden."""
    k, da = kuerzel_fuer(g, typ), {kuerzel_von(r[0]) for r in db.execute('SELECT id FROM kabel')}
    return 'W' if g in KABEL and da == {'W'} else k


def umnummern(db, um):
    """Notizen, auch die an Ports, und Wege im Raum auf neue IDs umstellen. Alles auf einmal, damit auch ein Tausch geht."""
    if not um: return
    N = {}
    for r in db.execute('SELECT * FROM notizen').fetchall():
        i = neue_id(r['id'], um); N[i] = (i, N[i][1] + '\n' + r['text'], max(N[i][2], r['zeit'])) if i in N else (i, r['text'], r['zeit'])
    db.execute('DELETE FROM notizen'); db.executemany('INSERT INTO notizen VALUES (?,?,?)', N.values())
    db.executemany('UPDATE objekte SET leitung=? WHERE id=?', [(um[r['leitung']], r['id']) for r in db.execute('SELECT id, leitung FROM objekte').fetchall() if r['leitung'] in um])


def liste(db, t): return [dict(r) for r in db.execute(f'SELECT * FROM {t} ORDER BY rowid')]


def stufen(k):
    """'A+B > C' wird zu [[A, B], [C]]"""
    return [[g.strip() for g in s.split('+')] for s in k['geraete'].split('>')] if k['geraete'] else []


def fi_vor(k, G):
    s, da = stufen(k), set(); x = s[0][0] if s else ''
    while x in G and x not in da:
        da.add(x)
        if G[x]['art'] in ('FI', 'FI/LS'): return x
        x = G[x]['speisung']
    return ''


def alles(db):
    d = {t: liste(db, t) for t in TABELLEN}
    G = {g['id']: g for g in d['geraete']}
    d['kreise'] = [{**k, 'fi': fi_vor(k, G), 'stufen': stufen(k)} for k in d['kreise']]
    d['wege'] = [json.loads(r['daten']) for r in db.execute('SELECT daten FROM wege ORDER BY nr')]
    d['notizen'] = {r['id']: {'text': r['text'], 'zeit': r['zeit']} for r in db.execute('SELECT * FROM notizen')}
    B, A = basis(db), bestand(db)
    eigene = sorted({i for t in TABELLEN for i in {*A[t], *B[t]} if ohne_schluessel(A[t].get(i)) != ohne_schluessel(B[t].get(i))})
    im_modell = [r[0] for r in db.execute('SELECT DISTINCT leitung FROM objekte WHERE leitung IS NOT NULL')]
    return {'server': 1, 'im_modell': im_modell, 'eigene': eigene, 'stand': datetime.now().strftime('%d.%m.%Y'), 'leer': not d['orte'], **d}


# ---------------------------------------------------------------- Ändern
def lies_dateien(b):
    """daten.json und grundriss.json prüfen. Gibt {tabelle: {id: zeile}} und die Wege zurück.
    Freiwillige Abschnitte, die in der Datei fehlen, fehlen auch im Ergebnis."""
    d, g = b.get('daten'), b.get('grundriss')
    if not isinstance(d, dict) or not isinstance(g, dict) or not isinstance(g.get('geschosse'), list): raise Fehler('Es fehlen daten.json oder grundriss.json')
    aus = {}
    for t, (_, sp) in TABELLEN.items():
        z = d.get(t)
        if z is None and t in FREIWILLIG: continue
        if not isinstance(z, list) or not all(isinstance(x, dict) and x.get(sp[0]) for x in z): raise Fehler(f'daten.json: Abschnitt {t} fehlt oder ist fehlerhaft')
        try: aus[t] = {text(x[sp[0]]): {s: (float(x[s]) if x.get(s) not in (None, '') else None) if s in ZAHLEN else text(x.get(s), 2000) for s in sp} for x in z}
        except (TypeError, ValueError): raise Fehler(f'daten.json: Abschnitt {t} enthält eine ungültige Zahl')
        if len(aus[t]) != len(z): raise Fehler(f'daten.json: doppelte ID in {t}')
        if t in MIT_SCHLUESSEL:
            da = {}
            for i, x in aus[t].items():
                if x['schluessel'] and da.setdefault(x['schluessel'], i) != i: raise Fehler(f"daten.json: {i} und {da[x['schluessel']]} haben denselben Schlüssel. Bei der kopierten Zeile die Spalte leeren.")
    if not isinstance(d.get('wege'), list): raise Fehler('daten.json: Abschnitt wege fehlt')
    return aus, [{k: v for k, v in w.items() if k != 'teile'} for w in d['wege']]


def bestand(db): return {t: {z[sp[0]]: z for z in liste(db, t)} for t, (_, sp) in TABELLEN.items()}


def basis(db):
    """Stand, den App und Dateien zuletzt gemeinsam hatten"""
    r = db.execute("SELECT daten FROM ablage WHERE name='basis'").fetchone()
    if r: return auffuellen(json.loads(r[0]))
    # Vor 0.7.0 eingespielt: aus dem Bestand und dem Änderungsprotokoll zurückrechnen
    B = bestand(db)
    for r in db.execute("SELECT tabelle, id, vorher FROM aenderungen WHERE nr > (SELECT COALESCE(MAX(nr), 0) FROM aenderungen WHERE tabelle='import') ORDER BY nr DESC").fetchall():
        if r['tabelle'] not in B: continue
        if r['vorher']: B[r['tabelle']][r['id']] = json.loads(r['vorher'])
        else: B[r['tabelle']].pop(r['id'], None)
    return auffuellen(B)


def ersetzen(db, E, B, wege, grundriss):
    """Ganzen Bestand schreiben. B ist der neue gemeinsame Stand."""
    E = mit_schluessel(E)
    for t, (_, sp) in TABELLEN.items():
        db.execute(f'DELETE FROM {t}')
        db.executemany(f'INSERT INTO {t} ({",".join(sp)}) VALUES ({",".join("?" * len(sp))})', [[z[s] for s in sp] for z in E[t].values()])
    db.execute('DELETE FROM wege')
    db.executemany('INSERT INTO wege (kabel, daten) VALUES (?,?)', [(text(w.get('kabel')), json.dumps(w, ensure_ascii=False)) for w in wege])
    for n, d in (('grundriss', grundriss), ('basis', B)): db.execute('INSERT OR REPLACE INTO ablage VALUES (?,?)', (n, json.dumps(d, ensure_ascii=False)))


def merke(db, **inhalte):
    """Prüfsummen der eingespielten Dateien. Änderungen in der App lassen sie unberührt."""
    r = db.execute("SELECT daten FROM ablage WHERE name='kennungen'").fetchone()
    K = json.loads(r[0]) if r else {}
    for n, i in inhalte.items(): K[NAMEN[n]] = {'summe': pruefsumme(i), 'zeit': jetzt()}
    db.execute("INSERT OR REPLACE INTO ablage VALUES ('kennungen',?)", (json.dumps(K),))


NAMEN = {'daten': 'daten.json', 'grundriss': 'grundriss.json', 'html': 'haus-im-zeitverlauf.html', 'leitungen': 'leitungen.json', 'wissen': 'wissen.json'}


def datenstand(db, neu=None):
    """Kennung des eingespielten Datenstands, mit neu so, wie sie nach dem Einspielen dieser Dateien wäre.
    Leer, solange eine Datei noch aus einer Version vor 0.14.0 stammt."""
    ablage = {r[0]: r[1] for r in db.execute("SELECT name, CASE name WHEN 'kennungen' THEN daten END FROM ablage")}
    K = json.loads(ablage.get('kennungen') or '{}') | {n: {'summe': pruefsumme(i), 'zeit': ''} for n, i in (neu or {}).items()}
    da = {'daten.json': 'grundriss' in ablage, 'grundriss.json': 'grundriss' in ablage, 'haus-im-zeitverlauf.html': MODELL.exists(), 'leitungen.json': 'raum_stand' in ablage, 'wissen.json': 'chat' in ablage}
    dateien = [{'name': n, 'kennung': K[n]['summe'][:4].upper() if n in K else '', 'zeit': K[n]['zeit'] if n in K else ''} for n in DATEIEN if da[n] or n in (neu or {})]
    voll = dateien and all(d['kennung'] for d in dateien)
    return {'kennung': kennung({d['name']: K[d['name']]['summe'] for d in dateien}) if voll else '', 'zeit': max((d['zeit'] for d in dateien), default=''), 'dateien': dateien}


def kennung_pruefen(b):
    """Kennung nach dem Einspielen der ausgewählten Dateien. Ändert nichts."""
    d = b.get('dateien')
    if not isinstance(d, dict) or not d or not set(d) <= set(DATEIEN): raise Fehler('Unbekannte Datei')
    with schloss:
        db = verbinde()
        try: return {'kennung': datenstand(db, d)['kennung'], 'jetzt': datenstand(db)['kennung']}
        finally: db.close()


def einspielen(db, b, wer):
    """Erster Import aus daten.json und grundriss.json. Vorhandenes nur mit ersetzen, vorher Kopie."""
    D, wege = lies_dateien(b)
    D = {t: D.get(t, {}) for t in TABELLEN}
    if db.execute('SELECT 1 FROM orte').fetchone():
        if not b.get('ersetzen'): raise Fehler('Es sind schon Daten vorhanden', 409)
        kopie(DATEN / f'vor-import-{datetime.now():%Y%m%d-%H%M%S}.sqlite')
    um = umbenannt(*(auffuellen(bestand(db)),) * 2, D)
    ersetzen(db, D, D, wege, b['grundriss']); merke(db, daten=b['daten'], grundriss=b['grundriss'])
    umnummern(db, um)
    protokoll(db, wer, 'import', '', None, {t: len(D[t]) for t in TABELLEN})
    return {'ok': 1}


def abgleichen(db, b, wer):
    """Neue Dateien mit dem Bestand zusammenführen. Geschrieben wird nur mit fertig und ohne offene Widersprüche."""
    D, wege = lies_dateien(b)
    loesung = b.get('loesung') or {}
    if not isinstance(loesung, dict): raise Fehler('Ungültiger Wert')
    A, B = bestand(db), basis(db)
    D = {t: D.get(t, B[t]) for t in TABELLEN}
    E, r = zusammen(B, A, D, loesung, vergeben(db))
    if not b.get('fertig') or r['widersprueche']: return {**r, 'fertig': False}
    kopie(DATEN / f'vor-import-{datetime.now():%Y%m%d-%H%M%S}.sqlite')
    ersetzen(db, E, D, wege, b['grundriss']); merke(db, daten=b['daten'], grundriss=b['grundriss'])
    umnummern(db, r['umbenannt'])
    for alt, neu in r['umnummeriert'].items(): db.execute('UPDATE notizen SET id=? WHERE id=?', (neu, alt))
    protokoll(db, wer, 'import', '', None, {'abgleich': {**r, 'loesung': loesung}})
    return {**r, 'fertig': True}


FELDER_KABEL = 'bezeichnung kurz von nach typ adern querschnitt_mm2 laenge_m aussen_mm status etikett etikett_am offen gewerk'.split()
FELDER_ROHR = 'bezeichnung kurz von nach material dn gefaelle_prozent laenge_m status etikett etikett_am offen'.split()


def haelfte(db, i):
    """Die andere Hälfte eines Duplexkabels oder ''. Eingetragen ist sie nur bei der zweiten, der größeren Nummer."""
    w = hole(db, 'kabel', i)
    if not w: return ''
    r = db.execute("SELECT id FROM kabel WHERE status!='entfernt' AND (id=? OR duplex=?)", (w['duplex'], i)).fetchone()
    return r[0] if r else ''


def duplex_setzen(db, i, j, wer):
    """Zwei vorhandene Netzwerkkabel zum Duplexkabel verbinden, j leer trennt sie"""
    alt = haelfte(db, i)
    if j == alt: return
    if j:
        W = hole(db, 'kabel', j)
        if j == i or not W or W['status'] == 'entfernt' or W['gewerk'] != 'netzwerk' or hole(db, 'kabel', i)['gewerk'] != 'netzwerk': raise Fehler(f'Duplex: {j} ist kein anderes Netzwerkkabel')
        if haelfte(db, j): raise Fehler(f'{j} gehört schon zu {haelfte(db, j)}', 409)
    for x in (i, alt):
        if x and hole(db, 'kabel', x)['duplex']: lege(db, 'kabel', {'id': x, 'duplex': ''}, wer)
    if j:
        weg = lambda x: db.execute('SELECT 1 FROM objekte WHERE leitung=? UNION SELECT 1 FROM wege WHERE kabel=?', (x, x)).fetchone()
        a, z = (j, i) if weg(j) and not weg(i) else (i, j)  # die erste Hälfte trägt den Weg
        lege(db, 'kabel', {'id': z, 'duplex': a}, wer)


def duplex_neu(db, b, wer):
    """Zwei verschweißte Netzwerkkabel in einem Schritt: zwei Nummern, zwei Ports nebeneinander, auf Wunsch gleich die Doppeldose"""
    if b.get('gewerk') != 'netzwerk': raise Fehler('Duplexkabel gibt es nur beim Netzwerk')
    if not text(b.get('bezeichnung')): raise Fehler('Die Bezeichnung fehlt')
    def paar(e):
        if not PORTID.fullmatch(e.upper()): return e, e
        e = port_pruefen(db, e); g, _, p = e.rpartition(':')
        if not p.isdigit(): raise Fehler(f'{e}: Ein Duplexkabel braucht zwei nummerierte Ports nebeneinander')
        return e, port_pruefen(db, f'{g}:{int(p) + 1}')
    von, nach, dose = paar(text(b.get('von'))), text(b.get('nach')), b.get('dose')
    if dose:
        if not isinstance(dose, dict) or not text(dose.get('raum')): raise Fehler('Für die Doppeldose fehlt der Raum')
        nach = netzgeraet(db, {'art': 'Dose', 'ports': '2', 'raum': dose['raum'], 'geschoss': dose.get('geschoss', ''), 'status': 'geplant' if b.get('status') == 'geplant' else 'Bestand'}, wer)['id'] + ':1'
    nach = paar(nach)
    bereit = all(x not in ('', '?') for x in (von[0], nach[0])) and len(text(b['bezeichnung'])) <= 22
    ids = [leitung(db, {**{k: v for k, v in b.items() if k not in ('id', 'duplex')}, 'von': v or '?', 'nach': n or '?', 'etikett': 'bereit' if bereit else 'klären'}, wer)['id'] for v, n in zip(von, nach)]
    lege(db, 'kabel', {'id': ids[1], 'duplex': ids[0]}, wer)
    return {'id': ids[0], 'duplex': ids[1], 'dose': nach[0].rpartition(':')[0] if dose else ''}


def leitung(db, b, wer):
    i, g = text(b.get('id'), 12), b.get('gewerk')
    if g not in KABEL and g not in ROHR: raise Fehler('Unbekannte Leitungsart')
    t = 'rohre' if g in ROHR else 'kabel'
    if not text(b.get('bezeichnung')): raise Fehler('Die Bezeichnung fehlt')
    alt = hole(db, t, i) if i else None
    if i and not alt: raise Fehler(f'{i} gibt es nicht', 404)
    if alt and t == 'rohre' and alt['gewerk'] != g: raise Fehler('Die Art eines Rohrs lässt sich nicht ändern, die Nummer hängt daran')
    neu = {s: text(b[s]) for s in (FELDER_ROHR if t == 'rohre' else FELDER_KABEL) if s in b}
    for s in ('von', 'nach'):
        if t == 'kabel' and PORTID.fullmatch(neu.get(s, '')) and (w := kabel_an(db, neu[s])) and w['id'] != i: raise Fehler(f"An {neu[s]} steckt schon {w['id']}", 409)
    if alt and kuerzel_von(i) in KUERZEL and kuerzel_von(i) != kuerzel_fuer(g, neu.get('typ', alt.get('typ', ''))):
        raise Fehler(f'Die Nummer {i} steht für eine andere Art oder ein anderes Material. Leg die Leitung neu an und entferne {i}.')
    neu['id'] = i or naechste(db, kuerzel_neu(db, g, neu.get('typ', '')))
    if not alt: neu.update(beleg='J', gewerk=g)
    lege(db, t, neu, wer)
    if t == 'kabel' and alt:
        if 'duplex' in b: duplex_setzen(db, i, text(b['duplex'], 12).upper(), wer)
        # Beide Hälften sind ein Stück: Typ, Länge und Stand gelten für beide
        if j := haelfte(db, i): lege(db, 'kabel', {'id': j, **{s: neu[s] for s in ('typ', 'laenge_m', 'aussen_mm', 'status') if s in neu}}, wer)
    return {'id': neu['id']}


def stromkreis(db, b, wer):
    k, w = b.get('kreis') or {}, b.get('kabel') or {}
    i, v = text(k.get('id'), 20), text(k.get('verteiler'), 10)
    if not hole(db, 'orte', v) or not re.fullmatch(re.escape(v) + r'-\d{2,3}', i): raise Fehler('Verteiler oder Platz fehlt')
    if not text(k.get('bezeichnung')): raise Fehler('Die Bezeichnung fehlt')
    alt = hole(db, 'kreise', i)
    if alt and alt['status'] != 'frei': raise Fehler(f'{i} ist schon belegt', 409)
    wid = naechste(db, kuerzel_neu(db, 'strom'))
    offen = '. '.join(x for x in ('Schutz ' + text(k.get('schutz'), 40) if not (alt and alt['geraete']) else '', text(k.get('offen'))) if x)
    lege(db, 'kreise', {**{s: text(k.get(s)) for s in ('id', 'verteiler', 'bezeichnung', 'ziel', 'aussenleiter', 'status')}, 'kabel': wid, 'ziel_sicher': 'ja', 'beleg': 'J', 'offen': offen}, wer)
    lege(db, 'kabel', {**{s: text(w.get(s)) for s in FELDER_KABEL if s in w}, 'id': wid, 'von': i, 'stromkreis': i, 'gewerk': 'strom', 'beleg': 'J'}, wer)
    return {'id': i, 'kabel': wid}


def position(db, b, wer):
    o = text(b.get('objekt'), 10)
    if not hole(db, 'orte', o): raise Fehler(f'{o} gibt es nicht', 404)
    try: x, y = round(float(b['x']), 2), round(float(b['y']), 2)
    except (KeyError, TypeError, ValueError): raise Fehler('Position fehlt')
    if not (abs(x) < 1000 and abs(y) < 1000): raise Fehler('Position fehlt')
    r = db.execute("SELECT daten FROM ablage WHERE name='grundriss'").fetchone()
    g = text(b.get('geschoss'), 10)
    if not r or g not in {z['kuerzel'] for z in json.loads(r[0])['geschosse']}: raise Fehler('Unbekanntes Geschoss')
    lege(db, 'lage', {'objekt': o, 'geschoss': g, 'x': x, 'y': y, 'x_schema': None, 'y_schema': None, 'sicher': 'ja', 'hinweis': f'im Leitungsplan gesetzt am {datetime.now():%d.%m.%Y}'}, wer)
    return {'ok': 1}


def notiz(db, b, wer):
    i, t = text(b.get('id'), 20), str(b.get('text') or '').strip()[:800]
    if not i: raise Fehler('ID fehlt')
    alt = db.execute('SELECT text FROM notizen WHERE id=?', (i,)).fetchone()
    if t: db.execute('INSERT OR REPLACE INTO notizen VALUES (?,?,?)', (i, t, jetzt()))
    else: db.execute('DELETE FROM notizen WHERE id=?', (i,))
    protokoll(db, wer, 'notizen', i, {'text': alt[0]} if alt else None, {'text': t} if t else None)
    return {'ok': 1}


def entfernen(db, b, wer):
    """Leitung bleibt mit Stand 'entfernt' stehen, damit die Nummer nicht neu vergeben wird."""
    i = text(b.get('id'), 20)
    if hole(db, 'netzgeraete', i): return geraet_entfernen(db, i, wer)
    t = 'kabel' if hole(db, 'kabel', i) else 'rohre'; alt = hole(db, t, i)
    if not alt: raise Fehler(f'{i} gibt es nicht', 404)
    if t == 'kabel' and alt['stromkreis'] and (hole(db, 'kreise', alt['stromkreis']) or {}).get('kabel') == i: raise Fehler(f"{i} hängt am Stromkreis {alt['stromkreis']}")
    for x in (i, haelfte(db, i) if t == 'kabel' else ''):
        if x: lege(db, t, {'id': x, 'status': 'entfernt'}, wer)
    return {'id': i}


FELDER_AENDERN = {
    'kreise': 'bezeichnung ziel ziel_sicher geraete kabel aussenleiter status offen'.split(),
    'geraete': 'bezeichnung typ daten feld reihe platz te pole aussenleiter speisung speisung_sicher stellung offen'.split(),
}
STATUS = {'Bestand', 'geplant', 'umlegen', 'Reserve', 'frei'}


def aendern(db, b, wer):
    """Vorhandenen Stromkreis oder vorhandenes Gerät ändern. Nummer und Verteiler bleiben."""
    t, i = b.get('tabelle'), text(b.get('id'), 20)
    if t not in FELDER_AENDERN: raise Fehler('Unbekannte Tabelle')
    alt = hole(db, t, i)
    if not alt: raise Fehler(f'{i} gibt es nicht', 404)
    neu = {s: text(b[s]) for s in FELDER_AENDERN[t] if s in b}
    z = {**alt, **neu}
    if not z['bezeichnung']: raise Fehler('Die Bezeichnung fehlt')
    for s in ('ziel_sicher', 'speisung_sicher'):
        if s in neu and neu[s] not in ('ja', 'nein'): raise Fehler(f'{s} muss ja oder nein sein')
    if t == 'kreise':
        if z['status'] not in STATUS: raise Fehler('Unbekannter Stand')
        teile = [[g.strip() for g in s.split('+')] for s in z['geraete'].split('>')] if z['geraete'] else []
        fehlt = [g or 'leer' for s in teile for g in s if not hole(db, 'geraete', g)]
        if fehlt: raise Fehler('Gerät gibt es nicht: ' + ', '.join(fehlt))
        if 'geraete' in neu: neu['geraete'] = ' > '.join('+'.join(s) for s in teile)
        if z['kabel'] != alt['kabel']:
            w = hole(db, 'kabel', z['kabel']) if z['kabel'] else None
            if z['kabel'] and (not w or w['status'] == 'entfernt'): raise Fehler(f"{z['kabel']} gibt es nicht")
            if w and w['stromkreis'] not in ('', i): raise Fehler(f"{w['id']} gehört schon zu {w['stromkreis']}", 409)
        if z['status'] == 'frei' and z['kabel']: raise Fehler(f"{z['kabel']} hängt noch am Stromkreis. Erst das Kabel herausnehmen.")
        if z['kabel'] != alt['kabel']:
            if alt['kabel'] and hole(db, 'kabel', alt['kabel']): lege(db, 'kabel', {'id': alt['kabel'], 'stromkreis': ''}, wer)
            if z['kabel']: lege(db, 'kabel', {'id': z['kabel'], 'stromkreis': i}, wer)
    elif z['speisung'] != alt['speisung'] and z['speisung'] not in ('', '?', 'Netz'):
        x = z['speisung']
        if not hole(db, 'geraete', x): raise Fehler(f'Speisung: {x} gibt es nicht')
        da = set()
        while x and x not in da:
            if x == i: raise Fehler('Speisung: Das Gerät würde sich selbst speisen')
            da.add(x); x = (hole(db, 'geraete', x) or {}).get('speisung')
    lege(db, t, {'id': i, **neu}, wer)
    return {'id': i}


# ---------------------------------------------------------------- Racks, Netzgeräte und Ports
def portnamen(s):
    """'24, SFP1' wird zu 1 bis 24 und SFP1, '9-16' zu 9 bis 16"""
    aus = []
    for x in filter(None, (x.strip().upper() for x in s.split(','))):
        m = re.fullmatch(r'(?:(\d{1,3})\s*-\s*)?(\d{1,3})', x)
        if m: aus += [str(n) for n in range(int(m[1] or 1), int(m[2]) + 1)]
        elif re.fullmatch(r'[A-Z][A-Z0-9+]{0,7}', x): aus.append(x)
        else: raise Fehler(f'Ports: „{x}“ verstehe ich nicht. Beispiel: 24, SFP1, SFP2')
    if len(aus) > 128: raise Fehler('Mehr als 128 Ports gehen nicht')
    if len(set(aus)) < len(aus): raise Fehler('Ports: Ein Port kommt doppelt vor')
    return aus


def ganz(v, name, von, bis):
    if v == '': return None
    if not re.fullmatch(r'\d{1,3}', v) or not von <= int(v) <= bis: raise Fehler(f'{name}: bitte eine Zahl von {von} bis {bis}')
    return int(v)


def belegte_he(z): return set(range(int(z['he']), int(z['he']) + int(z['he_hoehe'] or 1))) if z['he'].isdigit() and (z['he_hoehe'] or '1').isdigit() and z['status'] != 'entfernt' else set()


def rack(db, b, wer):
    """Rack anlegen oder ändern. Ein Rack ist ein Ort, fehlt er, entsteht er mit."""
    o = text(b.get('id') or b.get('ort'), 8).upper()
    if not re.fullmatch(r'[A-Z][A-Z0-9]{1,5}', o): raise Fehler('Kürzel: 2 bis 6 Zeichen, nur Buchstaben und Ziffern')
    if b.get('neu') and kuerzel_von(o) in KUERZEL: raise Fehler(f'{o} sieht aus wie eine Leitungsnummer. Nimm ein anderes Kürzel.')
    alt = hole(db, 'racks', o)
    if b.get('neu') and alt: raise Fehler(f'{o} ist schon ein Rack', 409)
    if not b.get('neu') and not alt: raise Fehler(f'{o} gibt es nicht', 404)
    neu = {s: text(b[s]) for s in ('he', 'zaehlung', 'einbau', 'offen') if s in b}
    if 'zaehlung' in neu: neu['zaehlung'] = neu['zaehlung'].removeprefix('von ')
    he = ganz(neu.get('he', (alt or {}).get('he', '')), 'Höheneinheiten', 1, 60)
    if neu.get('zaehlung', '') not in ('', 'unten', 'oben'): raise Fehler('Zählung: unten oder oben')
    for x in filter(None, (x.strip() for x in neu.get('einbau', '').split(','))):
        m = re.fullmatch(r'(\d{1,2})(?:\s*-\s*(\d{1,2}))?\s+\S.*', x)
        if not m: raise Fehler(f'Zubehör: „{x}“ braucht vorn die Höheneinheit, zum Beispiel 3 Fachboden')
        if not 1 <= int(m[1]) <= int(m[2] or m[1]) <= (he or 60): raise Fehler(f'Zubehör: „{x}“ passt nicht ins Rack')
    oben = max((max(belegte_he(z), default=0) for z in liste(db, 'netzgeraete') if z['ort'] == o), default=0)
    if he and oben > he: raise Fehler(f'HE {oben} ist belegt, das Rack kann nicht kleiner sein')
    if not hole(db, 'orte', o):
        name, g = text(b.get('name'), 60), text(b.get('geschoss'), 10)
        if not name: raise Fehler('Der Name fehlt')
        r = db.execute("SELECT daten FROM ablage WHERE name='grundriss'").fetchone()
        if g not in {z['kuerzel'] for z in json.loads(r[0])['geschosse']}: raise Fehler('Unbekanntes Geschoss')
        lege(db, 'orte', {'kuerzel': o, 'name': name, 'art': 'Technik'}, wer)
        lege(db, 'lage', {'objekt': o, 'geschoss': g, 'sicher': 'nein', 'hinweis': 'Lage noch offen'}, wer)
    lege(db, 'racks', {'ort': o, **({} if alt else {'beleg': 'J'}), **neu}, wer)
    return {'id': o}


FELDER_NETZ = 'ort geschoss raum art bezeichnung typ bauart ports he he_hoehe auflegung status offen'.split()


def netzgeraet(db, b, wer):
    """Patchfeld, Switch, Dose usw. anlegen oder ändern. Die ID vergibt der Server: NS-X01 mit Ort, ND3T4 (Dose) und NK001 ohne."""
    i = text(b.get('id'), 20); alt = hole(db, 'netzgeraete', i) if i else None
    if i and not alt: raise Fehler(f'{i} gibt es nicht', 404)
    neu = {s: text(b[s], 60 if s != 'offen' else 400) for s in FELDER_NETZ if s in b}
    z = {**{s: '' for s in FELDER_NETZ}, **(alt or {}), **neu}
    if z['art'] not in NETZ: raise Fehler('Die Art fehlt')
    if z['ort'] and not hole(db, 'orte', z['ort']): raise Fehler(f"Den Ort {z['ort']} gibt es nicht. Einen Raum trägst du unter Raum ein.")
    if z['bauart'] not in ('', 'Keystone', 'fest'): raise Fehler('Bauart: Keystone oder fest')
    if z['status'] not in ('', 'Bestand', 'geplant'): raise Fehler('Unbekannter Stand')
    R = hole(db, 'racks', z['ort'])
    hoechst = int(R['he']) if R and R['he'].isdigit() else 60
    he, h = ganz(z['he'], 'Höheneinheit', 1, hoechst), ganz(z['he_hoehe'], 'Höhe in HE', 1, 20)
    if he and not R: raise Fehler('Höheneinheiten gibt es nur in einem Rack')
    if he and he + (h or 1) - 1 > hoechst: raise Fehler(f'Das Gerät ragt über HE {hoechst} hinaus')
    for x in liste(db, 'netzgeraete'):
        if NETZ[z['art']].get('klein') and NETZ.get(x['art'], {}).get('klein'): continue  # stehen nebeneinander auf dem Fachboden
        if he and x['id'] != i and x['ort'] == z['ort'] and (d := belegte_he(x) & belegte_he(z)): raise Fehler(f"HE {min(d)} ist schon mit {x['id']} belegt", 409)
    namen = portnamen(z['ports'])
    if i:
        for p in db.execute('SELECT * FROM ports WHERE geraet=?', (i,)):
            if p['port'] not in namen and any(p[s] for s in ('bezeichnung', 'patch', 'ziel')): raise Fehler(f"Port {p['id']} ist noch belegt")
        for w in kabel_am_geraet(db, i):
            for e in (w['von'], w['nach']):
                if namen and e.startswith(i + ':') and e[len(i) + 1:] not in namen: raise Fehler(f"An {e} steckt noch {w['id']}")
    else:
        frei = z['art'] == 'Dose' or not z['ort']
        k = ('ND' if z['art'] == 'Dose' else 'NK') if frei else f"{z['ort']}-{NETZ[z['art']]['kuerzel']}"
        da = {r[0] for t in ('netzgeraete', 'geraete', 'kreise') for r in db.execute(f'SELECT id FROM {t}')}
        n = 1 + max((int(x[len(k):]) for x in da if re.fullmatch(re.escape(k) + r'\d+', x)), default=0)
        i = naechste(db, k) if k == 'ND' else f'{k}{n:03d}' if frei else f'{k}{n:02d}'; neu['beleg'] = 'J'
    lege(db, 'netzgeraete', {'id': i, **neu}, wer)
    return {'id': i}


PORTID = re.compile(r'[A-Z0-9][A-Z0-9-]*:[A-Z0-9+]{1,8}')


def kabel_am_geraet(db, g): return [dict(w) for w in db.execute("SELECT * FROM kabel WHERE status!='entfernt' AND (von LIKE ? OR nach LIKE ?)", (g + ':%', g + ':%'))]


def kabel_an(db, p):
    """Fest verlegtes Kabel an einem Port. Quelle sind von und nach des Kabels."""
    r = db.execute("SELECT * FROM kabel WHERE status!='entfernt' AND (von=? OR nach=?)", (p, p)).fetchone()
    return dict(r) if r else None


def port_pruefen(db, i):
    """Vorhandenen Port in Großschreibung, sonst Fehler. Bei Geräten ohne Portliste gilt jeder Name."""
    i = i.upper(); g, _, name = i.rpartition(':'); N = hole(db, 'netzgeraete', g)
    if not PORTID.fullmatch(i) or not (N or hole(db, 'geraete', g)) or N and (N['status'] == 'entfernt' or N['ports'] and name not in portnamen(N['ports'])): raise Fehler(f'{i} gibt es nicht', 404)
    return i


def port_satz(db, i): return hole(db, 'ports', i) or {**{s: '' for s in TABELLEN['ports'][1]}, 'id': i, 'geraet': i.rpartition(':')[0], 'port': i.rpartition(':')[2], 'beleg': 'J'}


def patch_an(db, i):
    """Womit ein Port per Patchkabel verbunden ist, egal an welchem Ende es eingetragen ist"""
    r = db.execute("SELECT patch FROM ports WHERE id=? AND patch!=''", (i,)).fetchone() or db.execute('SELECT id FROM ports WHERE patch=?', (i,)).fetchone()
    return r[0] if r else ''


def port(db, b, wer):
    """Port ändern. Das feste Kabel steht in kabel.von und kabel.nach, das Patchkabel an beiden Ports."""
    i = port_pruefen(db, text(b.get('id'), 30)); alt = port_satz(db, i)
    neu = {s: text(b[s]) for s in ('bezeichnung', 'ziel', 'status', 'hinweis', 'offen') if s in b}
    if neu.get('status', '') not in ('', 'belegt', 'reserviert', 'frei'): raise Fehler('Unbekannter Stand')
    belegen = lambda z: {**z, 'status': 'belegt' if z['status'] in ('', 'frei') else z['status']}

    if 'patch' in b:
        p, vor = text(b['patch'], 30).upper(), patch_an(db, i)
        if ':' in p:
            port_pruefen(db, p)
            if p == i: raise Fehler('Ein Port lässt sich nicht mit sich selbst verbinden')
            x = patch_an(db, p)
            if x and x != i: raise Fehler(f'{p} ist schon mit {x} gepatcht', 409)
        elif p and not (hole(db, 'netzgeraete', p) or hole(db, 'geraete', p)): raise Fehler(f'{p} gibt es nicht')
        if vor and vor != p and ':' in vor: lege(db, 'ports', {'id': vor, 'patch': ''}, wer)
        if ':' in p: lege(db, 'ports', belegen({**port_satz(db, p), 'patch': i}), wer)
        neu['patch'] = p

    if 'kabel' in b:
        w, da = text(b['kabel'], 12), kabel_an(db, i)
        w = 'neu' if w.lower() == 'neu' else w.upper()
        if not w and text(b.get('gegen')): raise Fehler('Zum anderen Ende fehlt das feste Kabel. Trag seine Nummer ein oder „neu“.')
        if da and w != da['id']:  # abgeklemmt: Das Ende zeigt nur noch auf das Gerät
            lege(db, 'kabel', {'id': da['id'], 'von' if da['von'] == i else 'nach': alt['geraet']}, wer)
        if w:
            W = None if w == 'neu' else hole(db, 'kabel', w)
            if w != 'neu' and (not W or W['status'] == 'entfernt'): raise Fehler(f'{w} gibt es nicht')
            ende = text(b.get('gegen'), 60) or '?'
            if ':' in ende and ' ' not in ende:
                ende = port_pruefen(db, ende)
                if ende == i: raise Fehler('Ein Kabel braucht zwei verschiedene Enden')
                x = kabel_an(db, ende)
                if x and x['id'] != w: raise Fehler(f"An {ende} steckt schon {x['id']}", 409)
                if hole(db, 'netzgeraete', ende.rpartition(':')[0]): lege(db, 'ports', belegen(port_satz(db, ende)), wer)
            dreh = W and (W['nach'] == i or W['von'] == ende != '?')
            enden = {'von': ende, 'nach': i} if dreh else {'von': i, 'nach': ende}
            if W: lege(db, 'kabel', {'id': w, **enden}, wer)
            else:
                w = naechste(db, kuerzel_neu(db, 'netzwerk', text(b.get('typ'), 30))); name = neu.get('bezeichnung') or neu.get('ziel') or f'Netzwerk {i}'
                lege(db, 'kabel', {'id': w, **enden, 'bezeichnung': name[:60], 'typ': text(b.get('typ'), 30) or '?', 'adern': '?', 'querschnitt_mm2': '?', 'status': 'Bestand', 'etikett': 'bereit' if ende != '?' and len(name) <= 22 else 'klären', 'beleg': 'J', 'gewerk': 'netzwerk'}, wer)
    z = {**alt, **neu}
    lege(db, 'ports', belegen(z) if z['patch'] or kabel_an(db, i) else z, wer)
    return {'id': i, 'kabel': (kabel_an(db, i) or {}).get('id', '')}


def geraet_entfernen(db, i, wer):
    """Gerät bleibt mit Stand 'entfernt' stehen, seine Ports und die Patchkabel dorthin verschwinden."""
    for w in kabel_am_geraet(db, i): raise Fehler(f"{w['id']} steckt noch an {w['von'] if w['von'].startswith(i + ':') else w['nach']}. Erst dort herausnehmen.")
    for p in db.execute('SELECT id FROM ports WHERE geraet!=? AND (patch=? OR patch LIKE ?)', (i, i, i + ':%')).fetchall(): lege(db, 'ports', {'id': p[0], 'patch': ''}, wer)
    for p in db.execute('SELECT * FROM ports WHERE geraet=?', (i,)).fetchall():
        db.execute('DELETE FROM ports WHERE id=?', (p['id'],)); protokoll(db, wer, 'ports', p['id'], dict(p), None)
    lege(db, 'netzgeraete', {'id': i, 'status': 'entfernt'}, wer)
    return {'id': i}


def netz(db, b, wer):
    f = {'racks': rack, 'netzgeraete': netzgeraet, 'ports': port}.get(b.get('tabelle'))
    if not f: raise Fehler('Unbekannte Tabelle')
    return f(db, b, wer)


# ---------------------------------------------------------------- Verlauf im Raum
OBJEKT = 'id ebene name kurz text offen quelle stand r'.split()


def raum_laden(db, L, stand):
    """leitungen.json in die Tabellen. Für die Wege ist die Datei die Quelle, deshalb jedes Mal ganz."""
    for t in ('wegpunkte', 'wegstuecke', 'objekte'): db.execute(f'DELETE FROM {t}')
    for o in L['objekte']:
        db.execute(f'INSERT INTO objekte ({",".join(OBJEKT)}, leitung, label, kasten, filter) VALUES ({",".join("?" * 13)})',
                   [o.get(s) for s in OBJEKT] + [o.get('kabel'), json.dumps(o['label']), *(json.dumps(o[s]) if o.get(s) else None for s in ('kasten', 'filter'))])
        for s in o.get('teile', []) + ([o['band']] if 'band' in o else []):
            nr = db.execute('INSERT INTO wegstuecke (objekt, stand, breite, geschoss) VALUES (?,?,?,?)', (o['id'], s.get('stand'), s.get('breite'), s.get('geschoss'))).lastrowid
            db.executemany('INSERT INTO wegpunkte VALUES (?,?,?,?,?)', [(nr, i, *p) for i, p in enumerate(s['p'])])
    for n, d in (('raum', {k: v for k, v in L.items() if k != 'objekte'}), ('raum_stand', stand)):
        db.execute('INSERT OR REPLACE INTO ablage VALUES (?,?)', (n, json.dumps(d, ensure_ascii=False)))


MODELL = DATEN / 'verlauf/haus-im-zeitverlauf.html'


def modell(db, b, wer):
    """Hausmodell und Leitungswege speichern. Beide liegen bei den Daten, nicht im Programm."""
    html, L = b.get('html'), b.get('leitungen')
    if html is None and L is None: raise Fehler('Es fehlt eine Datei')
    if html is not None and not (isinstance(html, str) and re.match(r'\s*<!doctype html', html, re.I)): raise Fehler('haus-im-zeitverlauf.html ist keine HTML-Seite')
    if L is not None:
        try: raum_laden(db, L, jetzt())
        except (KeyError, TypeError, AttributeError, ValueError, sqlite3.Error) as e: raise Fehler(f'leitungen.json passt nicht: {e!r}')
    if html is not None:
        MODELL.parent.mkdir(exist_ok=True)
        neu = MODELL.with_suffix('.neu'); neu.write_text(html, encoding='utf-8'); neu.replace(MODELL)
    merke(db, **({'html': html} if html is not None else {}), **({'leitungen': L} if L is not None else {}))
    protokoll(db, wer, 'modell', '', None, {'html': html is not None, 'leitungen': len(L['objekte']) if L is not None else None})
    return {'ok': 1}


# ---------------------------------------------------------------- Eigene Seiten
SEITEN = DATEN / 'seiten'
SEITENDATEI = re.compile(r'[^/\\\x00-\x1f.][^/\\\x00-\x1f]{0,150}\.html?', re.I)
# Fremdes HTML bekommt eine eigene Herkunft: Es kommt nicht an die App, nicht an Home Assistant und nicht an dessen Anmeldung im Browser.
SEITENSCHUTZ = 'sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads allow-forms allow-modals'
# Aus dem abgeschotteten Rahmen heraus schickt der Browser das Sitzungscookie von Home Assistant nicht mit. Links auf andere Dateien der Seite
# öffnet deshalb die App, und was die Seite in einen eigenen iframe lädt, holt die App und reicht es hinein, auch über mehrere Ebenen.
SEITENLINKS = rb"""
<script>(()=>{if(parent===window)return;const ordner=new URL('.',document.baseURI),warten=new Map,gesetzt=new WeakSet;
const datei=h=>{try{const u=new URL(h,document.baseURI);return u.href.startsWith(ordner.href)&&/\.html?$/i.test(u.pathname)?{seitendatei:decodeURIComponent(u.pathname.slice(ordner.pathname.length)),anker:u.hash}:null}catch{return null}};
addEventListener('click',e=>{const a=e.target.closest&&e.target.closest('a[href]'),h=a&&a.getAttribute('href');if(!h||e.defaultPrevented||a.hasAttribute('download')||h[0]==='#')return;const d=datei(h);
if(d){e.preventDefault();parent.postMessage(d,'*')}else if(/^https?:/.test(a.href)){e.preventDefault();open(a.href,'_blank','noopener')}});
const rahmen=f=>{const h=f.getAttribute('src'),d=h&&datei(h);if(!d){if(gesetzt.delete(f))f.removeAttribute('srcdoc');return}const id=Math.random().toString(36).slice(2);warten.set(id,html=>{if(f.getAttribute('src')===h){gesetzt.add(f);f.srcdoc=html}});parent.postMessage({...d,rahmen:id},'*')};
const suche=k=>{if(k.nodeType===1){if(k.matches('iframe[src]'))rahmen(k);k.querySelectorAll('iframe[src]').forEach(rahmen)}};suche(document.documentElement);
new MutationObserver(l=>{for(const m of l)m.type==='attributes'?m.target.matches('iframe')&&rahmen(m.target):m.addedNodes.forEach(suche)}).observe(document,{subtree:true,childList:true,attributes:true,attributeFilter:['src']});
addEventListener('message',e=>{const m=e.data;if(!m)return;if(e.source===parent){if(warten.has(m.rahmen)){warten.get(m.rahmen)(m.html);warten.delete(m.rahmen)}}
else if(typeof m.seitendatei==='string'){if(m.rahmen)warten.set(m.rahmen,html=>e.source.postMessage({rahmen:m.rahmen,html},'*'));parent.postMessage(m,'*')}})})()</script>
"""


def natuerlich(s): return [(0, int(x), '') if x.isdigit() else (1, 0, x) for x in re.split(r'([0-9]+)', s.lower()) if x]


def seiten(db):
    """Dateien je Seite in natürlicher Reihenfolge, die neueste Fassung also zuletzt"""
    aus = []
    for r in db.execute('SELECT * FROM seiten ORDER BY folge, rowid'):
        d = sorted((p for p in (SEITEN / r['id']).glob('*') if SEITENDATEI.fullmatch(p.name)), key=lambda p: natuerlich(p.name))
        aus.append({'id': r['id'], 'name': r['name'], 'dateien': [{'name': p.name, 'bytes': (s := p.stat()).st_size, 'zeit': datetime.fromtimestamp(s.st_mtime).astimezone().isoformat(timespec='seconds')} for p in d]})
    return aus


def seite(db, b, wer):
    """Eigene Seiten: anlegen, umbenennen, sortieren, löschen, Dateien dazu oder weg"""
    tu, i, name = b.get('tu'), text(b.get('id'), 60), text(b.get('name'), 40)
    da = [r[0] for r in db.execute('SELECT id FROM seiten ORDER BY folge, rowid')]
    if tu == 'neu' or tu == 'datei' and b.get('ordner'):
        # Der Ordner im ZIP legt fest, zu welcher Seite eine Datei gehört. Er bleibt, auch wenn die Seite in der App anders heißt.
        name = name or text(b.get('ordner'), 40)
        s = name.lower().translate(str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss'}))
        i = re.sub(r'[^a-z0-9]+', '-', unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()).strip('-')
        if not i: raise Fehler('Der Name fehlt')
        if tu == 'neu' and i in da: raise Fehler(f'Eine Seite „{name}“ gibt es schon', 409)
        if i not in da:
            db.execute('INSERT INTO seiten SELECT ?, ?, COALESCE(MAX(folge), 0) + 1 FROM seiten', (i, name)); protokoll(db, wer, 'seiten', i, None, {'name': name})
    elif tu == 'ordnen':
        ids = b.get('ids')
        if not isinstance(ids, list) or sorted(map(str, ids)) != sorted(da): raise Fehler('Die Seiten haben sich inzwischen geändert, lade die App neu', 409)
        db.executemany('UPDATE seiten SET folge=? WHERE id=?', [(n, x) for n, x in enumerate(ids, 1)])
        return {'ok': 1}
    elif i not in da: raise Fehler('Diese Seite gibt es nicht', 404)
    ordner = SEITEN / i
    if tu == 'umbenennen':
        if not name: raise Fehler('Der Name fehlt')
        alt = db.execute('SELECT name FROM seiten WHERE id=?', (i,)).fetchone()[0]
        db.execute('UPDATE seiten SET name=? WHERE id=?', (name, i)); protokoll(db, wer, 'seiten', i, {'name': alt}, {'name': name})
    elif tu == 'loeschen':
        db.execute('DELETE FROM seiten WHERE id=?', (i,)); shutil.rmtree(ordner, ignore_errors=True); protokoll(db, wer, 'seiten', i, {'id': i}, None)
    elif tu in ('datei', 'datei_loeschen'):
        d = b.get('datei')
        if not isinstance(d, str) or not SEITENDATEI.fullmatch(d): raise Fehler('Eine Seite besteht aus HTML-Dateien')
        if tu == 'datei_loeschen': (ordner / d).unlink(missing_ok=True)
        else:
            html = b.get('html')
            if not isinstance(html, str) or not re.match(r'\ufeff?\s*(<!--.*?-->\s*)*<(!doctype html|html)\b', html, re.I | re.S): raise Fehler(f'{d} ist keine HTML-Seite')
            ordner.mkdir(parents=True, exist_ok=True)
            neu = ordner / '.neu'; neu.write_text(html, encoding='utf-8'); neu.replace(ordner / d)
        protokoll(db, wer, 'seiten', i, None, {tu: d})
    elif tu != 'neu': raise Fehler('Unbekannte Aktion')
    return {'id': i}


def wegstand(st, w):
    """Ob eine nummerierte Leitung geplant ist, steht nur in kabel und rohre"""
    return st if not w else 'geplant' if w['status'] == 'geplant' else 'angenommen' if st == 'geplant' else st


def haustiefe(db):
    """y im 2D-Plan = haustiefe - d. Ohne Angabe die tiefste Kante des Hauses im Grundriss."""
    r = db.execute("SELECT daten FROM ablage WHERE name='grundriss'").fetchone()
    g = json.loads(r[0]) if r else {}
    t = (g.get('plan') or {}).get('tiefe')
    return t if t is not None else max((p[1] for x in g.get('geschosse', []) if not x.get('auf') for p in x.get('umriss') or []), default=0)


def wege_im_plan(db, d):
    """Hängt den Leitungen im 2D-Plan ihren Verlauf aus wegstuecke an: teile = [{geschoss, stand, p: [[x, y, h]]}].
    x und y wie im Plan des Wohnhauses, Ursprung hinten links. Nur wenn jedes Teilstück ein Geschoss hat."""
    verz, teile, tiefe = {z['id']: z for t in ('kabel', 'rohre') for z in d[t]}, {}, haustiefe(db)
    for s in db.execute('SELECT s.nr, s.stand, s.geschoss, o.leitung FROM wegstuecke s JOIN objekte o ON o.id = s.objekt WHERE s.breite IS NULL ORDER BY s.nr'):
        if s['leitung'] in verz:
            p = [[r['x'], round(tiefe - r['d'], 3), r['h']] for r in db.execute('SELECT x, d, h FROM wegpunkte WHERE stueck=? ORDER BY folge', (s['nr'],))]
            teile.setdefault(s['leitung'], []).append({'geschoss': s['geschoss'], 'stand': wegstand(s['stand'], verz[s['leitung']]), 'p': p})
    teile = {i: t for i, t in teile.items() if all(s['geschoss'] for s in t)}
    da = {w['kabel'] for w in d['wege']}
    d['wege'] = [{**w, **({'teile': teile[w['kabel']]} if w['kabel'] in teile else {})} for w in d['wege']] + [
        {'kabel': i, 'von': verz[i]['von'], 'nach': verz[i]['nach'], 'teile': t} for i, t in teile.items() if i not in da]
    return d


def raum(db):
    """Aufbau wie leitungen.json. Name und Status nummerierter Leitungen kommen aus kabel und rohre."""
    r = db.execute("SELECT daten FROM ablage WHERE name='raum'").fetchone()
    if not r: raise Fehler('Noch keine Leitungen fürs Hausmodell', 404)
    punkte, stuecke, aus = {}, {}, []
    for p in db.execute('SELECT * FROM wegpunkte ORDER BY stueck, folge'): punkte.setdefault(p['stueck'], []).append([p['x'], p['d'], p['h']])
    for s in db.execute('SELECT * FROM wegstuecke ORDER BY nr'): stuecke.setdefault(s['objekt'], []).append(s)
    verz = {z['id']: z for t in ('kabel', 'rohre') for z in db.execute(f'SELECT id, bezeichnung, status FROM {t}')}
    for o in db.execute('SELECT * FROM objekte ORDER BY rowid'):
        w = verz.get(o['leitung'])
        if w and w['status'] == 'entfernt': continue
        z = {s: o[s] for s in OBJEKT if o[s] is not None}
        z['label'] = json.loads(o['label'])
        if o['leitung']: z['kabel'] = o['leitung']
        for s in ('kasten', 'filter'):
            if o[s]: z[s] = json.loads(o[s])
        for s in stuecke.get(o['id'], []):
            if s['breite'] is not None: z['band'] = {'breite': s['breite'], 'p': punkte[s['nr']]}; continue
            z.setdefault('teile', []).append({'stand': wegstand(s['stand'], w), **({'geschoss': s['geschoss']} if s['geschoss'] else {}), 'p': punkte[s['nr']]})
        if w: z['name'] = w['bezeichnung']
        aus.append(z)
    return {**json.loads(r[0]), 'objekte': aus}


# ---------------------------------------------------------------- Haus-Chat
chats = chat.Auftraege(DATEN / 'leitungsplan.sqlite')


def wissen(db, b, wer):
    """wissen.json für den Chat einspielen, ersetzt das vorige Wissen"""
    try: r = chat.einspielen(db, b.get('wissen'))
    except chat.ChatFehler as e: raise Fehler(str(e))
    merke(db, wissen=b['wissen'])
    protokoll(db, wer, 'wissen', '', None, r)
    return {'ok': 1, **r}


def chat_stand(db):
    """None: kein Chat eingerichtet. Sonst, was noch fehlt. Leer heißt bereit."""
    k, w = str(einstellungen().get('chat_schluessel') or '').strip(), db.execute("SELECT 1 FROM ablage WHERE name='chat'").fetchone()
    if not k and not w: return None
    return {'fehlt': 'In den Einstellungen der App fehlt der API-Schlüssel (chat_schluessel).' if not k else '' if w else 'Es fehlt noch wissen.json. Einspielen kannst du sie ganz unten auf der Seite.'}


def fragen(b):
    """startet eine Frage im Hintergrund. Läuft ohne Schloss und ohne Transaktion, die Antwort dauert."""
    o = einstellungen()
    try: return chats.starten(b.get('frage'), b.get('verlauf'), str(o.get('chat_schluessel') or '').strip(), o.get('chat_modell') or chat.MODELL)
    except chat.ChatFehler as e: raise Fehler(str(e))


# ---------------------------------------------------------------- Export
def kopie(ziel):
    """saubere Kopie der laufenden Datenbank"""
    q = verbinde(); z = sqlite3.connect(ziel)
    try: q.backup(z)
    finally: z.close(); q.close()


def exportdateien():
    """Dateiname -> Text, im Format der CSV-Dateien, siehe DOCS.md"""
    db = verbinde()
    try:
        d = alles(db); r = db.execute("SELECT daten FROM ablage WHERE name='grundriss'").fetchone()
        B = basis(db)
        try: L = raum(db)
        except Fehler: L = None
    finally: db.close()
    a = {}
    for t, (datei, _) in TABELLEN.items(): a[f'daten/{datei}.csv'] = csv_text(t, d[t])
    a['abgleich/basis.json'] = json.dumps(B, ensure_ascii=False, indent=0)
    if L:  # Aufbau wie leitungen.json, ein Objekt je Zeile
        j = lambda x: json.dumps(x, ensure_ascii=False)
        kopf = ''.join(f' {j(k)}: {j(v)},\n' for k, v in L.items() if k != 'objekte')
        a['daten/leitungen.json'] = '{\n' + kopf + ' "objekte": [\n' + ',\n'.join('  ' + j(o) for o in L['objekte']) + '\n ]\n}\n'
    a['daten/wege.yaml'] = '# Vom Leitungsplan exportiert.\n' + ''.join('- ' + json.dumps(w, ensure_ascii=False) + '\n' for w in d['wege'])
    a['notizen.json'] = json.dumps(d['notizen'], ensure_ascii=False, indent=1, sort_keys=True) + '\n'
    if r: a['uebersicht/grundriss.json'] = r[0] + '\n'
    return a


def exportieren(ziel):
    for n, t in exportdateien().items():
        p = ziel / n; p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.read_text(encoding='utf-8') == t: continue
        tmp = p.with_name(p.name + '.neu'); tmp.write_text(t, encoding='utf-8'); tmp.replace(p)


def einstellungen():
    try: return json.loads((DATEN / 'options.json').read_text(encoding='utf-8'))
    except (OSError, ValueError): return {}


def git_export(o):
    """CSV-Stand in einen eigenen Branch schreiben. Das Token geht nur über die Umgebung an git."""
    url, zweig, ordner = o.get('git_repo', ''), o.get('git_branch') or 'leitungsplan-export', (o.get('git_ordner') or 'leitungsplan').strip('/')
    if not url: return None
    if not url.startswith('https://') or '@' in url: raise Fehler('git_repo muss mit https:// beginnen und darf kein Token enthalten')
    if zweig in ('master', 'main'): raise Fehler('git_branch darf nicht master oder main sein')
    if '..' in pathlib.PurePosixPath(ordner).parts or not re.fullmatch(r'[\w./-]+', zweig) or '..' in zweig or zweig.startswith('-'): raise Fehler('git_branch oder git_ordner ist ungültig')
    helfer = DATEN / 'askpass.sh'
    helfer.write_text('#!/bin/sh\ncase "$1" in Username*) echo x-access-token;; *) printf %s "$GIT_TOKEN";; esac\n'); helfer.chmod(0o700)
    umg = {**os.environ, 'GIT_ASKPASS': str(helfer), 'GIT_TOKEN': o.get('git_token') or '', 'GIT_TERMINAL_PROMPT': '0', 'HOME': str(DATEN)}

    def git(*a, wo=None, pruefen=True):
        r = subprocess.run(['git', *a], cwd=wo, env=umg, capture_output=True, text=True, timeout=180)
        if pruefen and r.returncode: raise Fehler(f'git {a[0]}: {(r.stderr or r.stdout).strip()[-300:]}')
        return r
    with tempfile.TemporaryDirectory() as t:
        da = git('ls-remote', '--exit-code', '--heads', url, zweig, pruefen=False)
        if da.returncode not in (0, 2): raise Fehler(f'git ls-remote: {da.stderr.strip()[-300:]}')
        git('clone', '-q', '--depth', '1', *(['--branch', zweig] if da.returncode == 0 else []), url, t)
        if da.returncode == 2: git('checkout', '-q', '-b', zweig, wo=t)
        exportieren(pathlib.Path(t) / ordner)
        git('add', '-A', '--', ordner, wo=t)
        if git('diff', '--cached', '--quiet', wo=t, pruefen=False).returncode == 0: return 'unverändert'
        git('-c', 'user.name=Leitungsplan', '-c', 'user.email=leitungsplan@localhost', 'commit', '-q', '-m', f'leitungsplan: Export vom {datetime.now():%d.%m.%Y %H:%M}', wo=t)
        git('push', '-q', 'origin', f'HEAD:refs/heads/{zweig}', wo=t)
    return 'übertragen'


status = {'dateien': '', 'git': ''}


def exportlauf(warte=60):
    """schreibt nach jeder Änderung, sobald eine Minute Ruhe ist. Bei Fehlern nach 30 Minuten erneut."""
    while True:
        geaendert.wait()
        while geaendert.is_set(): geaendert.clear(); time.sleep(warte)
        gut = True
        for name, f in (('dateien', lambda: (exportieren(EXPORT), 'geschrieben')[1]), ('git', lambda: git_export(einstellungen()))):
            try: e = f(); status[name] = f'{e} am {datetime.now():%d.%m.%Y um %H:%M}' if e else ''
            except Exception as x:
                gut = False; status[name] = f'Fehler am {datetime.now():%d.%m.%Y um %H:%M}: {x}'
            if status[name]: print(f'Export {name}: {status[name]}', flush=True)
        if not gut: threading.Timer(1800, geaendert.set).start()


# ---------------------------------------------------------------- Webserver
AKTIONEN = {'seite': seite, 'import': einspielen, 'abgleich': abgleichen, 'modell': modell, 'wissen': wissen, 'aendern': aendern, 'netz': netz, 'leitung': leitung, 'duplex': duplex_neu, 'stromkreis': stromkreis, 'lage': position, 'notiz': notiz, 'entfernen': entfernen}
TYP = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8', '.woff2': 'font/woff2'}


class Dienst(ThreadingHTTPServer):
    request_queue_size = 64  # Vorgabe ist 5, bei vielen Anfragen zugleich gingen sonst welche verloren


class Seite(BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version = 'Leitungsplan', '', 'HTTP/1.1'
    timeout = 60

    def log_message(self, f, *a): pass

    def sende(self, code, inhalt, typ=TYP['.json'], **kopf):
        b = inhalt if isinstance(inhalt, bytes) else json.dumps(inhalt, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {'Content-Type': typ, 'Content-Length': len(b), 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache', **{k.replace('_', '-'): v for k, v in kopf.items()}}.items(): self.send_header(k, str(v))
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(b)

    def darf(self):
        if INGRESS is None or self.client_address[0] in INGRESS: return True
        self.close_connection = True; self.sende(403, {'fehler': 'Nur über Home Assistant erreichbar'}); return False

    def do_GET(self):
        if not self.darf(): return
        p = '/' + self.path.split('?')[0].lstrip('/')
        try:
            if p == '/api/daten':
                with schloss:
                    db = verbinde()
                    try: d = {**wege_im_plan(db, alles(db)), 'chat': chat_stand(db), 'datenstand': datenstand(db), 'seiten': seiten(db)}
                    finally: db.close()
                return self.sende(200, {**d, 'export': status, 'modell': MODELL.exists()})
            if p == '/api/leitungen.json':
                with schloss:
                    db = verbinde()
                    try: d = raum(db)
                    finally: db.close()
                return self.sende(200, d)
            if p.startswith('/api/chat/'):
                z = chats.stand(p.removeprefix('/api/chat/'))
                return self.sende(200, z) if z else self.sende(404, {'fehler': 'Die Frage ist nicht mehr bekannt, die App wurde wohl neu gestartet. Bitte noch einmal fragen.'})
            if p == '/api/grundriss':
                db = verbinde()
                try: r = db.execute("SELECT daten FROM ablage WHERE name='grundriss'").fetchone()
                finally: db.close()
                return self.sende(200, r[0].encode()) if r else self.sende(404, {'fehler': 'Noch kein Grundriss eingespielt'})
            if p == '/api/export.zip':
                f = io.BytesIO()
                with tempfile.TemporaryDirectory() as t, zipfile.ZipFile(f, 'w', zipfile.ZIP_DEFLATED) as z:
                    for n, i in exportdateien().items(): z.writestr(n, i)
                    k = pathlib.Path(t) / 'k.sqlite'; kopie(k); z.write(k, 'leitungsplan.sqlite')
                return self.sende(200, f.getvalue(), 'application/zip', Content_Disposition=f'attachment; filename="leitungsplan-{datetime.now():%Y-%m-%d}.zip"')
            if p == '/verlauf/' + MODELL.name:
                return self.sende(200, MODELL.read_bytes(), TYP['.html']) if MODELL.exists() else self.sende(404, {'fehler': 'Noch kein Hausmodell eingespielt'})
            if m := re.fullmatch(r'/seiten/([a-z0-9-]+)/([^/]+)', urllib.parse.unquote(p)):
                f = SEITEN / m[1] / m[2]
                if not SEITENDATEI.fullmatch(m[2]) or not f.is_file(): return self.sende(404, {'fehler': 'Diese Seite gibt es nicht'})
                return self.sende(200, f.read_bytes() + SEITENLINKS, TYP['.html'], Content_Security_Policy=SEITENSCHUTZ)
            d = (WWW / (p.lstrip('/') or 'index.html')).resolve()
            if WWW in d.parents and d.is_file() and d.suffix in TYP: return self.sende(200, d.read_bytes(), TYP[d.suffix])
            self.sende(404, {'fehler': 'Nicht gefunden'})
        except Fehler as e: self.sende(e.code, {'fehler': str(e)})
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception as e:
            print(f'Fehler bei {p}: {e!r}', flush=True); self.sende(500, {'fehler': 'Interner Fehler, siehe Protokoll der App'})

    do_HEAD = do_GET

    def do_POST(self):
        if not self.darf(): return
        a = self.path.split('?')[0].lstrip('/').removeprefix('api/')
        try:
            n = int(self.headers.get('Content-Length') or 0)
            if a not in AKTIONEN and a not in ('chat', 'kennung') or n > (MAX_SEITE if a == 'seite' else MAX_BYTES) or n <= 0:
                self.close_connection = True; raise Fehler('Unbekannte oder zu große Anfrage')
            roh = self.rfile.read(n)
            # Formulare fremder Seiten können kein JSON schicken
            if self.headers.get_content_type() != 'application/json': raise Fehler('JSON erwartet', 415)
            try: b = json.loads(roh)
            except ValueError: raise Fehler('Kein gültiges JSON')
            if not isinstance(b, dict): raise Fehler('Kein gültiges JSON')
            if a == 'chat': return self.sende(200, fragen(b))
            if a == 'kennung': return self.sende(200, kennung_pruefen(b))
            wer = text(self.headers.get('X-Remote-User-Name') or self.headers.get('X-Remote-User-Id') or 'unbekannt', 80)
            with schloss:
                db = verbinde()
                try:
                    with db: db.execute('BEGIN IMMEDIATE'); r = AKTIONEN[a](db, b, wer)
                finally: db.close()
            geaendert.set(); self.sende(200, r)
        except Fehler as e: self.sende(e.code, {'fehler': str(e)})
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception as e:
            print(f'Fehler bei {a}: {e!r}', flush=True); self.sende(500, {'fehler': 'Interner Fehler, siehe Protokoll der App'})


def main():
    einrichten()
    db = verbinde(); voll = db.execute('SELECT 1 FROM orte').fetchone(); db.close()
    if voll: geaendert.set()
    threading.Thread(target=exportlauf, daemon=True).start()
    print(f'Leitungsplan läuft auf Port {PORT}', flush=True)
    Dienst(('', PORT), Seite).serve_forever()


if __name__ == '__main__': main()
