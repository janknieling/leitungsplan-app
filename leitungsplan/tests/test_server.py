"""Aufruf: python3 -m unittest discover leitungsplan/tests"""
import csv, http.client, io, json, os, pathlib, sqlite3, subprocess, sys, tempfile, threading, time, unittest, zipfile

T = tempfile.mkdtemp()
os.environ.update(DATEN=T + '/data', EXPORT=T + '/share', NUR_INGRESS='0')
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import chat, server

kabel = lambda i, **k: {'id': i, 'bezeichnung': 'Test', 'status': 'Bestand', 'gewerk': 'strom', **k}
DATEN = {
    'orte': [{'kuerzel': 'HV', 'name': 'Verteiler', 'art': 'Verteiler'}, {'kuerzel': 'ER1', 'name': 'Staberder', 'art': 'Erdung'}],
    'geraete': [{'id': 'HV-F1', 'ort': 'HV', 'art': 'FI', 'bezeichnung': 'FI'}, {'id': 'HV-F2', 'ort': 'HV', 'art': 'LS', 'speisung': 'HV-F1'}],
    'kreise': [{'id': 'HV-02', 'verteiler': 'HV', 'geraete': 'HV-F2', 'status': 'frei'}, {'id': 'HV-03', 'verteiler': 'HV', 'bezeichnung': 'Licht', 'status': 'Bestand', 'kabel': 'W005'}],
    'kabel': [kabel('W001'), kabel('W005', stromkreis='HV-03', offen='mit; Semikolon')],
    'rohre': [{'id': 'TW001', 'gewerk': 'wasser', 'bezeichnung': 'Anschluss'}],
    'lage': [{'objekt': 'HV', 'geschoss': 'KG', 'x': 6.5, 'y': 9, 'sicher': 'ja'}, {'objekt': 'ER1', 'geschoss': 'GS', 'x': None, 'y': None}],
    'wege': [{'kabel': 'TW001', 'punkte': [['GS', 1, 2.5]], 'sicher': 'ja'}]}
o = lambda i, **k: {'id': i, 'ebene': 'strom', 'name': i, 'text': '', 'quelle': 'Beispiel', 'label': [1, 2, 3], **k}
WEGE = {'hinweis': 'Beispiel', 'ebenen': [{'id': 'strom', 'name': 'Strom'}], 'ohneweg': ['etwas'], 'objekte': [
    o('saeule', kabel='W008', r=0.02, teile=[{'stand': 'belegt', 'geschoss': 'GS', 'p': [[3, -1, -2], [4, 0, -2]]}, {'stand': 'angabe', 'geschoss': 'KG', 'p': [[4, 0, -2], [4, 1, -2]]}]),
    o('schacht', kasten={'x': 1, 'y': 2}, stand='plan', filter=['heizung', 'vers']), o('sonde', kurz='S', offen='Lage', band={'breite': 1.5, 'p': [[0, 0, -1], [5, 0, -1]]})]}
GRUND = {'geschosse': [{'kuerzel': 'KG', 'umriss': [[0, 0], [8, 0], [8, 10], [0, 10]]}, {'kuerzel': 'GS'}, {'kuerzel': 'SCH', 'auf': [20, 0], 'umriss': [[0, 0], [3, 30]]}]}


class Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.einrichten()
        cls.s = server.Dienst(('127.0.0.1', 0), server.Seite)
        threading.Thread(target=cls.s.serve_forever, daemon=True).start()
        assert cls.ruf('GET', 'daten')[1]['leer']
        assert cls.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND})[0] == 200

    @classmethod
    def tearDownClass(cls): cls.s.shutdown(); cls.s.server_close()

    @classmethod
    def ruf(cls, m, p, b=None, typ='application/json', roh=False):
        c = http.client.HTTPConnection(*cls.s.server_address); c.request(m, '/api/' + p, json.dumps(b) if b is not None else None, {'Content-Type': typ})
        r = c.getresponse(); d = r.read(); c.close()
        return r.status, d if roh else json.loads(d)

    def test_nummern(self):
        l = lambda **k: self.ruf('POST', 'leitung', {'gewerk': 'netzwerk', 'bezeichnung': 'Netz', **k})
        a, b = l()[1]['id'], l()[1]['id']
        self.assertEqual(int(b[1:]), int(a[1:]) + 1)
        self.assertGreater(int(a[1:]), 5)
        self.assertEqual(self.ruf('POST', 'entfernen', {'id': b})[0], 200)
        self.assertEqual(int(l()[1]['id'][1:]), int(b[1:]) + 1)
        self.assertEqual(l(gewerk='wasser')[1]['id'], 'TW002')
        self.assertEqual(l(gewerk='abwasser')[1]['id'], 'AW001')
        self.assertEqual(l(gewerk='heizung')[1]['id'], 'HZ001')
        self.assertEqual(l(gewerk='lueftung', dn='200 × 50')[1]['id'], 'LU001')
        self.assertEqual(l(gewerk='gas')[0], 400)
        self.assertEqual(l(bezeichnung=' ')[0], 400)
        self.assertEqual(l(id='W999')[0], 404)

    def test_raum(self):
        L = WEGE; m = lambda **k: self.ruf('POST', 'modell', k)[0]
        self.assertEqual(self.ruf('GET', 'leitungen.json')[0], 404); self.assertFalse(self.ruf('GET', 'daten')[1]['modell'])
        self.assertEqual((m(), m(html='kein html'), m(leitungen={'objekte': [{}]}), m(leitungen=[])), (400,) * 4)
        self.assertEqual(self.ruf('GET', 'leitungen.json')[0], 404)
        self.assertEqual((m(html='<!DOCTYPE html><title>Modell</title>'), m(leitungen=L)), (200, 200))
        d = self.ruf('GET', 'daten')[1]; self.assertEqual((d['modell'], d['im_modell']), (True, ['W008']))
        # Ohne passende Nummern im Verzeichnis kommt genau die Datei zurück
        db = server.verbinde(); db.execute("UPDATE objekte SET leitung='X' || leitung"); db.commit()
        soll = [{**o, **({'kabel': 'X' + o['kabel']} if 'kabel' in o else {})} for o in L['objekte']]
        self.assertEqual(self.ruf('GET', 'leitungen.json')[1], {**L, 'objekte': soll})
        # Name und Status aus dem Verzeichnis
        i = self.ruf('POST', 'leitung', {'gewerk': 'strom', 'bezeichnung': 'Säule', 'status': 'geplant'})[1]['id']
        db.execute("UPDATE objekte SET leitung=? WHERE id='saeule'", (i,)); db.commit(); db.close()
        o = next(o for o in self.ruf('GET', 'leitungen.json')[1]['objekte'] if o['id'] == 'saeule')
        self.assertEqual((o['name'], {t['stand'] for t in o['teile']}), ('Säule', {'geplant'}))
        self.ruf('POST', 'entfernen', {'id': i})
        self.assertNotIn('saeule', [o['id'] for o in self.ruf('GET', 'leitungen.json')[1]['objekte']])

    def test_wege_im_plan(self):
        self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND})
        L = {'ebenen': [], 'objekte': [{'id': 'a', 'ebene': 'strom', 'name': 'x', 'text': '', 'quelle': '', 'kabel': 'W001', 'label': [0, 0, 0], 'teile': [
            {'stand': 'belegt', 'geschoss': 'GS', 'p': [[3, -1, -2], [4, 0, -2]]}, {'stand': 'angabe', 'geschoss': 'KG', 'p': [[4, 0, -2], [4, 1, -2]]}]}]}
        def plan():
            w = [w for w in self.ruf('GET', 'daten')[1]['wege'] if w['kabel'] == 'W001']
            self.assertEqual(len(w), 1); return w[0].get('teile')
        db = server.verbinde()
        with db: server.raum_laden(db, L, 't')
        self.assertEqual(plan()[0]['p'], [[3, 11, -2], [4, 10, -2]])
        self.assertEqual([t['geschoss'] for t in plan()], ['GS', 'KG'])
        self.assertNotIn('teile', server.exportdateien()['daten/wege.yaml'])
        del L['objekte'][0]['teile'][1]['geschoss']
        with db: server.raum_laden(db, L, 't2')
        db.close()
        w = [w for w in self.ruf('GET', 'daten')[1]['wege'] if w['kabel'] == 'W001']
        self.assertFalse(w and w[0].get('teile'))

    def test_neu_einspielen(self):
        d = {**DATEN, 'wege': [*DATEN['wege'], {'kabel': 'W005', 'von': 'HV', 'nach': 'ER1', 'teile': [{'geschoss': 'KG', 'stand': 'angabe', 'p': [[1, 1, 1]]}]}]}
        self.ruf('POST', 'notiz', {'id': 'W005', 'text': 'bleibt'})
        self.ruf('POST', 'lage', {'objekt': 'ER1', 'geschoss': 'GS', 'x': 7, 'y': 14})
        self.assertIn('ER1', self.ruf('GET', 'daten')[1]['eigene'])
        self.assertEqual(self.ruf('POST', 'import', {'daten': d, 'grundriss': GRUND, 'ersetzen': True})[0], 200)
        n = self.ruf('GET', 'daten')[1]
        self.assertEqual((n['eigene'], n['notizen']['W005']['text']), ([], 'bleibt'))
        self.assertNotIn('teile', server.exportdateien()['daten/wege.yaml'])
        self.assertTrue(list(server.DATEN.glob('vor-import-*.sqlite')))
        self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND, 'ersetzen': True}); self.ruf('POST', 'notiz', {'id': 'W005', 'text': ''})

    def test_bearbeiten(self):
        a = lambda t, i, **k: self.ruf('POST', 'aendern', {'tabelle': t, 'id': i, **k})
        d = lambda t, i: next(x for x in self.ruf('GET', 'daten')[1][t] if x['id'] == i)
        k = d('kreise', 'HV-03'); g = self.ruf('GET', 'daten')[1]['geraete'][0]['id']
        self.assertEqual(a('kreise', 'HV-03', ziel='Neu')[0], 200)
        self.assertEqual({**d('kreise', 'HV-03'), 'ziel': k['ziel']}, k)
        for f in ({'bezeichnung': ''}, {'status': 'x'}, {'geraete': 'GIBTSNICHT'}, {'geraete': g + ' > '}, {'kabel': 'W999'}, {'ziel_sicher': 'x'}): self.assertEqual(a('kreise', 'HV-03', **f)[0], 400, f)
        self.assertEqual(a('kreise', 'XX-01', ziel='x')[0], 404)
        self.assertEqual(a('orte', 'HV', name='x')[0], 400)
        self.assertEqual(a('geraete', g, speisung=g)[0], 400); self.assertEqual(a('geraete', g, speisung='HV-F2')[0], 400)
        self.assertEqual(a('geraete', g, speisung='Netz', daten='B10')[0], 200); self.assertEqual(d('geraete', g)['daten'], 'B10')
        alt = d('kreise', 'HV-03')['kabel']
        w = self.ruf('POST', 'leitung', {'gewerk': 'strom', 'bezeichnung': 'Probe', 'status': 'geplant'})[1]['id']
        self.assertEqual(a('kreise', 'HV-03', kabel=w)[0], 200)
        self.assertEqual(d('kabel', w)['stromkreis'], 'HV-03')
        if alt: self.assertEqual(d('kabel', alt)['stromkreis'], '')
        self.assertEqual(a('kreise', 'HV-03', status='frei')[0], 400)
        self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND, 'ersetzen': True})

    def test_wege_export(self):
        db = server.verbinde(); L = WEGE
        with db: server.raum_laden(db, L, 't3')
        db.close()
        x = json.loads(server.exportdateien()['daten/leitungen.json'])
        self.assertEqual(x, self.ruf('GET', 'leitungen.json')[1]); self.assertEqual(len(x['objekte']), len(L['objekte']))

    def test_abgleich(self):
        e = {'daten': DATEN, 'grundriss': GRUND}
        self.ruf('POST', 'import', {**e, 'ersetzen': True})
        self.ruf('POST', 'aendern', {'tabelle': 'geraete', 'id': 'HV-F1', 'daten': 'B10'})
        w = self.ruf('POST', 'leitung', {'gewerk': 'strom', 'bezeichnung': 'aus der App', 'status': 'geplant'})[1]['id']
        self.ruf('POST', 'notiz', {'id': w, 'text': 'meine'})
        # Datenbank von vor 0.7.0: der gemeinsame Stand kommt aus dem Protokoll
        db = server.verbinde()
        with db: b = server.basis(db); db.execute("DELETE FROM ablage WHERE name='basis'"); self.assertEqual(server.basis(db), b)
        db.close()
        neu = {**DATEN, 'geraete': [{**DATEN['geraete'][0], 'daten': 'C16'}, DATEN['geraete'][1]], 'kabel': [*DATEN['kabel'], kabel(w)]}
        c, r = self.ruf('POST', 'abgleich', {**e, 'daten': neu, 'fertig': True})
        self.assertEqual((c, r['fertig'], [x['schluessel'] for x in r['widersprueche']]), (200, False, [f'kabel:{w}', 'geraete:HV-F1:daten']))
        self.assertEqual(self.ruf('GET', 'daten')[1]['eigene'], ['HV-F1', w])
        r = self.ruf('POST', 'abgleich', {**e, 'daten': neu, 'fertig': True, 'loesung': {f'kabel:{w}': 'neu', 'geraete:HV-F1:daten': 'app'}})[1]
        n, d = r['umnummeriert'][w], self.ruf('GET', 'daten')[1]
        self.assertTrue(r['fertig']); self.assertEqual((d['eigene'], d['notizen'][n]['text'], d['geraete'][0]['daten']), (['HV-F1', n], 'meine', 'B10'))
        self.assertNotEqual(self.ruf('POST', 'leitung', {'gewerk': 'strom', 'bezeichnung': 'x', 'status': 'geplant'})[1]['id'], n)
        self.ruf('POST', 'notiz', {'id': n, 'text': ''}); self.ruf('POST', 'import', {**e, 'ersetzen': True})

    def test_gleichzeitig(self):
        ids = []; f = lambda: ids.append(self.ruf('POST', 'leitung', {'gewerk': 'erdung', 'bezeichnung': 'x'})[1]['id'])
        t = [threading.Thread(target=f) for _ in range(20)]; [x.start() for x in t]; [x.join() for x in t]
        self.assertEqual(len(set(ids)), 20)

    def test_aendern_behaelt_rest(self):
        self.assertEqual(self.ruf('POST', 'leitung', {'id': 'W005', 'gewerk': 'strom', 'bezeichnung': 'Neu', 'stromkreis': 'weg'})[0], 200)
        w = {x['id']: x for x in self.ruf('GET', 'daten')[1]['kabel']}['W005']
        self.assertEqual((w['bezeichnung'], w['stromkreis'], w['offen']), ('Neu', 'HV-03', 'mit; Semikolon'))
        self.assertEqual(self.ruf('POST', 'entfernen', {'id': 'W005'})[0], 400)
        db = server.verbinde(); n = db.execute("SELECT count(*) FROM aenderungen WHERE id='W005' AND vorher LIKE '%Test%'").fetchone()[0]; db.close()
        self.assertEqual(n, 1)

    def test_stromkreis(self):
        b = {'kreis': {'id': 'HV-02', 'verteiler': 'HV', 'bezeichnung': 'Werkbank', 'status': 'geplant', 'schutz': 'B16'}, 'kabel': {'bezeichnung': 'Werkbank', 'typ': 'NYM-J'}}
        c, r = self.ruf('POST', 'stromkreis', b); self.assertEqual(c, 200)
        k = {x['id']: x for x in self.ruf('GET', 'daten')[1]['kreise']}['HV-02']
        self.assertEqual((k['kabel'], k['geraete'], k['fi'], k['stufen']), (r['kabel'], 'HV-F2', 'HV-F1', [['HV-F2']]))
        self.assertEqual(self.ruf('POST', 'stromkreis', b)[0], 409)

    def test_position_und_notiz(self):
        self.assertEqual(self.ruf('POST', 'lage', {'objekt': 'ER1', 'geschoss': 'GS', 'x': 7.123, 'y': 14})[0], 200)
        l = {x['objekt']: x for x in self.ruf('GET', 'daten')[1]['lage']}['ER1']; self.assertEqual((l['x'], l['sicher']), (7.12, 'ja'))
        for b in ({'objekt': 'XX', 'geschoss': 'GS', 'x': 1, 'y': 1}, {'objekt': 'ER1', 'geschoss': 'ZZ', 'x': 1, 'y': 1}, {'objekt': 'ER1', 'geschoss': 'GS', 'x': 'nan', 'y': 1}): self.assertIn(self.ruf('POST', 'lage', b)[0], (400, 404))
        self.ruf('POST', 'notiz', {'id': 'W001', 'text': 'Hallo'}); self.assertEqual(self.ruf('GET', 'daten')[1]['notizen']['W001']['text'], 'Hallo')
        self.ruf('POST', 'notiz', {'id': 'W001', 'text': ''}); self.assertNotIn('W001', self.ruf('GET', 'daten')[1]['notizen'])

    def test_schutz(self):
        self.assertEqual(self.ruf('POST', 'notiz', {'id': 'W001', 'text': 'x'}, typ='text/plain')[0], 415)
        self.assertEqual(self.ruf('POST', 'gibtsnicht', {})[0], 400)
        self.assertEqual(self.ruf('GET', '../../server.py')[0], 404)
        self.assertEqual(self.ruf('GET', '../../data/options.json')[0], 404)
        self.assertEqual(self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND})[0], 409)
        server.INGRESS = {'172.30.32.2'}
        try: self.assertEqual(self.ruf('GET', 'daten')[0], 403)
        finally: server.INGRESS = None

    def test_chat(self):
        o = server.DATEN / 'options.json'; stand = lambda: self.ruf('GET', 'daten')[1]['chat']
        W = {'art': 'haus-chat', 'version': 1, 'haus': {'anweisung': 'Beispiel'}, 'dokumente': [], 'abschnitte': [], 'bauteile': [], 'waende': []}
        self.assertIsNone(stand()); self.assertIn('Schlüssel', self.warte(self.ruf('POST', 'chat', {'frage': 'Hallo'})[1]['id'])['fehler'])
        echt = chat._rufe; chat._rufe = lambda k, b: (gerufen.append((k, b['model'])), {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'Kabel W001'}]})[1]; gerufen = []
        try:
            o.write_text(json.dumps({'chat_schluessel': ' geheim ', 'chat_modell': 'claude-opus-5-6'})); self.assertIn('wissen.json', stand()['fehlt'])
            self.assertEqual(self.ruf('POST', 'wissen', {'wissen': {**W, 'waende': [{}]}})[0], 400); self.assertIn('wissen.json', stand()['fehlt'])
            self.assertEqual(self.ruf('POST', 'wissen', {'wissen': W})[1]['ok'], 1); self.assertEqual(stand(), {'fehlt': ''}); self.assertNotIn('geheim', json.dumps(self.ruf('GET', 'daten')[1]))
            with server.schloss: z = self.warte(self.ruf('POST', 'chat', {'frage': 'Was ist W001?', 'verlauf': []})[1]['id'])  # wartet nicht auf andere Anfragen
            self.assertEqual((z['antwort'], z['quellen'][0]['id'], gerufen), ('Kabel W001', 'W001', [('geheim', 'claude-opus-5-6')]))
            o.write_text('{}'); self.assertIn('Schlüssel', stand()['fehlt'])
        finally:
            chat._rufe = echt; o.unlink(missing_ok=True)
        self.assertEqual(self.ruf('GET', 'chat/gibtsnicht')[0], 404)
        self.assertFalse(any('Beispiel' == z or 'anweisung' in z for z in server.exportdateien().values()))

    def warte(self, i):
        for _ in range(200):
            z = self.ruf('GET', 'chat/' + i)[1]
            if z['fertig']: return z
            time.sleep(.02)
        self.fail('keine Antwort')

    def test_export(self):
        z = zipfile.ZipFile(io.BytesIO(self.ruf('GET', 'export.zip', roh=True)[1]))
        k = list(csv.DictReader(io.StringIO(z.read('daten/kabel.csv').decode('utf-8-sig')), delimiter=';'))
        self.assertIn('mit; Semikolon', [x['offen'] for x in k])
        self.assertIn(';6,5;9;', z.read('daten/lage.csv').decode())
        p = pathlib.Path(T) / 'k.sqlite'; p.write_bytes(z.read('leitungsplan.sqlite'))
        self.assertEqual(sqlite3.connect(p).execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_git_export(self):
        r = T + '/repo.git'; w = T + '/w'
        g = lambda *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True, text=True).stdout
        g('init', '-q', '--bare', '-b', 'master', r); g('clone', '-q', r, w); (pathlib.Path(w) / 'x').write_text('x'); g('-C', w, 'add', '.'); g('-C', w, 'commit', '-qm', 'x'); g('-C', w, 'push', '-q', 'origin', 'HEAD:master')
        os.environ.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0=f'url.file://{r}.insteadOf', GIT_CONFIG_VALUE_0='https://test.invalid/repo')
        o = {'git_repo': 'https://test.invalid/repo', 'git_token': 'geheim'}
        try:
            self.assertEqual(server.git_export(o), 'übertragen'); self.assertEqual(server.git_export(o), 'unverändert')
            self.ruf('POST', 'leitung', {'gewerk': 'strom', 'bezeichnung': 'nach Export'}); self.assertEqual(server.git_export(o), 'übertragen')
        finally: [os.environ.pop(k) for k in ('GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_VALUE_0')]
        self.assertIn('nach Export', g('-C', r, 'show', 'leitungsplan-export:leitungsplan/daten/kabel.csv'))
        self.assertEqual(g('-C', r, 'rev-list', '--count', 'master').strip(), '1')
        self.assertNotIn('geheim', (pathlib.Path(T) / 'data/askpass.sh').read_text())
        for b in ('master', '--x', '../a'):
            with self.assertRaises(server.Fehler): server.git_export({**o, 'git_branch': b})
        with self.assertRaises(server.Fehler): server.git_export({**o, 'git_repo': 'https://a:b@c/d'})


if __name__ == '__main__': unittest.main()
