"""Aufruf: python3 -m unittest discover leitungsplan/tests"""
import csv, http.client, io, json, os, pathlib, re, sqlite3, subprocess, sys, tempfile, threading, time, unittest, zipfile

T = tempfile.mkdtemp()
os.environ.update(DATEN=T + '/data', EXPORT=T + '/share', NUR_INGRESS='0')
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import abgleich, chat, server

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
        self.assertRegex(l(gewerk='wasser')[1]['id'], r'^TW[1-9]')
        self.assertRegex(l(gewerk='abwasser')[1]['id'], r'^AW[1-9]')
        self.assertRegex(l(gewerk='heizung')[1]['id'], r'^HZ[1-9]')
        self.assertRegex(l(gewerk='lueftung', dn='200 × 50')[1]['id'], r'^LU[1-9]')
        self.assertEqual(l(gewerk='gas')[0], 400)
        self.assertEqual(l(bezeichnung=' ')[0], 400)
        self.assertEqual(l(id='W999')[0], 404)

    def test_netz(self):
        n = lambda t, **k: self.ruf('POST', 'netz', {'tabelle': t, **k})
        d = lambda t: {z[server.TABELLEN[t][1][0]]: z for z in self.ruf('GET', 'daten')[1][t]}
        # Racks sind Orte
        self.assertEqual(n('racks', id='NA', neu=1, he='10')[0], 400)
        self.assertEqual(n('racks', id='NA', neu=1, he='10', name='Rack A', geschoss='KG')[1]['id'], 'NA')
        self.assertEqual((d('orte')['NA']['name'], d('lage')['NA']['x']), ('Rack A', None))
        self.assertEqual((n('racks', id='NA', neu=1)[0], n('racks', id='NB', he='5')[0], n('racks', id='NB', neu=1, name='B', he='x')[0]), (409, 404, 400))
        n('racks', id='NB', neu=1, he='6', name='Rack B', geschoss='SCH')
        g = lambda **k: n('netzgeraete', **k)
        # Zubehör ohne ID, kleine Geräte teilen sich eine Höheneinheit
        self.assertEqual([n('racks', id='NB', einbau=x)[0] for x in ('Fachboden', '7 Fachboden', '3-2 Blende', '2 Fachboden, 5-6 Blende')], [400, 400, 400, 200])
        self.assertEqual((n('racks', id='NB', zaehlung='von unten')[0], d('racks')['NB']['zaehlung'], d('racks')['NB']['einbau']), (200, 'unten', '2 Fachboden, 5-6 Blende'))
        nas = g(ort='NB', art='NAS', he='2', he_hoehe='2')[1]['id']
        self.assertEqual([g(ort='NB', art=a, he='2')[0] for a in ('Einplatinenrechner', 'Switch')], [200, 409])
        self.assertEqual([self.ruf('POST', 'entfernen', {'id': x})[0] for x in (nas, 'NB-K02')], [200, 200])
        pa, pb = g(ort='NA', art='Patchfeld', ports='24', he='3', bauart='Keystone')[1]['id'], g(ort='NB', art='Patchfeld', ports='1-12', he='1')[1]['id']
        sw, do, ap = g(ort='NA', art='Switch', ports='8, sfp1', he='4', he_hoehe='2')[1]['id'], g(art='Dose', raum='Büro', ports='2')[1]['id'], g(art='Access Point', raum='Flur')[1]['id']
        self.assertEqual((pa, pb, sw, ap), ('NA-X01', 'NB-X01', 'NA-K01', 'NK001')); self.assertRegex(do, r'^ND[1-9]\w\w$')
        for k in (dict(he='5'), dict(he='11'), dict(he='10', he_hoehe='2'), dict(ports='24, 3'), dict(ports='a b'), dict(ort='HV', he='1'), dict(ort='Büro'), dict(art='Toaster')):
            self.assertIn(g(**{'ort': 'NA', 'art': 'Switch', **k})[0], (400, 409), k)
        self.assertEqual(n('racks', id='NA', he='4')[0], 400)
        # Festes Kabel steht in kabel.von und kabel.nach
        p = lambda i, **k: n('ports', id=i, **k)
        w = p('NA-X01:1', kabel='neu', gegen='nb-x01:1', bezeichnung='Verbindung B', typ='CAT7')[1]['kabel']
        self.assertEqual([d('kabel')[w][s] for s in ('von', 'nach', 'typ', 'gewerk', 'etikett')], ['NA-X01:1', 'NB-X01:1', 'CAT7', 'netzwerk', 'bereit'])
        self.assertEqual((d('ports')['NB-X01:1']['status'], p('NA-X01:2', kabel='neu', gegen='NB-X01:1')[0]), ('belegt', 409))
        self.assertEqual((p('NA-X01:25')[0], p('NA-X01:3', kabel='neu', gegen='NB-X01:13')[0], p('NA-X01:3', kabel='W999')[0]), (404, 404, 400))
        self.assertEqual(self.ruf('POST', 'leitung', {'gewerk': 'netzwerk', 'bezeichnung': 'x', 'von': 'NB-X01:1', 'nach': '?'})[0], 409)
        p('NB-X01:1', kabel=w, gegen='NA-X01:2')  # umgesteckt, die Richtung bleibt
        self.assertEqual((d('kabel')[w]['von'], d('kabel')[w]['nach']), ('NA-X01:2', 'NB-X01:1'))
        self.assertEqual(p('HV-F1:1', kabel='neu', gegen='NA-X01:5')[0], 200)  # Port eines vorhandenen Geräts
        # Patchkabel gilt an beiden Enden
        self.assertEqual(p('NA-X01:2', patch='NA-K01:SFP1')[0], 200)
        self.assertEqual((d('ports')['NA-K01:SFP1']['patch'], p('NA-X01:4', patch='NA-K01:SFP1')[0], p('NA-X01:4', patch='NA-X01:4')[0], p('NA-X01:4', patch='NIX')[0]), ('NA-X01:2', 409, 400, 400))
        p('NA-X01:2', patch='NA-K01:3'); self.assertEqual((d('ports')['NA-K01:SFP1']['patch'], d('ports')['NA-K01:3']['patch']), ('', 'NA-X01:2'))
        self.assertEqual((p('NB-X01:1', patch=ap)[0], g(id=ap, bezeichnung='AP Flur', art='Access Point')[0]), (200, 200))
        # Verkleinern und Entfernen nur ohne feste Kabel
        self.assertEqual((g(id='NB-X01', ports='2-12')[0], self.ruf('POST', 'entfernen', {'id': 'NB-X01'})[0], self.ruf('POST', 'entfernen', {'id': sw})[0]), (400, 400, 200))
        self.assertEqual((d('ports')['NA-X01:2']['patch'], d('netzgeraete')[sw]['status'], p(sw + ':1')[0], g(ort='NA', art='Switch', he='4')[1]['id']), ('', 'entfernt', 404, 'NA-K02'))
        self.assertEqual(p('NB-X01:1', kabel='')[1]['kabel'], ''); self.assertEqual(d('kabel')[w]['nach'], 'NB-X01')
        # Dateien ohne die neuen Abschnitte lassen sie in Ruhe
        vor = d('ports'); r = self.ruf('POST', 'abgleich', {'daten': DATEN, 'grundriss': GRUND, 'fertig': 1, 'loesung': {}})[1]
        self.assertEqual(d('ports'), vor); self.assertNotIn('NA-X01:2', r['aus_datei'])

    def test_zwei_duplex(self):
        n = lambda t, **k: self.ruf('POST', 'netz', {'tabelle': t, **k}); r = lambda w, **k: self.ruf('POST', w, {'gewerk': 'netzwerk', 'bezeichnung': 'Büro', **k})
        d = lambda t: {z[server.TABELLEN[t][1][0]]: z for z in self.ruf('GET', 'daten')[1][t]}
        n('racks', id='NC', neu=1, he='9', name='Rack C', geschoss='KG'); x = n('netzgeraete', ort='NC', art='Patchfeld', ports='6, SFP1', he='1')[1]['id']
        a = r('duplex', von=x + ':1', typ='CAT7', laenge_m='12', status='Bestand', dose={'raum': 'Büro', 'geschoss': 'KG'})[1]; i, j, do = a['id'], a['duplex'], a['dose']
        K = d('kabel'); self.assertEqual([(K[y]['von'], K[y]['nach'], K[y]['duplex'], K[y]['etikett']) for y in (i, j)], [(x + ':1', do + ':1', '', 'bereit'), (x + ':2', do + ':2', i, 'bereit')])
        self.assertEqual((int(j[1:]) - int(i[1:]), d('netzgeraete')[do]['ports'], d('netzgeraete')[do]['raum']), (1, '2', 'Büro'))
        # Belegt, letzter Port, benannter Port, fehlender Raum: nichts bleibt halb angelegt
        vor = (len(d('kabel')), len(d('netzgeraete')))
        for k in (dict(von=x + ':2'), dict(von=x + ':6'), dict(von=x + ':SFP1'), dict(von=x + ':3', nach=do + ':2'), dict(von=x + ':3', dose={'raum': ' '}), dict(von=x + ':1', dose={'raum': 'Bad'}), dict(gewerk='strom'), dict(bezeichnung='')):
            self.assertIn(r('duplex', **k)[0], (400, 404, 409), k)
        self.assertEqual((len(d('kabel')), len(d('netzgeraete'))), vor)
        # Typ, Länge und Stand gelten für beide Hälften, Enden und Bezeichnung nicht
        self.assertEqual(r('leitung', id=j, bezeichnung='Rechts', typ='CAT7A', laenge_m='14', status='geplant')[0], 200)
        self.assertEqual([d('kabel')[i][s] for s in ('bezeichnung', 'typ', 'laenge_m', 'status', 'von')], ['Büro', 'CAT7A', '14', 'geplant', x + ':1'])
        # Vorhandene verbinden und trennen
        e, f = r('leitung', nach='?')[1]['id'], r('leitung', nach='?')[1]['id']
        self.assertEqual([r('leitung', id=e, duplex=y)[0] for y in (i, 'W001', e, 'W999')], [409, 400, 400, 400])
        self.assertEqual((r('leitung', id=e, duplex=f.lower())[0], d('kabel')[e]['duplex'], d('kabel')[f]['duplex']), (200, '', e))
        self.assertEqual((r('leitung', id=e, duplex='')[0], d('kabel')[f]['duplex']), (200, ''))
        self.assertIn(';duplex', server.exportdateien()['daten/kabel.csv'].split('\n')[0])
        # Dateien ohne die Spalte ändern nichts daran, entfernt wird das ganze Stück
        self.assertTrue(self.ruf('POST', 'abgleich', {'daten': DATEN, 'grundriss': GRUND, 'fertig': 1})[1]['fertig']); self.assertEqual(d('kabel')[j]['duplex'], i)
        self.assertEqual(self.ruf('POST', 'entfernen', {'id': j})[0], 200); self.assertEqual([d('kabel')[y]['status'] for y in (i, j)], ['entfernt'] * 2)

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

    def test_stand_kennung(self):
        stand = lambda: self.ruf('GET', 'daten')[1]['datenstand']
        html = '<!doctype html><p>ä</p>\r\n'
        alle = {'daten.json': DATEN, 'grundriss.json': GRUND, 'haus-im-zeitverlauf.html': html, 'leitungen.json': WEGE}
        db = server.verbinde(); self.addCleanup(db.close)
        with db: db.execute("UPDATE ablage SET name='chat_weg' WHERE name='chat'")  # ohne wissen.json aus test_chat
        self.assertEqual(self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND, 'ersetzen': True})[0], 200); vorher = stand()['kennung']
        self.assertEqual(self.ruf('POST', 'modell', {'html': html, 'leitungen': WEGE})[0], 200)
        nach = stand(); k = nach['kennung']
        self.assertRegex(k, '^[0-9A-F]{4}-[0-9A-F]{4}$'); self.assertNotEqual(k, vorher); self.assertEqual([z['name'] for z in nach['dateien']], list(alle))
        # Eigene Änderungen ändern die Kennung nicht
        self.ruf('POST', 'aendern', {'tabelle': 'kreise', 'id': 'HV-03', 'offen': 'Kennung'})
        self.assertEqual((stand()['kennung'], self.ruf('GET', 'daten')[1]['eigene']), (k, ['HV-03']))
        self.assertTrue(self.ruf('POST', 'abgleich', {'daten': DATEN, 'grundriss': GRUND, 'fertig': 1})[1]['fertig']); self.assertEqual(stand()['kennung'], k)
        # Andere Schreibweise, gleicher Inhalt. Der Befehl rechnet wie die App.
        with tempfile.TemporaryDirectory() as t:
            t = pathlib.Path(t)
            for n, i in alle.items(): (t / n).write_bytes((i if isinstance(i, str) else json.dumps(i, indent=3, sort_keys=True).replace(': 9\n', ': 9.0\n')).encode())
            self.assertIn('9.0', (t / 'daten.json').read_text())
            with zipfile.ZipFile(t / 'x.zip', 'w') as z: [z.write(t / n, 'ordner/' + n) for n in alle]
            self.assertEqual((abgleich.kennung_von(t), abgleich.kennung_von(t / 'x.zip')), (k, k))
        p = lambda **d: self.ruf('POST', 'kennung', {'dateien': d})
        self.assertEqual(p(**alle)[1], {'kennung': k, 'jetzt': k})
        self.assertNotEqual(p(**{'leitungen.json': {**WEGE, 'hinweis': 'neu'}})[1]['kennung'], k)
        self.assertEqual((p()[0], p(**{'x.json': 1})[0], stand()['kennung']), (400, 400, k))
        # Vor 0.14.0 eingespielt: noch keine Kennung, erst wenn alle Dateien einmal neu da sind
        with db: db.execute("DELETE FROM ablage WHERE name='kennungen'")
        self.assertEqual((stand()['kennung'], p(**{'leitungen.json': WEGE})[1]['kennung'], p(**alle)[1]), ('', '', {'kennung': k, 'jetzt': ''}))
        with db: db.execute("UPDATE ablage SET name='chat' WHERE name='chat_weg'")
        self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND, 'ersetzen': True})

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
        with db: b = server.basis(db); db.execute("DELETE FROM ablage WHERE name='basis'"); o = lambda S: {t: {i: server.ohne_schluessel(z) for i, z in x.items()} for t, x in S.items()}; self.assertEqual(o(server.basis(db)), o(b))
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

    def test_umstellung(self):
        """Dateien mit neuen Nummern: Alles zieht um, nichts steht doppelt da"""
        e = {'daten': DATEN, 'grundriss': GRUND}; self.ruf('POST', 'import', {**e, 'ersetzen': True}); self.ruf('POST', 'modell', {'leitungen': WEGE | {'objekte': [o('leitung', kabel='W005')]}})
        w = self.ruf('POST', 'leitung', {'gewerk': 'netzwerk', 'bezeichnung': 'aus der App', 'typ': 'CAT7'})[1]['id']; self.assertEqual(w[0], 'W')
        self.ruf('POST', 'notiz', {'id': 'W005', 'text': 'meine'}); self.ruf('POST', 'leitung', {'id': 'W005', 'gewerk': 'strom', 'bezeichnung': 'Licht Flur'})
        neu = json.loads(json.dumps(DATEN).replace('TW001', 'TW2B7').replace('W005', 'ST5AK').replace('W001', 'ST3T4', 1))
        neu['kabel'] = [z | {'id': i, 'alt': a} for z, i, a in zip(DATEN['kabel'], ('ST3T4', 'ST5AK'), ('W001', 'W005'))]; neu['rohre'] = [DATEN['rohre'][0] | {'id': 'TW2B7', 'alt': 'TW001'}]
        r = self.ruf('POST', 'abgleich', {**e, 'daten': neu, 'fertig': 1})[1]
        self.assertEqual((r['fertig'], r['umbenannt'], r['aus_app']), (True, {'W001': 'ST3T4', 'W005': 'ST5AK', 'TW001': 'TW2B7'}, ['ST5AK', w])); self.assertEqual(r['aus_datei'], [])
        d = self.ruf('GET', 'daten')[1]; K = {z['id']: z for z in d['kabel']}
        self.assertEqual((sorted(K), K['ST5AK']['bezeichnung'], K['ST5AK']['stromkreis'], K['ST5AK']['alt'], [z['id'] for z in d['rohre']]), (sorted(['ST3T4', 'ST5AK', w]), 'Licht Flur', 'HV-03', 'W005', ['TW2B7']))
        self.assertEqual((list(d['notizen']), d['im_modell'], d['eigene'], {z['id']: z['kabel'] for z in d['kreise']}['HV-03']), (['ST5AK'], ['ST5AK'], ['ST5AK', w], 'ST5AK'))
        self.assertEqual(self.ruf('POST', 'abgleich', {**e, 'daten': neu, 'fertig': 1})[1]['umbenannt'], {})  # zweites Mal: nichts mehr zu tun
        # Jetzt hat jede Art ihr Präfix, das Material bestimmt es
        l = lambda g, t='', **k: self.ruf('POST', 'leitung', {'gewerk': g, 'bezeichnung': 'x', 'typ': t, **k})
        ids = [l(*x)[1]['id'] for x in (('strom',), ('netzwerk', 'CAT7'), ('netzwerk', 'OS2'), ('netzwerk', 'Glasfaser'), ('erdung',), ('wasser',))]
        self.assertEqual([abgleich.kuerzel_von(i) for i in ids], ['ST', 'NC', 'NF', 'NF', 'EL', 'TW'])
        self.assertEqual((l('netzwerk', 'CAT6A', id=ids[1])[0], l('netzwerk', 'OM4', id=ids[1])[0], l('netzwerk', 'OM4', id=w)[0]), (200, 400, 200))
        self.assertEqual(self.ruf('POST', 'netz', {'tabelle': 'racks', 'id': 'NC5A1', 'neu': 1, 'name': 'x', 'geschoss': 'KG'})[0], 400)
        db = server.verbinde(); self.assertTrue({'W001', w, *ids} <= server.vergeben(db)); db.close()
        x = self.ruf('POST', 'duplex', {'gewerk': 'netzwerk', 'bezeichnung': 'Paar', 'typ': 'CAT7'})[1]
        self.assertEqual({z['id']: z['duplex'] for z in self.ruf('GET', 'daten')[1]['kabel'] if z['id'] in x.values()}, {x['id']: '', x['duplex']: x['id']})
        # Export mit neuen Nummern in Dateien, die noch die alten haben, und umgekehrt
        self.assertIn(';W005;', server.exportdateien()['daten/kabel.csv'])
        self.ruf('POST', 'notiz', {'id': 'ST5AK', 'text': ''}); self.ruf('POST', 'modell', {'leitungen': WEGE}); self.ruf('POST', 'import', {**e, 'ersetzen': True})

    def test_dosen_umstellen(self):
        """Alte Dosennummern: Ports, Kabel, Patchkabel und Notizen ziehen mit"""
        dose, port = (lambda i, **k: {'id': i, 'art': 'Dose', 'ports': '2', 'raum': 'Bad', **k}), lambda i, **k: {'id': i, 'geraet': i[:-2], 'port': i[-1], **k}
        N = lambda i, **k: {'racks': [], 'netzgeraete': [dose(i, **k), dose('ND002')], 'ports': [port(i + ':1', bezeichnung='links'), port('ND002:1', patch=i + ':1')], 'kabel': [*DATEN['kabel'], kabel('ST3T4', gewerk='netzwerk', von='HV', nach=i + ':1')]}
        e = {'grundriss': GRUND, 'fertig': 1}; self.ruf('POST', 'import', {'daten': {**DATEN, **N('ND001')}, 'grundriss': GRUND, 'ersetzen': True})
        for i in ('ND001', 'ND001:1'): self.ruf('POST', 'notiz', {'id': i, 'text': i})
        self.assertEqual(self.ruf('POST', 'netz', {'tabelle': 'ports', 'id': 'ND001:2', 'bezeichnung': 'aus der App'})[0], 200)
        r = self.ruf('POST', 'abgleich', {**e, 'daten': {**DATEN, **N('ND7K3', alt='ND001')}})[1]; d = self.ruf('GET', 'daten')[1]
        self.assertEqual((r['fertig'], r['umbenannt'], r['aus_datei'], r['aus_app']), (True, {'ND001': 'ND7K3'}, [], ['ND7K3:2']))
        self.assertEqual(({z['id']: z['alt'] for z in d['netzgeraete']}, {z['id']: (z['geraet'], z['patch']) for z in d['ports']}), ({'ND7K3': 'ND001', 'ND002': ''}, {'ND7K3:1': ('ND7K3', ''), 'ND002:1': ('ND002', 'ND7K3:1'), 'ND7K3:2': ('ND7K3', '')}))
        self.assertEqual((sorted(d['notizen']), {z['id']: z['nach'] for z in d['kabel']}['ST3T4'], 'ND001' in json.dumps(d['ports'])), (['ND7K3', 'ND7K3:1'], 'ND7K3:1', False))
        for i in d['notizen']: self.ruf('POST', 'notiz', {'id': i, 'text': ''})
        self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND, 'ersetzen': True})

    def test_feste_id(self):
        """Umziehen und Tauschen von Stromkreisen: Die feste ID hält Kabel und Notizen zusammen. Nichts davon gilt als Änderung in der App."""
        self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND, 'ersetzen': True}); d = self.ruf('GET', 'daten')[1]
        S = [z['schluessel'] for t in server.MIT_SCHLUESSEL for z in d[t]]
        self.assertTrue(all(re.fullmatch('[a-hj-np-z][0-9a-hj-np-z]{7}', s) for s in S)); self.assertEqual((len(set(S)), d['eigene']), (len(S), []))
        neu = json.loads(json.dumps(DATEN))
        for t in server.MIT_SCHLUESSEL:
            for n, z in enumerate(neu.get(t, [])): z['schluessel'] = f'{t}{n}'
        r = self.ruf('POST', 'abgleich', {'daten': neu, 'grundriss': GRUND, 'fertig': 1})[1]
        self.assertEqual((r['fertig'], r['aus_datei'], r['aus_app'], r['umbenannt']), (True, [], [], {}))
        db = server.verbinde(); k = server.hole(db, 'kreise', 'HV-02'); self.assertEqual(k['schluessel'], neu['kreise'][[z['id'] for z in neu['kreise']].index('HV-02')]['schluessel'])
        with db: server.lege(db, 'kreise', {'id': 'HV-02', 'offen': 'x', 'schluessel': 'anders'}, 't'); server.lege(db, 'kreise', {'id': 'HV-02', 'offen': k['offen']}, 't')
        self.assertEqual(server.hole(db, 'kreise', 'HV-02'), k); db.close()
        for i in ('HV-02', 'HV-03'): self.ruf('POST', 'notiz', {'id': i, 'text': i})
        um = {'HV-02': 'HV-03', 'HV-03': 'HV-02'}; self.assertTrue({*um} <= {z['id'] for z in neu['kreise']})
        for z in neu['kreise']: z['id'] = um.get(z['id'], z['id'])
        for z in neu['kabel']:
            for f in ('von', 'nach', 'stromkreis'): z[f] = um.get(z.get(f, ''), z.get(f, ''))
        r = self.ruf('POST', 'abgleich', {'daten': neu, 'grundriss': GRUND, 'fertig': 1})[1]; d = self.ruf('GET', 'daten')[1]
        self.assertEqual((r['fertig'], r['widersprueche'], r['umbenannt'], r['aus_datei'], r['aus_app'], d['eigene']), (True, [], um, [], [], []))
        self.assertEqual({i: n['text'] for i, n in d['notizen'].items() if i in um}, {'HV-02': 'HV-03', 'HV-03': 'HV-02'})
        neu['kreise'][1]['schluessel'] = neu['kreise'][0]['schluessel']
        s, r = self.ruf('POST', 'abgleich', {'daten': neu, 'grundriss': GRUND}); self.assertEqual(s, 400); self.assertIn('denselben Schlüssel', r['fehler'])
        for i in um: self.ruf('POST', 'notiz', {'id': i, 'text': ''})
        self.ruf('POST', 'import', {'daten': DATEN, 'grundriss': GRUND, 'ersetzen': True})

    def test_seiten(self):
        """Eigene Seiten: anlegen, Dateien, Reihenfolge, Schutz des fremden HTML, löschen"""
        s = lambda tu, **k: self.ruf('POST', 'seite', {'tu': tu, **k}); da = lambda: [(z['id'], z['name'], [d['name'] for d in z['dateien']]) for z in self.ruf('GET', 'daten')[1]['seiten']]
        H = '<!doctype html><p>ü</p>'
        self.assertEqual((s('neu', name='Größe & Maß'), s('neu', name='größe maß')[0], s('neu', name=' ')[0], s('neu', name='✓')[0]), ((200, {'id': 'groesse-mass'}), 409, 400, 400))
        for n in (10, 9, 1): self.assertEqual(s('datei', ordner='Garage', datei=f'stand-{n}.html', html=H), (200, {'id': 'garage'}))
        self.assertEqual(da(), [('groesse-mass', 'Größe & Maß', []), ('garage', 'Garage', ['stand-1.html', 'stand-9.html', 'stand-10.html'])])
        s('umbenennen', id='garage', name='Umbau'); s('datei', ordner='Garage', datei='stand-11 ü.html', html='<!-- x --><HTML>'); self.assertEqual((s('ordnen', ids=['garage', 'groesse-mass'])[0], s('ordnen', ids=['garage'])[0]), (200, 409))
        self.assertEqual((da()[0][:2], da()[0][2][-1]), (('garage', 'Umbau'), 'stand-11 ü.html'))
        for d in ('../x.html', '.neu', '.x.html', 'a/b.html', 'a\\b.html', 'x.js', '', None): self.assertEqual(s('datei', id='garage', datei=d, html=H)[0], 400, d)
        self.assertEqual((s('datei', id='garage', datei='x.html', html='alert(1)')[0], s('datei', id='fehlt', datei='x.html', html=H)[0], s('umbenennen', id='garage', name='')[0], s('quatsch', id='garage')[0]), (400, 404, 400, 400))
        self.assertEqual(s('datei', id='garage', datei='gross.html', html=H + 'x' * (server.MAX_BYTES + 1))[0], 200); s('datei_loeschen', id='garage', datei='gross.html'); self.assertEqual(len(da()[0][2]), 4)
        def hol(p):
            c = http.client.HTTPConnection(*self.s.server_address); c.request('GET', p); r = c.getresponse(); b = r.read(); c.close(); return r.status, r.headers.get('Content-Security-Policy') or '', b
        r = hol('/seiten/garage/stand-11%20%C3%BC.html?5'); self.assertEqual(r[0], 200); self.assertTrue(r[2].startswith(b'<!-- x --><HTML>'))
        self.assertIn('sandbox allow-scripts', r[1]); self.assertNotIn('allow-same-origin', r[1])
        for p in ('/seiten/garage/fehlt.html', '/seiten/garage/..%2F..%2Fleitungsplan.sqlite', '/seiten/..%2Fverlauf/haus-im-zeitverlauf.html', '/seiten/garage/'): self.assertEqual(hol(p)[0], 404, p)
        s('loeschen', id='garage'); s('loeschen', id='groesse-mass'); self.assertEqual((da(), (server.SEITEN / 'garage').exists()), ([], False))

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
