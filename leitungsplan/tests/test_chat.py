"""Haus-Chat mit erfundenen Daten und nachgestellter API. Aufruf: python3 -m unittest discover leitungsplan/tests"""
import http.server, json, pathlib, sqlite3, sys, tempfile, threading, time, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import chat

WISSEN = {
    'art': 'haus-chat', 'version': 1,
    'haus': {'anweisung': 'Beispielhaus mit KG und EG.', 'geschosse': {'KG': {'namen': ['Keller'], 'hoehe': [-3, 0], 'leitung': -.5}, 'EG': {'hoehe': [-.5, 2.6], 'leitung': 0}, 'GS': {'hoehe': [-99, 99], 'leitung': -1}},
             'aussen': ['GS'], 'hoehe_bezug': 'über Fußboden EG', 'ueberholte_ebenen': ['alt'], 'schwaerzen': [[r'\bMustermann\b', '[Name]']],
             'orte': [{'kuerzel': 'TOR', 'name': 'Gartentor', 'geschoss': 'GS', 'x': 4, 'd': -3, 'hinweis': ''}]},
    'dokumente': [{'id': 'XY-001', 'datum': '1970', 'art': 'Statik', 'gebaeude': 'Wohnhaus', 'inhalt': 'Decke über dem Keller', 'hinweise': 'Stand der Unterlage: gilt'}],
    'abschnitte': [{'dok': 'XY-001', 'titel': 'Pos. 1', 'textart': 'Abschrift', 'text': 'Stahlbetondecke d = 14 cm, Verkehrslast 150 kp/m², aufgestellt von Mustermann'}, {'dok': 'XY-001', 'titel': 'Anhang', 'textart': 'Abschrift', 'text': 'Lageplan'}],
    'bauteile': [{'dokument': 'XY-001', 'position': '1', 'bauteil': 'Decke', 'geschoss_haus': 'KG', 'last': '150 kp/m²'}],
    'waende': [{'id': 'EG-M01', 'geschoss': 'EG', 'name': 'Küche – Stube', 'raum_a': 'Küche', 'raum_b': 'Stube', 'x0': 4, 'x1': 4.3, 'd0': 0, 'd1': 5, 'h0': 0, 'h1': 2.5, 'dicke': '0,30', 'tragend': 'unbekannt'}]}


def datenbank():
    p = pathlib.Path(tempfile.mkdtemp()) / 'a b.sqlite'; db = sqlite3.connect(p); db.row_factory = sqlite3.Row
    db.executescript('''
    CREATE TABLE ablage (name TEXT PRIMARY KEY, daten TEXT NOT NULL);
    CREATE TABLE orte (kuerzel, name); CREATE TABLE lage (objekt, geschoss, x, y, hinweis);
    CREATE TABLE kabel (id, gewerk, bezeichnung, von, nach, typ, adern, querschnitt_mm2, stromkreis, status, offen);
    CREATE TABLE rohre (id, gewerk, bezeichnung, von, nach, material, dn, status, offen);
    CREATE TABLE kreise (id, verteiler, bezeichnung, ziel, ziel_sicher, geraete, kabel, aussenleiter, status, offen); CREATE TABLE geraete (id, art, bezeichnung, typ, daten, speisung, speisung_sicher, stellung, offen);
    CREATE TABLE wege (nr INTEGER PRIMARY KEY, kabel, daten);
    CREATE TABLE objekte (id, ebene, leitung, name, text, offen, quelle, stand, kasten);
    CREATE TABLE wegstuecke (nr INTEGER PRIMARY KEY, objekt, stand, breite); CREATE TABLE wegpunkte (stueck, folge, x, d, h);
    INSERT INTO orte VALUES ('HV', 'Hauptverteiler'), ('SV', 'Verteiler Schuppen'), ('NN', 'Pumpe');
    INSERT INTO lage VALUES ('HV', 'KG', 1, 9, ''), ('SV', 'SCH', 1, 2, '');
    INSERT INTO kabel VALUES ('W001', 'strom', 'Herd', 'HV', 'Küche', 'NYM-J', '5', '2,5', 'HV-01', 'Bestand', ''),
      ('W002', 'strom', 'Licht Stube', 'HV', 'Stube', '?', '', '', '', 'Bestand', 'Weg'), ('W003', 'strom', 'Alt', '', '', '', '', '', '', 'entfernt', ''),
      ('W004', 'strom', 'Schuppen', 'HV', 'SV', '', '', '', '', 'Bestand', ''), ('W005', 'netzwerk', 'Funk', 'HV', 'Dach', '', '', '', '', 'geplant', '');
    INSERT INTO rohre VALUES ('TW001', 'wasser', 'Zulauf', 'Straße', 'Uhr', 'PE', '32', 'Bestand', '');
    INSERT INTO kreise VALUES ('HV-01', 'HV', 'Herd', 'Küche', 'ja', 'HV-F2 > HV-Q1', 'W001', 'L1', 'Bestand', '');
    INSERT INTO geraete VALUES ('HV-F1', 'FI', 'FI Haus', '', '40 A, 30 mA', 'Netz', 'ja', '', ''), ('HV-F2', 'LS', 'Herd', '', 'B16', 'HV-F1', 'nein', 'ein', ''), ('HV-Q1', 'Schütz', 'Herd', '', '', '', '', '', ''), ('HV-F3', 'LS', 'Reserve', '', 'B10', 'HV-F3', 'ja', '', '');
    INSERT INTO wege (kabel, daten) VALUES ('W004', '{"kabel":"W004","sicher":"ja","hinweis":"im Rohr","punkte":[["SCH",1,2],["SCH",2,2]]}'), ('W002', '{"kabel":"W002","hinweis":"wohl Decke","punkte":[["EG",4,5],["EG",5,5]]}');
    INSERT INTO objekte VALUES ('herd', 'strom', 'W001', 'x', 'In der Wand', NULL, 'Foto', NULL, NULL), ('weg3', 'strom', 'W003', 'x', '', NULL, '', NULL, NULL),
      ('kanal', 'alt', NULL, 'Alter Kanal', '', NULL, 'Plan', NULL, NULL), ('schacht', 'strom', NULL, 'Schacht', '', NULL, '', 'plan', '[3.5, 4.5, -4, -2, -1, 0]');
    INSERT INTO wegstuecke VALUES (1, 'herd', 'geplant', NULL), (2, 'weg3', 'belegt', NULL), (3, 'kanal', NULL, 2);
    INSERT INTO wegpunkte VALUES (1, 0, 5, 1, 1), (1, 1, 5, 1, 9), (2, 0, 4, 1, 1), (2, 1, 4, 2, 1), (3, 0, 0, -6, -2), (3, 1, 9, -6, -2);''')
    db.execute('INSERT INTO ablage VALUES (?,?)', ('grundriss', json.dumps({'geschosse': [{'kuerzel': 'KG', 'umriss': [[0, 0], [8, 10]]}, {'kuerzel': 'SCH', 'auf': [20, 0], 'umriss': [[0, 0], [3, 30]]}]})))
    db.execute('INSERT INTO ablage VALUES (?,?)', ('raum', json.dumps({'ebenen': [{'id': 'alt', 'name': 'Plan alt'}, {'id': 'strom', 'name': 'Strom'}], 'ohneweg': ['Leitung im Hof', 'W002 im Putz']})))
    db.commit()
    return p, db


text = lambda t, **k: (200, {'content': [{'type': 'text', 'text': t}], 'stop_reason': 'end_turn', 'usage': {'input_tokens': 1000, 'output_tokens': 100}, **k})
ruf = lambda name, **e: (200, {'content': [{'type': 'thinking', 'thinking': '', 'signature': 'abc'}, {'type': 'tool_use', 'id': 'tu_' + name, 'name': name, 'input': e}], 'stop_reason': 'tool_use', 'usage': {'input_tokens': 1000, 'output_tokens': 100}})


class Api(http.server.BaseHTTPRequestHandler):
    antworten, anfragen = [], []
    def log_message(self, *a): pass
    def do_POST(self):
        self.anfragen.append((dict(self.headers), json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
        code, d = self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]
        b = json.dumps(d).encode(); self.send_response(code); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)


class Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pfad, cls.db = datenbank()
        cls.leer = chat.bereit(cls.pfad, 'k')
        with cls.db: cls.zahlen = chat.einspielen(cls.db, WISSEN)
        cls.api = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Api); threading.Thread(target=cls.api.serve_forever, daemon=True).start()
        chat.API = f'http://127.0.0.1:{cls.api.server_port}/v1/messages'; chat.WARTEN = (0, 0)

    @classmethod
    def tearDownClass(cls): cls.api.shutdown(); cls.api.server_close(); cls.db.close()

    def frage(self, *antworten, frage='Was liegt in der Wand?', verlauf=None, **k):
        Api.antworten, Api.anfragen = list(antworten), []
        return chat.antworten(frage, verlauf, self.pfad, 'geheim', **k)

    def w(self, name, **e):
        with chat.Haus(self.pfad) as h: return h.ausfuehren(name, e)

    def test_einspielen(self):
        self.assertIn('wissen.json', self.leer); self.assertEqual(chat.bereit(self.pfad, 'k'), ''); self.assertIn('Schlüssel', chat.bereit(self.pfad, ''))
        self.assertEqual(self.zahlen, {'dokumente': 1, 'abschnitte': 2, 'bauteile': 1, 'waende': 1})
        for falsch in ([], {'art': 'x'}, {**WISSEN, 'haus': {}}, {**WISSEN, 'waende': [{'id': 'A'}]}, {**WISSEN, 'dokumente': WISSEN['dokumente'] * 2}):
            with self.assertRaises(chat.ChatFehler), self.db: self.db.execute('BEGIN IMMEDIATE'); chat.einspielen(self.db, falsch)  # wie in server.py
        self.assertIn('EG-M01', self.w('wand_info', raum_oder_nummer='Küche')); self.assertIn('Lageplan', self.w('dokument_lesen', nummer='XY-001'))  # alter Stand ist nach dem Fehler noch da
        with self.db: self.assertEqual(chat.einspielen(self.db, WISSEN), self.zahlen)

    def test_unterlagen(self):
        t = self.w('archiv_suchen', suchbegriffe='Verkehrslasten der Decke'); self.assertIn('150 kp/m²', t); self.assertIn('[Name]', t); self.assertNotIn('Mustermann', t)
        self.assertIn('Nichts gefunden', self.w('archiv_suchen', suchbegriffe='"Dach* OR'))
        t = self.w('dokument_lesen', nummer='xy-001', abschnitt='anhang'); self.assertIn('Lageplan', t); self.assertNotIn('14 cm', t)
        self.assertIn('150 kp/m²', self.w('bauteile_suchen', suchbegriffe='Decke'))
        self.assertIn('nicht bekannt', self.w('wand_info', raum_oder_nummer='Stube', geschoss='EG')); self.assertIn('Keine Wand', self.w('wand_info', raum_oder_nummer='Stube', geschoss='keller'))
        self.assertTrue(self.w('gibt_es_nicht').startswith('Fehler'))

    def test_leitungen(self):
        t = self.w('leitungen_in_der_naehe', ort='EG-M01'); nah, ohne = t.split('LEITUNGEN OHNE')
        self.assertRegex(nah, r'W001 Herd \(strom, Bestand\): Abstand etwa 0\.7 m, .*Lage angenommen'); self.assertNotIn('W003', t)
        self.assertIn('W002', ohne.split('Außerdem')[0]); self.assertIn('W005', ohne.split('Außerdem')[1]); self.assertNotIn('W002', nah)
        # draußen: Kasten und Band mit Breite, dazu der überholte Plan
        t = self.w('leitungen_in_der_naehe', ort='Gartentor'); self.assertRegex(t, r'Karte schacht .*Abstand etwa 0\.0 m'); self.assertRegex(t, r'Karte kanal .*gilt nicht mehr\): Abstand etwa 2\.0 m')
        # Nebengebäude mit eigenem Ursprung, Ort ohne Lage, unbekannter Ort
        self.assertRegex(self.w('leitungen_in_der_naehe', ort='SV'), r'W004 .*Abstand etwa 0\.0 m')
        self.assertIn('nicht eingetragen', self.w('leitungen_in_der_naehe', ort='NN')); self.assertIn('Ort nicht gefunden', self.w('leitungen_in_der_naehe', ort='Mond'))
        t = self.w('leitung_suchen', suchbegriffe='w001'); self.assertIn('5 Adern 2,5 mm²', t); self.assertIn('HV-01', t); self.assertEqual(len(t.split('\n')), 1)
        self.assertIn('Leitung im Hof', self.w('leitung_suchen', suchbegriffe='Hof')); self.assertNotIn('im Putz', self.w('leitung_suchen', suchbegriffe='Putz'))

    def test_stromkreise(self):
        for s in ('Küche', 'W001', 'hv-f2', 'Hauptverteiler Herd'):
            t = self.w('stromkreis_suchen', suchbegriffe=s); self.assertRegex(t, r'HV-01 Herd .*HV-F2 LS Herd, B16, Stellung ein; HV-Q1 .*FI: HV-F1 FI FI Haus, 40 A, 30 mA\. Speisung: HV-F2 < HV-F1 < Netz \(nicht gesichert\)')
        self.assertRegex(self.w('stromkreis_suchen', suchbegriffe='Was hängt am HV-F1?'), r'^HV-F1 FI .*Dahinter: HV-01 Herd$')
        self.assertIn('keiner erfasst', self.w('stromkreis_suchen', suchbegriffe='Reserve')); self.assertIn('Kein Stromkreis', self.w('stromkreis_suchen', suchbegriffe='Sauna'))

    def test_antwort(self):
        schritte = []
        r = self.frage(ruf('leitungen_in_der_naehe', ort='EG-M01'), text('Der Herd [W001], Wand [EG‑M01].'), verlauf=[{'frage': 'Hallo', 'antwort': 'Guten Tag'}], melden=schritte.append)
        self.assertEqual([q['id'] for q in r['quellen']], ['W001', 'EG-M01']); self.assertEqual(r['quellen'][0], {'id': 'W001', 'art': 'leitung', 'titel': 'Herd'})
        self.assertEqual((r['warnungen'], schritte, r['kosten']), ([], ['Prüft Leitungen in der Nähe'], round(2 * (1000 * 2 + 100 * 10) / 1e6, 4)))
        k, a = Api.anfragen[0]; k = {n.lower(): v for n, v in k.items()}; self.assertEqual((k['x-api-key'], k['anthropic-version'], a['model']), ('geheim', '2026-10-21', 'claude-sonnet-5-6'))
        self.assertIn('Beispielhaus', a['system']); self.assertEqual([m['role'] for m in a['messages']], ['user', 'assistant', 'user'])
        b = Api.anfragen[1][1]; self.assertEqual(b['messages'][:3], a['messages']); self.assertEqual(b['messages'][3]['content'][0]['signature'], 'abc')
        self.assertEqual(b['messages'][4]['content'][0]['tool_use_id'], 'tu_leitungen_in_der_naehe'); self.assertEqual({**b, 'messages': 0}, {**a, 'messages': 0})

    def test_warnungen(self):
        w = lambda *a: ' '.join(self.frage(*a)['warnungen'])
        self.assertIn('nicht: W999, EG-M07', w(ruf('leitung_suchen', suchbegriffe='W001'), text('W999, EG-M07, W001, B16, HEB 240')))
        self.assertEqual(self.frage(ruf('leitung_suchen', suchbegriffe='W999'), text('W999 ist nicht erfasst.'), frage='Wozu gehört w999?')['warnungen'], [])  # die Nummer kam aus der Frage
        self.assertIn('nicht nachgeschlagen: TW001', w(ruf('leitung_suchen', suchbegriffe='W001'), text('TW001')))
        self.assertIn('Freigabe', w(ruf('leitung_suchen', suchbegriffe='W001'), text('Dort liegen keine Leitungen.')))
        self.assertIn('nichts in den Daten', w(text('Ja.'))); self.assertIn('abgeschnitten', w(text('Ja', stop_reason='max_tokens')))

    def test_runden(self):
        Api.antworten = []
        with self.assertRaisesRegex(chat.ChatFehler, 'keine Antwort'): self.frage(ruf('leitung_suchen', suchbegriffe='W001'))
        self.assertEqual(len(Api.anfragen), chat.RUNDEN + 1); self.assertIn('Keine weiteren', Api.anfragen[-1][1]['messages'][-1]['content'][-1]['text'])

    def test_fehler(self):
        f = lambda code, t='x': (code, {'error': {'message': t}})
        for a, erwartet in ((f(401), 'Schlüssel'), (f(400, 'Your credit balance is too low'), 'Guthaben'), (f(400, 'kaputt'), 'Fehler 400: kaputt'), (f(529), 'überlastet'), (text('', stop_reason='refusal'), 'abgelehnt')):
            with self.assertRaisesRegex(chat.ChatFehler, erwartet) as e: self.frage(a)
            self.assertNotIn('geheim', str(e.exception))
        self.assertEqual(self.frage(f(529), f(500), text('Gut'))['antwort'], 'Gut'); self.assertEqual(len(Api.anfragen), 3)
        for k in ({'frage': ' '}, {'frage': 'x' * 2001}, {'verlauf': [{'frage': 'a'}]}, {'verlauf': 'x'}):
            with self.assertRaises(chat.ChatFehler): self.frage(text('Gut'), **k)
        with self.assertRaises(chat.ChatFehler): chat.antworten('a', [], self.pfad, '')

    def test_auftraege(self):
        Api.antworten = [ruf('leitung_suchen', suchbegriffe='W001'), text('Fertig [W001]')]; a = chat.Auftraege(self.pfad, 1); i = a.starten('Frage', [], 'geheim')['id']
        def warte(i):
            for _ in range(200):
                if a.stand(i)['fertig']: return a.stand(i)
                time.sleep(.02)
        z = warte(i); self.assertEqual((z['antwort'], z['schritte']), ('Fertig [W001]', ['Sucht Leitungen'])); self.assertIsNone(a.stand('x')); json.dumps(z)
        self.assertIn('Schlüssel', warte(a.starten('Frage', [], '')['id'])['fehler'])
        a.da['lang'] = {'fertig': False, 'schritte': [], 'zeit': 0}
        with self.assertRaisesRegex(chat.ChatFehler, 'läuft schon'): a.starten('Frage', [], 'geheim')


if __name__ == '__main__': unittest.main()
