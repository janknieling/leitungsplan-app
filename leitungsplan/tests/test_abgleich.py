import copy, pathlib, sys, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from abgleich import TABELLEN, csv_lesen, ZEICHEN, csv_text, haupt, kuerzel_von, neue_nummer, zusammen
import json

leer = lambda t, i, **k: {**{s: None if s in ('x', 'y', 'x_schema', 'y_schema') else '' for s in TABELLEN[t][1]}, TABELLEN[t][1][0]: i, **k}


def stand():
    d = {t: {} for t in TABELLEN}
    d['orte']['HV'] = leer('orte', 'HV', name='Verteiler')
    d['lage']['HV'] = leer('lage', 'HV', geschoss='KG', x=1.0, y=2.0)
    d['geraete']['HV-F1'] = leer('geraete', 'HV-F1', daten='B16')
    d['kreise']['HV-01'] = leer('kreise', 'HV-01', bezeichnung='Licht', kabel='W001')
    d['kreise']['HV-02'] = leer('kreise', 'HV-02', bezeichnung='frei', status='frei')
    d['kreise']['HV-03'] = leer('kreise', 'HV-03', bezeichnung='frei', status='frei')
    d['kabel']['W001'] = leer('kabel', 'W001', bezeichnung='Licht', stromkreis='HV-01')
    d['kabel']['W002'] = leer('kabel', 'W002', bezeichnung='lose')
    return d


class Test(unittest.TestCase):
    def setUp(self): self.B, self.A, self.D = stand(), stand(), stand()
    def z(self, l=None, n=()): return zusammen(self.B, self.A, self.D, l, n)

    def test_duplex_nummern(self):
        """Beide Hälften doppelt vergeben: Die neue Nummer der ersten steht auch bei der zweiten"""
        for S, name in ((self.A, 'App'), (self.D, 'Datei')):
            S['kabel']['W003'] = leer('kabel', 'W003', bezeichnung=name + ' 1'); S['kabel']['W004'] = leer('kabel', 'W004', bezeichnung=name + ' 2', duplex='W003')
        E, r = self.z({'kabel:W003': 'neu', 'kabel:W004': 'neu'})
        self.assertEqual((r['widersprueche'], r['umnummeriert']), ([], {'W003': 'W005', 'W004': 'W006'}))
        self.assertEqual([(E['kabel'][i]['bezeichnung'], E['kabel'][i]['duplex']) for i in ('W003', 'W004', 'W005', 'W006')], [('Datei 1', ''), ('Datei 2', 'W003'), ('App 1', ''), ('App 2', 'W005')])

    def test_ziehen(self):
        """Zufällig, erste Stelle 1 bis 9, mindestens ein Buchstabe, kein I und O, möglichst zwei Stellen Abstand, nie doppelt"""
        v = {'NC3T4', 'ST1A1'}
        for _ in range(60):
            n = neue_nummer('NC', v); self.assertRegex(n, r'^NC[1-9](?=.*[A-Z])[0-9A-HJ-NP-Z]{2}$')
            self.assertTrue(all(sum(x != y for x, y in zip(n, i)) > 1 for i in v if i[:2] == 'NC')); v.add(n)
        alle = {f'NC{a}{b}{c}' for a in '123456789' for b in ZEICHEN for c in ZEICHEN if not (b + c).isdigit()}
        self.assertEqual((len(alle), neue_nummer('NC', alle - {'NC7QZ'})), (9504, 'NC7QZ'))
        with self.assertRaises(ValueError): neue_nummer('NC', alle)
        self.assertEqual((neue_nummer('W', {'W009', 'W130', 'WBW'}), [kuerzel_von(x) for x in ('W012', 'TW001', 'NC3T4', 'NC0I1', 'HV', 'NS-X01')]), ('W131', ['W', 'TW', 'NC', None, None, None]))

    def test_alte_basis(self):
        """Der gemeinsame Stand aus einer älteren Version kennt duplex noch nicht. Das ist keine Änderung."""
        for z in self.B['kabel'].values(): del z['duplex']
        del self.D['kabel']['W002']
        E, r = self.z(); self.assertEqual((r['widersprueche'], 'W002' in E['kabel']), ([], False))

    def pruefe(self, E):
        an = {z['kabel']: i for i, z in E['kreise'].items() if z['kabel']}
        self.assertEqual(len(an), sum(bool(z['kabel']) for z in E['kreise'].values()))
        for i, w in E['kabel'].items(): self.assertEqual(w['stromkreis'], an.get(i, ''), i)

    def test_beide_seiten(self):
        self.A['geraete']['HV-F1']['daten'] = 'B10'; self.D['geraete']['HV-F1']['typ'] = 'ABB'
        self.D['orte']['WP'] = leer('orte', 'WP'); self.A['lage']['HV'].update(x=5.0)
        E, r = self.z()
        self.assertEqual((E['geraete']['HV-F1']['daten'], E['geraete']['HV-F1']['typ'], E['lage']['HV']['x']), ('B10', 'ABB', 5.0))
        self.assertEqual((r['aus_datei'], r['aus_app'], r['widersprueche']), (['HV-F1', 'WP'], ['HV', 'HV-F1'], []))
        self.assertEqual(self.z()[0], zusammen(self.D, E, E)[0])

    def test_neue_tabellen(self):
        for t in ('racks', 'netzgeraete', 'ports'): del self.B[t]  # gemeinsamer Stand von vor 0.11.0
        self.A['ports']['NS-X01:1'] = leer('ports', 'NS-X01:1', ziel='Büro'); self.D['ports']['NS-X01:1'] = leer('ports', 'NS-X01:1', status='belegt')
        self.D['racks']['NS'] = leer('racks', 'NS', he='10')
        E, r = self.z()
        self.assertEqual((E['ports']['NS-X01:1']['ziel'], E['ports']['NS-X01:1']['status'], E['racks']['NS']['he'], r['widersprueche']), ('Büro', 'belegt', '10', []))

    def test_widerspruch(self):
        self.A['geraete']['HV-F1']['daten'] = 'B10'; self.D['geraete']['HV-F1']['daten'] = 'C16'
        E, r = self.z(); w = r['widersprueche'][0]
        self.assertEqual((w['schluessel'], w['app'], w['datei'], w['basis']), ('geraete:HV-F1:daten', 'B10', 'C16', 'B16'))
        self.assertEqual(self.z({w['schluessel']: 'app'})[0]['geraete']['HV-F1']['daten'], 'B10')
        self.assertEqual(self.z({w['schluessel']: 'datei'})[0]['geraete']['HV-F1']['daten'], 'C16')

    def test_lage_als_ganzes(self):
        self.A['lage']['HV'].update(x=5.0); self.D['lage']['HV'].update(y=9.0)
        self.assertEqual([w['schluessel'] for w in self.z()[1]['widersprueche']], ['lage:HV'])
        self.assertEqual(self.z({'lage:HV': 'app'})[0]['lage']['HV'], self.A['lage']['HV'])

    def doppelt(self):
        for s, k, n in ((self.A, 'HV-02', 'Garage'), (self.D, 'HV-03', 'Pumpe')):
            s['kabel']['W003'] = leer('kabel', 'W003', bezeichnung=n, von=k, stromkreis=k); s['kreise'][k].update(bezeichnung=n, kabel='W003', status='geplant')

    def test_nummer_doppelt(self):
        self.doppelt(); self.D['kabel']['W004'] = leer('kabel', 'W004')
        E, r = self.z(); self.assertEqual([w['art'] for w in r['widersprueche']], ['nummer']); self.pruefe(E)
        self.assertEqual((E['kreise']['HV-02']['kabel'], E['kreise']['HV-03']['kabel'], E['kabel']['W003']['bezeichnung']), ('', 'W003', 'Pumpe'))
        E, r = self.z({'kabel:W003': 'neu'}, {'W007'}); self.pruefe(E)
        self.assertEqual((r['umnummeriert'], r['widersprueche']), ({'W003': 'W008'}, []))
        self.assertEqual((E['kreise']['HV-02']['kabel'], E['kabel']['W008']['bezeichnung'], E['kabel']['W003']['bezeichnung']), ('W008', 'Garage', 'Pumpe'))

    def test_nummer_gleiche_leitung(self):
        self.doppelt()
        E, r = self.z({'kabel:W003': 'app'})
        self.assertEqual([w['schluessel'] for w in r['widersprueche']], ['kabel:W003:stromkreis'])
        E, r = self.z({'kabel:W003': 'app', 'kabel:W003:stromkreis': 'app'}); self.pruefe(E)
        self.assertEqual((E['kreise']['HV-02']['kabel'], E['kreise']['HV-03']['kabel'], r['widersprueche']), ('W003', '', []))

    def test_kabel_an_zwei_kreisen(self):
        self.A['kreise']['HV-02']['kabel'] = 'W002'; self.A['kabel']['W002']['stromkreis'] = 'HV-02'
        self.D['kreise']['HV-03']['kabel'] = 'W002'; self.D['kabel']['W002']['stromkreis'] = 'HV-03'
        for w, k in (('app', 'HV-02'), ('datei', 'HV-03')):
            E, r = self.z({'kabel:W002:stromkreis': w}); self.pruefe(E); self.assertEqual((E['kabel']['W002']['stromkreis'], r['widersprueche']), (k, []))

    def test_geloescht(self):
        del self.D['kabel']['W002']; self.assertNotIn('W002', self.z()[0]['kabel'])
        self.A['kabel']['W002']['typ'] = 'NYM'; self.assertEqual(self.z()[1]['widersprueche'][0]['art'], 'geloescht')
        self.assertIn('W002', self.z({'kabel:W002': 'app'})[0]['kabel']); self.assertNotIn('W002', self.z({'kabel:W002': 'datei'})[0]['kabel'])

    def test_csv_und_befehl(self):
        self.A['geraete']['HV-F1'].update(daten='B10', offen='a; "b"'); self.D['orte']['HV']['name'] = 'Keller'
        for t in TABELLEN: self.assertEqual(csv_lesen(t, csv_text(t, self.A[t].values())), self.A[t])
        with tempfile.TemporaryDirectory() as t:
            t = pathlib.Path(t)
            for o, s in ((t / 'export/daten', self.A), (t / 'repo', self.D)):
                o.mkdir(parents=True)
                for n, (d, _) in TABELLEN.items(): (o / f'{d}.csv').write_text(csv_text(n, s[n].values()), encoding='utf-8')
            (t / 'export/abgleich').mkdir(); (t / 'export/abgleich/basis.json').write_text(json.dumps(self.B))
            self.assertEqual(haupt(t / 'export', t / 'repo', True), 0)
            self.assertEqual(csv_lesen('geraete', (t / 'repo/betriebsmittel.csv').read_text(encoding='utf-8')), self.A['geraete'])
            self.assertEqual(csv_lesen('orte', (t / 'repo/orte.csv').read_text(encoding='utf-8')), self.D['orte'])


if __name__ == '__main__': unittest.main()
