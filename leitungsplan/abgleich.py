#!/usr/bin/env python3
"""Abgleich zwischen App und den CSV-Dateien in einem Git-Repo.

Verglichen wird mit dem Stand, den beide zuletzt gemeinsam hatten (basis). Hat nur eine Seite ein Feld
geändert, gilt diese Änderung. Haben beide es verschieden geändert, ist es ein Widerspruch.

Die App ruft zusammen() auf. Für die Gegenrichtung, Export der App in die CSV-Dateien:
    python3 abgleich.py <export.zip oder Ordner des Exports> <Ordner der CSV-Dateien> [--schreiben]
Bei Widersprüchen bleibt dann der Stand im Repo, entschieden wird in der App.

Kennung eines Datenstands zum Vergleich mit der Anzeige in der App:
    python3 abgleich.py --kennung <ZIP oder Ordner mit den Dateien zum Einspielen>
"""
import csv, hashlib, io, json, pathlib, random, re, sys, zipfile

# Spalten in der Reihenfolge der CSV-Dateien. Erste Spalte ist der Schlüssel.
TABELLEN = {
    'orte': ('orte', 'kuerzel name art bemerkung'),
    'geraete': ('betriebsmittel', 'id ort feld reihe platz te art bezeichnung typ daten pole aussenleiter speisung speisung_sicher stellung beleg offen'),
    'kreise': ('stromkreise', 'id verteiler bezeichnung ziel geraete kabel aussenleiter ziel_sicher status beleg offen'),
    'kabel': ('kabel', 'id bezeichnung kurz von nach typ adern querschnitt_mm2 laenge_m aussen_mm stromkreis status etikett etikett_am beleg offen gewerk duplex alt'),
    'rohre': ('rohre', 'id gewerk bezeichnung kurz von nach material dn gefaelle_prozent laenge_m status etikett etikett_am beleg offen archiv alt'),
    'lage': ('lage', 'objekt geschoss x y x_schema y_schema sicher hinweis'),
    'racks': ('racks', 'ort he zaehlung einbau beleg offen'),
    'netzgeraete': ('netzgeraete', 'id ort geschoss raum art bezeichnung typ bauart ports he he_hoehe auflegung status beleg offen alt'),
    'ports': ('ports', 'id geraet port bezeichnung patch ziel status hinweis beleg offen'),
}
TABELLEN = {t: (datei, s.split()) for t, (datei, s) in TABELLEN.items()}
# Seit 0.11.0. Fehlt so ein Abschnitt in den Dateien, bleibt er in der App, wie er ist.
FREIWILLIG = {'racks', 'netzgeraete', 'ports'}
ZAHLEN = {'x', 'y', 'x_schema', 'y_schema'}


# Nummern: zwei Buchstaben für die Art, dann drei zufällige Stellen. Die erste ist 1 bis 9, danach 0 bis 9 und A bis Z ohne I und O,
# mindestens ein Buchstabe. So gleicht keine einer Nummer von früher. Bis 0.14 hießen Leitungen W001 oder TW001.
ZEICHEN = '0123456789ABCDEFGHJKLMNPQRSTUVWXYZ'


def kuerzel_von(i):
    """'NC3T4' wird zu 'NC', 'W012' zu 'W'. None, wenn es keine Leitungsnummer ist."""
    m = re.fullmatch(f'([A-Z]{{2}})[1-9][{ZEICHEN}]{{2}}|([A-Z]{{1,2}})\\d{{3,}}', i)
    return m and (m[1] or m[2])


def neue_nummer(k, vergeben):
    """Freie Nummer ziehen, möglichst eine, die sich von jeder vergebenen in zwei Stellen unterscheidet. Ein Tippfehler trifft dann kein anderes Kabel."""
    da = {i for i in vergeben if i.startswith(k)}
    if k == 'W': return f"W{1 + max((int(i[1:]) for i in da if i[1:].isdigit()), default=0):03d}"
    frei = [n for a in ZEICHEN[1:10] for b in ZEICHEN for c in ZEICHEN if not (b + c).isdigit() and (n := k + a + b + c) not in da]
    if not frei: raise ValueError(f'Für {k} ist keine Nummer mehr frei')
    nah = {i[:p] + '_' + i[p + 1:] for i in da if len(i) == 5 for p in (2, 3, 4)}
    return random.choice([n for n in frei if not any(n[:p] + '_' + n[p + 1:] in nah for p in (2, 3, 4))] or frei)


VERWEISE = {'kabel': ('id', 'von', 'nach', 'duplex'), 'rohre': ('id', 'von', 'nach'), 'kreise': ('kabel',), 'netzgeraete': ('id',), 'ports': ('id', 'geraet', 'patch')}
MIT_ALT = ('kabel', 'rohre', 'netzgeraete')


def umbenennen(S, um):
    """Leitungen und Dosen in einem Stand umbenennen, samt allen Verweisen und Ports wie ND3T4:1"""
    def n(i):
        g, p, port = i.rpartition(':')
        return um.get(g, g) + p + port if p else um.get(i, i)
    for t, felder in VERWEISE.items():
        S[t] = {z['id']: z for z in ({**z, **{f: n(z[f]) for f in felder}} for z in S[t].values())}


def auffuellen(S):
    """Zeilen aus älteren Versionen kennen neue Spalten noch nicht"""
    return {t: {i: {s: z.get(s, None if s in ZAHLEN else '') for s in sp} for i, z in S.get(t, {}).items()} for t, (_, sp) in TABELLEN.items()}


def zusammen(B, A, D, loesung=None, vergeben=()):
    """B gemeinsamer Stand, A App, D Dateien, je {tabelle: {id: zeile}}. loesung: {schluessel: 'app' | 'datei' | 'neu' | 'offen'}.
    vergeben: Nummern, die es früher schon gab. Gibt (Ergebnis, Bericht) zurück."""
    loesung, vergeben = loesung or {}, set(vergeben)
    B = auffuellen(B)
    A = {t: {i: dict(z) for i, z in A[t].items()} for t in TABELLEN}
    # Neue Nummern aus den Dateien zuerst übernehmen, sonst stünde alles doppelt da
    L = lambda S: {i: z for t in MIT_ALT for i, z in S[t].items()}
    um = {z['alt']: i for i, z in L(D).items() if z['alt'] and z['alt'] not in L(D) and z['alt'] in {**L(A), **L(B)} and i not in {**L(A), **L(B)}}
    if um: umbenennen(A, um); umbenennen(B, um)
    for i in um.values():  # die alte Nummer selbst ist keine Änderung, über die jemand entscheiden muss
        for S in (A, B):
            for t in MIT_ALT:
                if i in S[t]: S[t][i]['alt'] = L(D)[i]['alt']
    A0 = {t: dict(A[t]) for t in TABELLEN}
    for S in (A, B, D): vergeben |= {*L(S), *(z['alt'] for z in L(S).values())}
    offen, neu = [], {}

    def frage(art, t, i, feld, app, datei, basis=''):
        """Entscheidung zum Widerspruch oder None, dann steht er im Bericht"""
        k = ':'.join(x for x in (t, i, feld) if x)
        if loesung.get(k) in ('app', 'datei', 'offen') or loesung.get(k) == 'neu' and art == 'nummer': return loesung[k]
        z = A[t].get(i) or D[t].get(i) or {}
        offen.append({'schluessel': k, 'art': art, 'tabelle': t, 'id': i, 'feld': feld, 'name': z.get('bezeichnung') or z.get('name') or '', 'app': app, 'datei': datei, 'basis': basis})

    def ohne(z): return {k: v for k, v in z.items() if k != 'stromkreis'}  # ergibt sich aus kreise.kabel

    # 1. Dieselbe Nummer auf beiden Seiten neu vergeben
    fest = {}
    for t in ('kabel', 'rohre'):
        for i in [i for i in A[t] if i in D[t] and i not in B[t]]:
            if ohne(A[t][i]) == ohne(D[t][i]): continue
            w = frage('nummer', t, i, '', A[t][i], D[t][i])
            if w in ('app', 'datei'): fest[t, i] = w
            elif w == 'neu':
                j = neu[i] = neue_nummer(kuerzel_von(i) or i[:2], vergeben); vergeben.add(j)
                A[t] = {(j if x == i else x): ({**z, 'id': j} if x == i else z) for x, z in A[t].items()}
                for x in ('kabel', 'rohre'):
                    for z in A[x].values():
                        if z['id'] not in D[x] and z['id'] not in B[x]:
                            for s in ('von', 'nach'):
                                if z[s] == i: z[s] = j
                for z in A['kabel'].values():
                    if t == 'kabel' and z['duplex'] == i and z['id'] not in B['kabel']: z['duplex'] = j
                for z in A['kreise'].values():
                    if z['kabel'] == i: z['kabel'] = j
            else:  # noch nicht entschieden: Kabel der App weglassen, samt Verweis darauf
                del A[t][i]
                for z in A['kreise'].values():
                    if z['kabel'] == i: z['kabel'] = B['kreise'].get(z['id'], {}).get('kabel', '')

    # 2. Zeile für Zeile, Reihenfolge wie in den Dateien, Neues aus der App am Ende
    E = {}
    for t, (_, sp) in TABELLEN.items():
        E[t] = {}
        for i in [*D[t], *(i for i in A[t] if i not in D[t])]:
            b, a, d = B[t].get(i), A[t].get(i), D[t].get(i)
            if (t, i) in fest: E[t][i] = a if fest[t, i] == 'app' else d; continue
            if a is None or d is None:
                if b is None: E[t][i] = a or d; continue
                da = a or d  # die andere Seite hat die Zeile gelöscht
                if ohne(da) == ohne(b): continue
                if d is None:
                    if frage('geloescht', t, i, '', a, '', b) != 'datei': E[t][i] = a
                else: E[t][i] = d
                continue
            b = b or {s: None if s in ZAHLEN else '' for s in sp}
            if t == 'lage':  # eine Position ist nur als Ganzes sinnvoll
                E[t][i] = d if a == b or a == d else a if d == b else a if frage('feld', t, i, '', a, d, b) == 'app' else d
                continue
            z = {}
            for s in sp:
                if a[s] == d[s] or a[s] == b.get(s, ''): z[s] = d[s]
                elif d[s] == b.get(s, ''): z[s] = a[s]
                elif s == 'stromkreis': z[s] = d[s]
                else: z[s] = a[s] if frage('feld', t, i, s, a[s], d[s], b.get(s, '')) == 'app' else d[s]
            E[t][i] = z

    # 3. Ein Kabel gehört zu einem Stromkreis. Maßgebend ist kreise.kabel.
    an = {}
    for i, z in E['kreise'].items():
        if z['kabel']: an.setdefault(z['kabel'], []).append(i)
    for w, ks in an.items():
        if len(ks) < 2: continue
        d = [i for i in ks if D['kreise'].get(i, {}).get('kabel') == w]; a = [i for i in ks if i not in d]
        if not a or not d: continue
        weg = d if frage('feld', 'kabel', w, 'stromkreis', ', '.join(a), ', '.join(d)) == 'app' else a
        for i in weg: E['kreise'][i] = {**E['kreise'][i], 'kabel': ''}
    an = {z['kabel']: i for i, z in E['kreise'].items() if z['kabel']}
    for i, z in E['kabel'].items(): E['kabel'][i] = {**z, 'stromkreis': an.get(i, '')}

    anders = lambda S: sorted({i for t in TABELLEN for i in {*E[t], *S[t]} if E[t].get(i) != S[t].get(i)})
    return E, {'aus_datei': anders(A0), 'aus_app': anders(D), 'widersprueche': offen, 'umnummeriert': neu, 'umbenannt': um}


# ---------------------------------------------------------------- Kennung
DATEIEN = ('daten.json', 'grundriss.json', 'haus-im-zeitverlauf.html', 'leitungen.json', 'wissen.json')


def pruefsumme(inhalt):
    """SHA-256 über den Inhalt. Bei JSON zählen nur die Werte, nicht Leerzeichen, Reihenfolge der Felder oder 1.0 statt 1."""
    def glatt(x):
        if isinstance(x, dict): return {k: glatt(v) for k, v in x.items()}
        if isinstance(x, list): return [glatt(v) for v in x]
        return int(x) if isinstance(x, float) and x.is_integer() else x
    s = inhalt if isinstance(inhalt, str) else json.dumps(glatt(inhalt), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(s.encode('utf-8', 'surrogatepass')).hexdigest()


def kennung(summen):
    """{Dateiname: Prüfsumme} -> kurze Kennung für den ganzen Datenstand, z. B. 7F3A-91C2"""
    k = hashlib.sha256('\n'.join(f'{n} {s}' for n, s in sorted(summen.items())).encode()).hexdigest()[:8].upper()
    return f'{k[:4]}-{k[4:]}'


def kennung_von(quelle):
    quelle = pathlib.Path(quelle)
    if quelle.is_file():
        with zipfile.ZipFile(quelle) as z: roh = {n.split('/')[-1]: z.read(n) for n in z.namelist() if n.split('/')[-1] in DATEIEN and not n.startswith('__MACOSX/')}
    else: roh = {n: (quelle / n).read_bytes() for n in DATEIEN if (quelle / n).is_file()}
    if not roh: sys.exit('Keine passende Datei gefunden')
    texte = {n: b.decode('utf-8-sig') for n, b in roh.items()}
    return kennung({n: pruefsumme(t if n.endswith('.html') else json.loads(t)) for n, t in texte.items()})


# ---------------------------------------------------------------- CSV
def csv_text(t, zeilen):
    zahl = lambda v: '' if v is None else f'{v:g}'.replace('.', ',')
    sp = TABELLEN[t][1]; f = io.StringIO(newline=''); w = csv.writer(f, delimiter=';', lineterminator='\n'); w.writerow(sp)
    for z in zeilen: w.writerow([zahl(z[s]) if s in ZAHLEN else z[s] for s in sp])
    return '\ufeff' + f.getvalue()


def csv_lesen(t, s):
    sp = TABELLEN[t][1]
    return {z[sp[0]]: {k: (float(z[k].replace(',', '.')) if z.get(k) else None) if k in ZAHLEN else (z.get(k) or '').strip() for k in sp}
            for z in csv.DictReader(io.StringIO(s.lstrip('\ufeff')), delimiter=';')}


def haupt(quelle, ziel, schreiben):
    quelle, ziel = pathlib.Path(quelle), pathlib.Path(ziel)
    if quelle.is_file():
        with zipfile.ZipFile(quelle) as z: lies = {n: z.read(n).decode() for n in z.namelist() if n.endswith(('.csv', 'basis.json'))}.get
    else: lies = lambda n: (quelle / n).read_text(encoding='utf-8')
    B = json.loads(lies('abgleich/basis.json'))

    def tabelle(t, lesen):
        try: s = lesen(TABELLEN[t][0])
        except FileNotFoundError: s = None
        if s is not None: return csv_lesen(t, s)
        if t not in FREIWILLIG: sys.exit(f'{TABELLEN[t][0]}.csv fehlt')
        return dict(B.get(t, {}))
    A = {t: tabelle(t, lambda d: lies(f'daten/{d}.csv')) for t in TABELLEN}
    D = {t: tabelle(t, lambda d: (ziel / f'{d}.csv').read_text(encoding='utf-8')) for t in TABELLEN}
    E, r = zusammen(B, A, D)
    if r['umbenannt']: print(len(r['umbenannt']), 'Leitungen und Dosen der App hatten noch die alte Nummer')
    print('Aus der App übernommen:', ', '.join(r['aus_app']) or 'nichts')
    for w in r['widersprueche']: print(f"Widerspruch {w['schluessel']}: App {w['app']!r}, Repo {w['datei']!r}. Repo bleibt, bitte in der App entscheiden.")
    if schreiben:
        for t, (d, _) in TABELLEN.items():
            if E[t] != D[t]: (ziel / f'{d}.csv').write_text(csv_text(t, E[t].values()), encoding='utf-8')
    elif r['aus_app']: print('Nur geprüft. Mit --schreiben werden die CSV-Dateien geändert.')
    return 2 if r['widersprueche'] else 0


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--kennung': print(kennung_von(sys.argv[2])); sys.exit()
    a = [x for x in sys.argv[1:] if x != '--schreiben']
    if len(a) != 2: sys.exit(__doc__)
    sys.exit(haupt(*a, '--schreiben' in sys.argv))
