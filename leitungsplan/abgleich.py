#!/usr/bin/env python3
"""Abgleich zwischen App und den CSV-Dateien in einem Git-Repo.

Verglichen wird mit dem Stand, den beide zuletzt gemeinsam hatten (basis). Hat nur eine Seite ein Feld
geändert, gilt diese Änderung. Haben beide es verschieden geändert, ist es ein Widerspruch.

Die App ruft zusammen() auf. Für die Gegenrichtung, Export der App in die CSV-Dateien:
    python3 abgleich.py <export.zip oder Ordner des Exports> <Ordner der CSV-Dateien> [--schreiben]
Bei Widersprüchen bleibt dann der Stand im Repo, entschieden wird in der App.

Fehlende feste IDs (Spalte schluessel) in den CSV-Dateien ergänzen:
    python3 abgleich.py --schluessel <Ordner der CSV-Dateien>

Kennung eines Datenstands zum Vergleich mit der Anzeige in der App:
    python3 abgleich.py --kennung <ZIP oder Ordner mit den Dateien zum Einspielen>
"""
import csv, hashlib, io, json, pathlib, random, re, sys, zipfile

# Spalten in der Reihenfolge der CSV-Dateien. Erste Spalte ist der Schlüssel.
TABELLEN = {
    'orte': ('orte', 'kuerzel name art bemerkung schluessel'),
    'geraete': ('betriebsmittel', 'id ort feld reihe platz te art bezeichnung typ daten pole aussenleiter speisung speisung_sicher stellung beleg offen schluessel'),
    'kreise': ('stromkreise', 'id verteiler bezeichnung ziel geraete kabel aussenleiter ziel_sicher status beleg offen schluessel'),
    'kabel': ('kabel', 'id bezeichnung kurz von nach typ adern querschnitt_mm2 laenge_m aussen_mm stromkreis status etikett etikett_am beleg offen gewerk duplex alt schluessel'),
    'rohre': ('rohre', 'id gewerk bezeichnung kurz von nach material dn gefaelle_prozent laenge_m status etikett etikett_am beleg offen archiv alt schluessel'),
    'lage': ('lage', 'objekt geschoss x y x_schema y_schema sicher hinweis'),
    'racks': ('racks', 'ort he zaehlung einbau beleg offen'),
    'netzgeraete': ('netzgeraete', 'id ort geschoss raum art bezeichnung typ bauart ports he he_hoehe auflegung status beleg offen alt schluessel'),
    'ports': ('ports', 'id geraet port bezeichnung patch ziel status hinweis beleg offen schluessel'),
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


# Wo sichtbare IDs stehen. In von, nach, geraete, speisung und patch können es mehrere sein, mit Text dazwischen.
VERWEISE = {
    'orte': ('kuerzel',), 'geraete': ('id', 'ort', 'speisung'), 'kreise': ('id', 'verteiler', 'geraete', 'kabel'), 'kabel': ('id', 'von', 'nach', 'stromkreis', 'duplex'),
    'rohre': ('id', 'von', 'nach'), 'lage': ('objekt',), 'racks': ('ort',), 'netzgeraete': ('id', 'ort'), 'ports': ('id', 'geraet', 'patch')}
MIT_ALT = ('kabel', 'rohre', 'netzgeraete')

# Feste ID im Hintergrund: Sie ändert sich nie, auch wenn die sichtbare ID wechselt. racks und lage gehören zu ihrem Ort und brauchen keine.
MIT_SCHLUESSEL = tuple(t for t, (_, sp) in TABELLEN.items() if 'schluessel' in sp)


def neuer_schluessel():
    """Vorn ein Buchstabe, damit keine Tabellenkalkulation eine Zahl daraus macht. 34^7 mal 24 Möglichkeiten, Dopplungen sind praktisch ausgeschlossen."""
    return random.choice(ZEICHEN[10:].lower()) + ''.join(random.choices(ZEICHEN.lower(), k=7))


def mit_schluessel(S):
    """Fehlende feste IDs ergänzen, vorhandene bleiben"""
    return {t: {i: {**z, 'schluessel': z['schluessel'] or neuer_schluessel()} if t in MIT_SCHLUESSEL else z for i, z in zeilen.items()} for t, zeilen in S.items()}


def ohne_schluessel(z): return z and {k: v for k, v in z.items() if k != 'schluessel'}


def neue_id(i, um):
    """Ein Port wie ND3T4:1 zieht mit seinem Gerät um"""
    g, p, port = i.rpartition(':')
    return um[i] if i in um else um[g] + p + port if p and g in um else i


def umbenennen(S, um):
    """Sichtbare IDs in einem Stand ändern, samt allen Verweisen. Auch ein Tausch zweier IDs geht."""
    for t, felder in VERWEISE.items():
        ziele = {neue_id(i, um) for i in S[t] if neue_id(i, um) != i}
        zeilen = [z for i, z in S[t].items() if neue_id(i, um) != i or i not in ziele]  # wer den Platz räumen muss, ist in den Dateien gelöscht
        S[t] = {z[felder[0]]: z for z in ({**z, **{f: re.sub(r'[^\s,;+>()]+', lambda m: neue_id(m[0], um), z[f]) for f in felder}} for z in zeilen)}


def umbenannt(A, B, D):
    """{bisherige ID: neue ID} für alles, was in den Dateien D anders heißt. Erkannt an der festen ID, bei Leitungen und Dosen auch an der Spalte alt."""
    um = {}
    for t in MIT_ALT:
        for i, z in D[t].items():
            if z['alt'] and z['alt'] not in D[t] and (z['alt'] in A[t] or z['alt'] in B[t]) and i not in A[t] and i not in B[t]: um[z['alt']] = i
    for t in MIT_SCHLUESSEL:
        da = {z['schluessel']: i for i, z in D[t].items() if z['schluessel']}
        for S in (A, B):
            for i, z in S[t].items():
                if da.get(z['schluessel'], i) != i: um.setdefault(i, da[z['schluessel']])
    while True:  # Steht auf dem neuen Platz etwas, das jemand in der App geändert hat, wird nicht umbenannt, sondern gefragt
        stoert = set()
        for t in VERWEISE:
            ziele = {neue_id(i, um) for i in {**A[t], **B[t]} if neue_id(i, um) != i}
            stoert |= {i for i, z in A[t].items() if i in ziele and neue_id(i, um) == i and ohne_schluessel(z) != ohne_schluessel(B[t].get(i))}
        weg = [i for i, j in um.items() if any(s == j or s.startswith(j + ':') for s in stoert)]
        if not weg: break
        for i in weg: del um[i]
    return {i: j for i, j in um.items() if ':' not in i or neue_id(i, {x: y for x, y in um.items() if x != i}) != j}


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
    um = umbenannt(A, B, D)
    if um: umbenennen(A, um); umbenennen(B, um)
    for i in {*um.values()} & {*L(D)}:  # die alte Nummer selbst ist keine Änderung, über die jemand entscheiden muss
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

    def ohne(z): return {k: v for k, v in z.items() if k not in ('stromkreis', 'schluessel')}  # stromkreis ergibt sich aus kreise.kabel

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
                if s == 'schluessel': z[s] = d[s] or a[s]
                elif a[s] == d[s] or a[s] == b.get(s, ''): z[s] = d[s]
                elif d[s] == b.get(s, ''): z[s] = a[s]
                elif s == 'stromkreis': z[s] = d[s]
                else: z[s] = a[s] if frage('feld', t, i, s, a[s], d[s], b.get(s, '')) == 'app' else d[s]
            E[t][i] = z

    for (t, i), w in fest.items(): E[t][i] = {**E[t][i], 'schluessel': D[t][i]['schluessel'] or A[t][i]['schluessel']}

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

    anders = lambda S: sorted({i for t in TABELLEN for i in {*E[t], *S[t]} if ohne_schluessel(E[t].get(i)) != ohne_schluessel(S[t].get(i))})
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
    E, r = zusammen(B, A, D); E = mit_schluessel(E)
    if r['umbenannt']: print(len(r['umbenannt']), 'Einträge der App hatten noch die alte ID')
    print('Aus der App übernommen:', ', '.join(r['aus_app']) or 'nichts')
    for w in r['widersprueche']: print(f"Widerspruch {w['schluessel']}: App {w['app']!r}, Repo {w['datei']!r}. Repo bleibt, bitte in der App entscheiden.")
    if schreiben:
        for t, (d, _) in TABELLEN.items():
            if E[t] != D[t]: (ziel / f'{d}.csv').write_text(csv_text(t, E[t].values()), encoding='utf-8')
    elif r['aus_app']: print('Nur geprüft. Mit --schreiben werden die CSV-Dateien geändert.')
    return 2 if r['widersprueche'] else 0


def schluessel_ergaenzen(ordner):
    dateien = {t: p for t in MIT_SCHLUESSEL if (p := pathlib.Path(ordner) / f'{TABELLEN[t][0]}.csv').exists()}
    S = {t: csv_lesen(t, p.read_text(encoding='utf-8')) for t, p in dateien.items()}; neu = mit_schluessel(S)
    for t, p in dateien.items():
        if n := sum(not z['schluessel'] for z in S[t].values()): p.write_text(csv_text(t, neu[t].values()), encoding='utf-8'); print(f'{p.name}: {n} ergänzt')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--schluessel': schluessel_ergaenzen(sys.argv[2]); sys.exit()
    if len(sys.argv) == 3 and sys.argv[1] == '--kennung': print(kennung_von(sys.argv[2])); sys.exit()
    a = [x for x in sys.argv[1:] if x != '--schreiben']
    if len(a) != 2: sys.exit(__doc__)
    sys.exit(haupt(*a, '--schreiben' in sys.argv))
