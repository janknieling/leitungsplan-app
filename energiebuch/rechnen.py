"""Zählerstände, Verbrauch, Kosten und Prognose. Kennt Influx nur über nachbarn/raender/reihe."""
import time
from datetime import date, datetime, timedelta

LUECKE = timedelta(minutes=30)   # kürzere Pausen sind normal
SPRUNG = 0.5                     # so viel darf der Zähler in einer Pause weiterlaufen, ohne dass sie als Lücke gilt
SUCHE = timedelta(days=2)
MERKZEIT = 600                   # Sekunden, die nachgeschlagene Stände im Speicher bleiben
TAG = timedelta(days=1)
BLOCK = 40                       # so viele Zeitpunkte gehen in eine Abfrage


def luecke(a, b, sprung):
    """Fehlen zwischen zwei Messwerten Daten? Ein stehender Zähler sendet nichts Neues,
    das ist keine Lücke. Erst wenn der Stand danach gesprungen ist, fehlt etwas."""
    return b[0] - a[0] > LUECKE and b[1] - a[1] > sprung


def zwischen(a, b, t):
    if b[0] == a[0]: return a[1]
    return a[1] + (b[1] - a[1]) * ((t - a[0]) / (b[0] - a[0]))


def voll(x): return x['wert'] is not None and not x['unvollstaendig']


def heizkurve(p):
    """Kleinste Quadrate für Menge = fest * Tage + je * Gradtage aus [(Tage, Gradtage, Menge)].
    None bei weniger als zwölf Monaten oder wenn das Wetter die Menge nicht erklärt."""
    if len(p) < 12: return None
    tt, tg, gg = sum(t * t for t, _, _ in p), sum(t * g for t, g, _ in p), sum(g * g for _, g, _ in p)
    tv, gv = sum(t * v for t, _, v in p), sum(g * v for _, g, v in p); det = tt * gg - tg * tg
    if gg <= 0 or det <= 1e-9 * tt * gg: return None
    fest, je = (tv * gg - gv * tg) / det, (gv * tt - tv * tg) / det
    if fest < 0: fest, je = 0, gv / gg
    m = sum(v for *_, v in p) / len(p); rest, alles = sum((v - fest * t - je * g) ** 2 for t, g, v in p), sum((v - m) ** 2 for *_, v in p)
    return (fest, je) if je > 0 and alles > 0 and 1 - rest / alles >= 0.6 else None


class Buch:
    def __init__(self, influx, liste, zone, jetzt=None, wetter=None):
        self.influx, self.zone, self.wetter = influx, zone, wetter
        self.jetzt = jetzt or (lambda: datetime.now(zone))
        self.zaehler = {z['id']: z for z in liste['zaehler']}
        self.berechnet = {z['id']: z for z in liste.get('berechnet', [])}
        doppelt = self.zaehler.keys() & self.berechnet.keys()
        if doppelt: raise ValueError(f'id doppelt vergeben: {doppelt}')
        for b in self.berechnet.values():
            fehlt = b['formel'].keys() - self.zaehler.keys()
            if fehlt: raise ValueError(f'{b["id"]}: unbekannte Zähler {fehlt}')
        self.alle = {**self.zaehler, **self.berechnet}
        for z in self.alle.values():
            if z.get('heizung', z['id']) not in self.alle: raise ValueError(f'{z["id"]}: unbekannte Heizung {z["heizung"]}')
        self.merk, self.rand = {}, (0, {}, {})

    def kette(self, z): return [z['entity'], *z.get('vorgaenger', [])]
    def teile(self, i): return self.berechnet[i]['formel'] if i in self.berechnet else {i: 1}

    # ------------------------------------------------------------ Stände
    def raender(self):
        if time.monotonic() - self.rand[0] > MERKZEIT or not self.rand[1]:
            self.rand = (time.monotonic(), *self.influx.raender({(e, z['einheit']) for z in self.zaehler.values() for e in self.kette(z)}))
        return self.rand[1:]

    def nachbarn(self, ids, zeiten):
        """Füllt den Merkspeicher für alle Paare aus Reihe und Zeit"""
        n = time.monotonic()
        if len(self.merk) > 50000: self.merk.clear()
        reihen = {(e, self.zaehler[i]['einheit']) for i in ids for e in self.kette(self.zaehler[i])}
        gut = lambda e, t: (m := self.merk.get((e, t))) and n - m[0] < MERKZEIT
        zeiten = [t for t in dict.fromkeys(zeiten) if any(not gut(e, t) for e, _ in reihen)]
        if not zeiten: return
        vor, nach = {}, {}
        for k in range(0, len(zeiten), BLOCK):
            teil = zeiten[k:k + BLOCK]; v, w = self.influx.nachbarn(reihen, teil, SUCHE); vor.update(v); nach.update(w)
            # Lange stille Zähler (alte Ablesungen, unbenutzte Wallbox) ohne Zeitgrenze nachholen
            offen = {(e, m, t) for e, m in reihen for t in teil if (e, t) not in vor or (e, t) not in nach}
            if offen:
                v, w = self.influx.nachbarn({(e, m) for e, m, _ in offen}, [t for t in teil if any(t == x[2] for x in offen)], None)
                vor.update(v); nach.update(w)
        for t in zeiten:
            for e, _ in reihen: self.merk[e, t] = (n, vor.get((e, t)), nach.get((e, t)))

    def stand(self, i, t):
        """Stand eines Zählers zur Zeit t. art: genau, geschaetzt (Datenlücke), keiner"""
        z = self.zaehler[i]; self.nachbarn([i], [t])
        for e in self.kette(z):
            _, a, b = self.merk[e, t]
            if a is None: continue  # Zähler gab es noch nicht, Vorgänger fragen
            d = {'art': 'genau', 'wert': a[1], 'reihe': e, 'alt': e != z['entity'], 'gemessen': a[0], 'danach': b and b[0]}
            if b and luecke(a, b, z.get('sprung', SPRUNG)):
                d.update(art='geschaetzt', wert=zwischen(a, b, t), min=a[1], max=b[1])
            return d
        return {'art': 'keiner', 'wert': None}

    def staende(self, t):
        self.nachbarn(self.zaehler, [t])
        return {i: self.stand(i, t) for i in self.zaehler}

    # ------------------------------------------------------------ Verbrauch
    def einzeln(self, i, a, b):
        """Verbrauch eines Zählers zwischen zwei Zeiten, auch über einen Zählertausch hinweg"""
        z, (erste, letzte) = self.zaehler[i], self.raender()
        va, vb = self.stand(i, a), self.stand(i, b)
        if vb['art'] == 'keiner': return {'wert': None, 'geschaetzt': False, 'unvollstaendig': True}
        kette = self.kette(z); kb = kette.index(vb['reihe'])
        unvoll = va['art'] == 'keiner'
        ka = len(kette) if unvoll else kette.index(va['reihe'])
        summe, bis = 0, vb['wert']
        for k in range(kb, min(ka, len(kette) - 1) + 1):
            e = kette[k]
            if k != kb:
                if e not in letzte: continue
                bis = letzte[e][1]
            summe += bis - (va['wert'] if k == ka else erste[e][1])
        if summe < -0.001: return {'wert': None, 'geschaetzt': False, 'unvollstaendig': True}  # Zähler zurückgesetzt
        return {'wert': summe, 'geschaetzt': 'geschaetzt' in (va['art'], vb['art']), 'unvollstaendig': unvoll}

    def verbrauch(self, i, a, b): return self.menge(self.teile(i), a, b)

    def menge(self, formel, a, b):
        t = [(f, self.einzeln(k, a, b)) for k, f in formel.items()]
        return {'wert': None if any(x['wert'] is None for _, x in t) else sum(f * x['wert'] for f, x in t),
                'geschaetzt': any(x['geschaetzt'] for _, x in t), 'unvollstaendig': any(x['unvollstaendig'] for _, x in t)}

    def mitternacht(self, d): return datetime(d.year, d.month, d.day, tzinfo=self.zone)

    def grenzen(self, raster, tag):
        """Grenzen der Säulen in Ortszeit. raster: tag (Stunden), monat (Tage), jahr (Monate), jahre"""
        if raster == 'tag':
            a, b = self.mitternacht(tag).timestamp(), self.mitternacht(tag + TAG).timestamp()
            return [datetime.fromtimestamp(a + 3600 * n, self.zone) for n in range(int((b - a) // 3600) + 1)]  # 23 oder 25 Stunden bei Zeitumstellung
        if raster == 'monat':
            d = tag.replace(day=1); r = [d]
            while r[-1].month == d.month: r.append(r[-1] + TAG)
        elif raster == 'jahr': r = [date(tag.year, m, 1) for m in range(1, 13)] + [date(tag.year + 1, 1, 1)]
        elif raster == 'jahre':
            erste, _ = self.raender()
            r = [date(y, 1, 1) for y in range(min((p[0].year for p in erste.values()), default=tag.year), self.jetzt().year + 2)]
        else: raise ValueError('Unbekanntes Raster')
        return [self.mitternacht(d) for d in r]

    def saeulen(self, i, grenzen):
        n = self.jetzt()
        self.nachbarn(self.teile(i), [min(g, n) for g in grenzen if g <= n] + [n])
        r = []
        for a, b in zip(grenzen, grenzen[1:]):
            if a >= n: r.append({'von': a, 'bis': b, 'wert': None, 'geschaetzt': False, 'unvollstaendig': False, 'laeuft': False}); continue
            r.append({'von': a, 'bis': b, **self.verbrauch(i, a, min(b, n)), 'laeuft': b > n})
        return r

    # ------------------------------------------------------------ Verlauf
    def verlauf(self, i, von, bis):
        z = self.zaehler[i]; bis = min(bis, self.jetzt())
        if bis <= von: return {'punkte': [], 'luecken': []}
        fenster = min(LUECKE.total_seconds(), max(60, (bis - von).total_seconds() / 1000))  # nie länger als LUECKE, sonst bliebe eine Lücke unbemerkt
        a, b = self.stand(i, von), self.stand(i, bis)
        punkte, paare = [], []
        for e in reversed(self.kette(z)):
            p, x = self.influx.reihe(e, z['einheit'], von, bis, fenster)
            if p:  # über den Rand hinaus, falls eine Lücke vor dem Zeitraum beginnt oder danach endet
                self.nachbarn([i], [von, bis]); davor, danach = self.merk[e, von][1], self.merk[e, bis][2]
                x = [*([(davor, p[0])] if davor else []), *x, *([(p[-1], danach)] if danach else [])]
            paare += x; punkte.append(p[::max(1, len(p) // 1500)])
        # Randwerte aus der Zeit davor, damit die Linie die ganze Breite füllt
        if a['wert'] is not None:
            k = len(punkte) - 1 - self.kette(z).index(a['reihe'])
            punkte[k] = [(von, a['wert']), *[p for p in punkte[k] if p[0] > von]]
        if b['wert'] is not None:
            k = len(punkte) - 1 - self.kette(z).index(b['reihe'])
            punkte[k] = [*punkte[k], (bis, b['wert'])]
        s = z.get('sprung', SPRUNG)
        if not paare:  # der ganze Zeitraum liegt in einer Lücke
            for e in self.kette(z):
                _, x, y = self.merk[e, von]
                if x and y: paare = [(x, y)]; break
        l = [(x[0], y[0], y[1] - x[1]) for x, y in paare if luecke(x, y, s)]
        return {'punkte': [p for p in punkte if p], 'luecken': l}

    # ------------------------------------------------------------ Kosten und Prognose
    def abschnitte(self, tarife, a, b):
        """Zeitraum an den Tarifwechseln teilen: (von, bis, Tarif oder None)"""
        t = sorted(tarife, key=lambda x: x['ab']); r = []
        wechsel = [self.mitternacht(date.fromisoformat(x['ab'])) for x in t]
        rand = [a, *[w for w in wechsel if a < w < b], b]
        for u, v in zip(rand, rand[1:]):
            gilt = [x for x, w in zip(t, wechsel) if w <= u]
            r.append((u, v, gilt[-1] if gilt else None))
        return r

    def rest(self, formel, a, n, e):
        """Was von n bis e noch dazukommt: Verbrauch im selben Zeitraum des Vorjahres mal Verhältnis der
        letzten Monate zum Vorjahr. Ohne Vorjahr gleichmäßig hochgerechnet. Liefert (weg, Menge, Faktor)."""
        vor = lambda t: datetime.fromtimestamp(t.timestamp() - 365 * 86400, self.zone)
        c = min(a, n - 90 * TAG); self.nachbarn(formel, [a, n, c, vor(n), vor(e), vor(c)])
        neu, alt, rest = self.menge(formel, c, n), self.menge(formel, vor(c), vor(n)), self.menge(formel, vor(n), vor(e))
        if voll(neu) and voll(alt) and voll(rest) and alt['wert'] > 1e-6:
            faktor = min(2, max(0.5, neu['wert'] / alt['wert'])); return 'vorjahr', rest['wert'] * faktor, faktor
        return 'linear', (self.menge(formel, a, n)['wert'] or 0) / max((n - a) / TAG, 1 / 24) * ((e - n) / TAG), None

    def heizrest(self, i, a, n, e, weg):
        """Rest mit Gradtagen für Zähler, an denen die Heizung hängt. Sie braucht je Tag einen festen Teil
        (Warmwasser) und je Gradtag einen weiteren. Beide kommen aus den letzten drei Jahren, das Wetter bis zum
        Ende des Jahres aus dem Mittel der Vorjahre. Alles andere am Zähler läuft über rest(). None, wenn es nicht passt."""
        h, w = self.alle[i].get('heizung'), self.wetter
        if not h or not w or not w.letzter: return None
        heiz, ab, heute = self.teile(h), date(n.year - 3, n.month, 1), n.date()
        monate = [ab]
        while monate[-1] < heute.replace(day=1): monate.append((monate[-1] + 32 * TAG).replace(day=1))
        self.nachbarn(heiz, [self.mitternacht(d) for d in monate])
        p = []
        for x, y in zip(monate, monate[1:]):
            v, g = self.menge(heiz, self.mitternacht(x), self.mitternacht(y)), w.gradtage(x, y)
            if voll(v) and g is not None: p.append(((y - x).days, g, v['wert']))
        k = heizkurve(p)
        if not k: return None
        fest, je = k
        # Wie viel mehr oder weniger als erwartet war es zuletzt? Dafür zählt das wirkliche Wetter.
        c, d = heute - 90 * TAG, min(heute, w.letzter + TAG); g = w.gradtage(c, d) if d - c > 60 * TAG else None
        ist = self.menge(heiz, self.mitternacht(c), self.mitternacht(d)); soll = fest * (d - c).days + je * g if g is not None else 0
        faktor = min(2, max(0.5, ist['wert'] / soll)) if voll(ist) and soll > 1e-6 else 1
        ende = e.date(); kommt, jahre = w.ueblich(heute, ende)
        if kommt is None: return None
        r = (fest * ((e - n) / TAG) + je * kommt * ((e - n) / (e - self.mitternacht(heute)))) * faktor
        sonst = dict(self.teile(i))
        for z, f in heiz.items(): sonst[z] = sonst.get(z, 0) - f
        sonst = {z: f for z, f in sonst.items() if f}
        if sonst:
            s = self.rest(sonst, a, n, e)
            if s[0] == 'linear' and weg == 'vorjahr': return None  # das ganze Vorjahr ist dann die bessere Grundlage
            r += s[1]
        bisher, normal = w.gradtage(a.date(), d), w.ueblich(a.date(), d)[0]
        return {'rest': r, 'jahre': jahre, 'fest': fest, 'je_gradtag': je, 'anpassung': faktor, 'kaelter': bisher / normal - 1 if bisher and normal else None}

    def prognose(self, i, tarife, beginn=(1, 1)):
        """Hochrechnung für das laufende Abrechnungsjahr"""
        n = self.jetzt(); m, d = beginn
        start = date(n.year, m, d)
        if self.mitternacht(start) > n: start = date(n.year - 1, m, d)
        a, e = self.mitternacht(start), self.mitternacht(date(start.year + 1, m, d))
        vor = lambda t: datetime.fromtimestamp(t.timestamp() - 365 * 86400, self.zone)
        formel = self.teile(i); self.nachbarn(formel, [a, n, vor(a), vor(e)])
        ist = self.verbrauch(i, a, n)
        if not voll(ist): return {'von': a, 'bis': e, 'ist': ist['wert'], 'moeglich': False}
        weg, kommt, faktor = self.rest(formel, a, n, e)
        w = self.heizrest(i, a, n, e, weg)
        if w: weg, kommt, faktor = 'gradtage', w.pop('rest'), None
        vorjahr = self.verbrauch(i, vor(a), vor(e))
        r = {'von': a, 'bis': e, 'moeglich': True, 'ist': ist['wert'], 'rest': kommt, 'summe': ist['wert'] + kommt, 'weg': weg, 'faktor': faktor, 'wetter': w,
             'geschaetzt': ist['geschaetzt'], 'vorjahr': vorjahr['wert'] if voll(vorjahr) else None, 'kosten': None}
        if tarife:
            jahr = (e - a) / TAG; arbeit = grund = abschlag = bisher = 0; ohne = False
            for u, v, t in self.abschnitte(tarife, a, e):
                if t is None: ohne = True; continue
                menge = (self.verbrauch(i, u, min(v, n))['wert'] or 0) if u < n else 0
                x = menge * t['preis']; bisher += x
                if v > n: x += kommt * ((v - max(u, n)) / (e - n)) * t['preis']
                anteil = (v - u) / TAG / jahr * 12
                arbeit += x; grund += anteil * t['grund']; abschlag += anteil * t['abschlag']
                bisher += (min(v, n) - u) / TAG / jahr * 12 * t['grund'] if u < n else 0
            r['kosten'] = {'arbeit': arbeit, 'grund': grund, 'summe': arbeit + grund, 'bisher': bisher, 'abschlag': abschlag, 'unvollstaendig': ohne}
        return r
