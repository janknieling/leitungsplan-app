#!/usr/bin/env python3
"""Leitungsplan: kleiner Webserver mit SQLite für Kabel, Rohre, Stromkreise und Orte.

Läuft als Home-Assistant-App hinter Ingress. Nur Python-Standardbibliothek.
Umgebungsvariablen (für Tests): DATEN, EXPORT, PORT, NUR_INGRESS=0
"""
import csv, io, json, os, pathlib, re, shutil, sqlite3, subprocess, sys, tempfile, threading, time, zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import chat
from abgleich import TABELLEN, ZAHLEN, csv_text, zusammen

HIER = pathlib.Path(__file__).resolve().parent
WWW = HIER / 'www'
DATEN = pathlib.Path(os.environ.get('DATEN', '/data'))
EXPORT = pathlib.Path(os.environ.get('EXPORT', '/share/leitungsplan'))
PORT = int(os.environ.get('PORT', 8099))
INGRESS = {'172.30.32.2'} if os.environ.get('NUR_INGRESS', '1') != '0' else None
MAX_BYTES = 8 * 1024 * 1024

# Leitungsarten, Kürzel und Filter: eine Datei für Seite und Server
ARTEN = json.loads((WWW / 'arten.json').read_text(encoding='utf-8'))['arten']
KABEL = {a['id'] for a in ARTEN if a['tabelle'] == 'kabel'}
ROHR = {a['id']: a['kuerzel'] for a in ARTEN if a['tabelle'] == 'rohre'}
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
        db.execute('CREATE TABLE IF NOT EXISTS wege (nr INTEGER PRIMARY KEY, kabel TEXT NOT NULL, daten TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS notizen (id TEXT PRIMARY KEY, text TEXT NOT NULL, zeit TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS nummern (kuerzel TEXT PRIMARY KEY, letzte INTEGER NOT NULL)')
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
    if z == alt: return z
    # Kein REPLACE: So bleibt die Reihenfolge der Zeilen im Export gleich
    db.execute(f'INSERT INTO {t} ({",".join(sp)}) VALUES ({",".join("?" * len(sp))}) ON CONFLICT({sp[0]}) DO UPDATE SET {",".join(f"{s}=excluded.{s}" for s in sp[1:])}', [z[s] for s in sp])
    protokoll(db, wer, t, i, alt, z)
    return z


def protokoll(db, wer, t, i, alt, neu):
    j = lambda x: json.dumps(x, ensure_ascii=False) if x else None
    db.execute('INSERT INTO aenderungen (zeit, wer, tabelle, id, vorher, nachher) VALUES (?,?,?,?,?,?)', (jetzt(), wer, t, i, j(alt), j(neu)))


def naechste(db, kuerzel):
    """Nächste freie Nummer. Einmal vergebene Nummern kommen nie wieder."""
    r = db.execute('SELECT letzte FROM nummern WHERE kuerzel=?', (kuerzel,)).fetchone()
    t = 'kabel' if kuerzel == 'W' else 'rohre'
    da = [int(x[0][len(kuerzel):]) for x in db.execute(f'SELECT id FROM {t}') if re.fullmatch(kuerzel + r'\d+', x[0])]
    n = max([r[0] if r else 0, *da]) + 1
    db.execute('INSERT OR REPLACE INTO nummern VALUES (?,?)', (kuerzel, n))
    return f'{kuerzel}{n:03d}'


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
    eigene = sorted({i for t in TABELLEN for i in {*A[t], *B[t]} if A[t].get(i) != B[t].get(i)})
    im_modell = [r[0] for r in db.execute('SELECT DISTINCT leitung FROM objekte WHERE leitung IS NOT NULL')]
    return {'server': 1, 'im_modell': im_modell, 'eigene': eigene, 'stand': datetime.now().strftime('%d.%m.%Y'), 'leer': not d['orte'], **d}


# ---------------------------------------------------------------- Ändern
def lies_dateien(b):
    """daten.json und grundriss.json prüfen. Gibt {tabelle: {id: zeile}} und die Wege zurück."""
    d, g = b.get('daten'), b.get('grundriss')
    if not isinstance(d, dict) or not isinstance(g, dict) or not isinstance(g.get('geschosse'), list): raise Fehler('Es fehlen daten.json oder grundriss.json')
    aus = {}
    for t, (_, sp) in TABELLEN.items():
        z = d.get(t)
        if not isinstance(z, list) or not all(isinstance(x, dict) and x.get(sp[0]) for x in z): raise Fehler(f'daten.json: Abschnitt {t} fehlt oder ist fehlerhaft')
        try: aus[t] = {text(x[sp[0]]): {s: (float(x[s]) if x.get(s) not in (None, '') else None) if s in ZAHLEN else text(x.get(s), 2000) for s in sp} for x in z}
        except (TypeError, ValueError): raise Fehler(f'daten.json: Abschnitt {t} enthält eine ungültige Zahl')
        if len(aus[t]) != len(z): raise Fehler(f'daten.json: doppelte ID in {t}')
    if not isinstance(d.get('wege'), list): raise Fehler('daten.json: Abschnitt wege fehlt')
    return aus, [{k: v for k, v in w.items() if k != 'teile'} for w in d['wege']]


def bestand(db): return {t: {z[sp[0]]: z for z in liste(db, t)} for t, (_, sp) in TABELLEN.items()}


def basis(db):
    """Stand, den App und Dateien zuletzt gemeinsam hatten"""
    r = db.execute("SELECT daten FROM ablage WHERE name='basis'").fetchone()
    if r: return json.loads(r[0])
    # Vor 0.7.0 eingespielt: aus dem Bestand und dem Änderungsprotokoll zurückrechnen
    B = bestand(db)
    for r in db.execute("SELECT tabelle, id, vorher FROM aenderungen WHERE nr > (SELECT COALESCE(MAX(nr), 0) FROM aenderungen WHERE tabelle='import') ORDER BY nr DESC").fetchall():
        if r['tabelle'] not in B: continue
        if r['vorher']: B[r['tabelle']][r['id']] = json.loads(r['vorher'])
        else: B[r['tabelle']].pop(r['id'], None)
    return B


def ersetzen(db, E, B, wege, grundriss):
    """Ganzen Bestand schreiben. B ist der neue gemeinsame Stand."""
    for t, (_, sp) in TABELLEN.items():
        db.execute(f'DELETE FROM {t}')
        db.executemany(f'INSERT INTO {t} VALUES ({",".join("?" * len(sp))})', [[z[s] for s in sp] for z in E[t].values()])
    db.execute('DELETE FROM wege')
    db.executemany('INSERT INTO wege (kabel, daten) VALUES (?,?)', [(text(w.get('kabel')), json.dumps(w, ensure_ascii=False)) for w in wege])
    for n, d in (('grundriss', grundriss), ('basis', B)): db.execute('INSERT OR REPLACE INTO ablage VALUES (?,?)', (n, json.dumps(d, ensure_ascii=False)))


def einspielen(db, b, wer):
    """Erster Import aus daten.json und grundriss.json. Vorhandenes nur mit ersetzen, vorher Kopie."""
    D, wege = lies_dateien(b)
    if db.execute('SELECT 1 FROM orte').fetchone():
        if not b.get('ersetzen'): raise Fehler('Es sind schon Daten vorhanden', 409)
        kopie(DATEN / f'vor-import-{datetime.now():%Y%m%d-%H%M%S}.sqlite')
    ersetzen(db, D, D, wege, b['grundriss'])
    protokoll(db, wer, 'import', '', None, {t: len(D[t]) for t in TABELLEN})
    return {'ok': 1}


def abgleichen(db, b, wer):
    """Neue Dateien mit dem Bestand zusammenführen. Geschrieben wird nur mit fertig und ohne offene Widersprüche."""
    D, wege = lies_dateien(b)
    loesung = b.get('loesung') or {}
    if not isinstance(loesung, dict): raise Fehler('Ungültiger Wert')
    letzte = {r['kuerzel']: r['letzte'] for r in db.execute('SELECT * FROM nummern')}
    A = bestand(db)
    E, r = zusammen(basis(db), A, D, loesung, letzte)
    if not b.get('fertig') or r['widersprueche']: return {**r, 'fertig': False}
    kopie(DATEN / f'vor-import-{datetime.now():%Y%m%d-%H%M%S}.sqlite')
    ersetzen(db, E, D, wege, b['grundriss'])
    db.executemany('INSERT OR REPLACE INTO nummern VALUES (?,?)', letzte.items())
    for alt, neu in r['umnummeriert'].items(): db.execute('UPDATE notizen SET id=? WHERE id=?', (neu, alt))
    protokoll(db, wer, 'import', '', None, {'abgleich': {**r, 'loesung': loesung}})
    return {**r, 'fertig': True}


FELDER_KABEL = 'bezeichnung kurz von nach typ adern querschnitt_mm2 laenge_m aussen_mm status etikett etikett_am offen gewerk'.split()
FELDER_ROHR = 'bezeichnung kurz von nach material dn gefaelle_prozent laenge_m status etikett etikett_am offen'.split()


def leitung(db, b, wer):
    i, g = text(b.get('id'), 12), b.get('gewerk')
    if g not in KABEL and g not in ROHR: raise Fehler('Unbekannte Leitungsart')
    t = 'rohre' if g in ROHR else 'kabel'
    if not text(b.get('bezeichnung')): raise Fehler('Die Bezeichnung fehlt')
    alt = hole(db, t, i) if i else None
    if i and not alt: raise Fehler(f'{i} gibt es nicht', 404)
    if alt and t == 'rohre' and alt['gewerk'] != g: raise Fehler('Die Art eines Rohrs lässt sich nicht ändern, die Nummer hängt daran')
    neu = {s: text(b[s]) for s in (FELDER_ROHR if t == 'rohre' else FELDER_KABEL) if s in b}
    neu['id'] = i or naechste(db, ROHR.get(g, 'W'))
    if not alt: neu.update(beleg='J', gewerk=g)
    lege(db, t, neu, wer)
    return {'id': neu['id']}


def stromkreis(db, b, wer):
    k, w = b.get('kreis') or {}, b.get('kabel') or {}
    i, v = text(k.get('id'), 20), text(k.get('verteiler'), 10)
    if not hole(db, 'orte', v) or not re.fullmatch(re.escape(v) + r'-\d{2,3}', i): raise Fehler('Verteiler oder Platz fehlt')
    if not text(k.get('bezeichnung')): raise Fehler('Die Bezeichnung fehlt')
    alt = hole(db, 'kreise', i)
    if alt and alt['status'] != 'frei': raise Fehler(f'{i} ist schon belegt', 409)
    wid = naechste(db, 'W')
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
    i = text(b.get('id'), 12); t = 'kabel' if hole(db, 'kabel', i) else 'rohre'; alt = hole(db, t, i)
    if not alt: raise Fehler(f'{i} gibt es nicht', 404)
    if t == 'kabel' and alt['stromkreis'] and (hole(db, 'kreise', alt['stromkreis']) or {}).get('kabel') == i: raise Fehler(f"{i} hängt am Stromkreis {alt['stromkreis']}")
    lege(db, t, {'id': i, 'status': 'entfernt'}, wer)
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
    protokoll(db, wer, 'modell', '', None, {'html': html is not None, 'leitungen': len(L['objekte']) if L is not None else None})
    return {'ok': 1}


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
AKTIONEN = {'import': einspielen, 'abgleich': abgleichen, 'modell': modell, 'wissen': wissen, 'aendern': aendern, 'leitung': leitung, 'stromkreis': stromkreis, 'lage': position, 'notiz': notiz, 'entfernen': entfernen}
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
                    try: d = {**wege_im_plan(db, alles(db)), 'chat': chat_stand(db)}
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
            if a not in AKTIONEN and a != 'chat' or n > MAX_BYTES or n <= 0:
                self.close_connection = True; raise Fehler('Unbekannte oder zu große Anfrage')
            roh = self.rfile.read(n)
            # Formulare fremder Seiten können kein JSON schicken
            if self.headers.get_content_type() != 'application/json': raise Fehler('JSON erwartet', 415)
            try: b = json.loads(roh)
            except ValueError: raise Fehler('Kein gültiges JSON')
            if not isinstance(b, dict): raise Fehler('Kein gültiges JSON')
            if a == 'chat': return self.sende(200, fragen(b))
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
