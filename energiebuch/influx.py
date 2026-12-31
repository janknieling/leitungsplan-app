"""Lesezugriff auf InfluxDB 2 über Flux. Nur Standardbibliothek, schreibt nie."""
import csv, io, json, re, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
NAME = re.compile(r'[a-z0-9_]+')
MS = timedelta(milliseconds=1)


class InfluxFehler(Exception): pass


def flux_zeit(t): return t.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def lies_zeit(s):
    # Influx liefert bis zu neun Nachkommastellen, Python kann sechs
    return datetime.fromisoformat(re.sub(r'(\.\d{6})\d+', r'\1', s).replace('Z', '+00:00'))


class Influx:
    def __init__(self, url, org, bucket, token):
        self.url, self.org, self.bucket, self.token = url.rstrip('/'), org, bucket, token

    def frage(self, flux):
        """Führt Flux aus, liefert Zeilen als dict (result, entity_id, _time, _value)"""
        if not self.token: raise InfluxFehler('Es fehlt noch der InfluxDB-Token in den Einstellungen der App.')
        r = urllib.request.Request(
            f'{self.url}/api/v2/query?org={urllib.request.quote(self.org)}',
            data=json.dumps({'query': flux, 'dialect': {'annotations': [], 'header': True}}).encode(),
            headers={'Authorization': f'Token {self.token}', 'Content-Type': 'application/json', 'Accept': 'application/csv'})
        try:
            with urllib.request.urlopen(r, timeout=60) as a: text = a.read().decode()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403): raise InfluxFehler('InfluxDB lehnt den Token ab. Er braucht Leserecht auf den Bucket.')
            try: grund = json.loads(e.read()).get('message', '')
            except ValueError: grund = ''
            raise InfluxFehler(f'InfluxDB meldet Fehler {e.code}. {grund[:200]}')
        except OSError as e: raise InfluxFehler(f'InfluxDB ist unter {self.url} nicht erreichbar ({e}).')
        zeilen, kopf = [], None
        for z in csv.reader(io.StringIO(text)):
            if not z or not any(z): kopf = None; continue  # Leerzeile trennt Tabellen mit eigenem Kopf
            if kopf is None:
                kopf = z
                if 'error' in kopf: kopf = ['', 'error', 'reference']
                continue
            d = dict(zip(kopf, z))
            if d.get('error'): raise InfluxFehler(f'InfluxDB: {d["error"][:200]}')
            zeilen.append(d)
        return zeilen

    def quelle(self, reihen, von, bis):
        """reihen: Menge von (entity_id, Einheit). Home Assistant legt je Einheit ein Measurement an."""
        for e, _ in reihen:
            if not NAME.fullmatch(e): raise ValueError(f'Ungültige entity_id: {e}')
        wahl = ' or '.join(f'(r._measurement == {json.dumps(m, ensure_ascii=False)} and r.entity_id == "{e}")' for e, m in sorted(reihen))
        return (f'from(bucket: {json.dumps(self.bucket)}) |> range(start: {von}, stop: {bis}) '
                f'|> filter(fn: (r) => r._field == "value" and r.domain == "sensor" and ({wahl}))')

    SPALTEN = ' |> keep(columns: ["entity_id", "_time", "_value"])'

    def nachbarn(self, reihen, zeiten, spanne):
        """Je (entity, Zeit) der letzte Messwert bis zu der Zeit und der erste danach.
        spanne=None sucht ohne Grenze."""
        q = []
        for i, t in enumerate(zeiten):
            ab = flux_zeit(t - spanne) if spanne else '1970-01-01T00:00:00Z'
            bis = flux_zeit(t + spanne) if spanne else '2200-01-01T00:00:00Z'
            q.append(f'{self.quelle(reihen, ab, flux_zeit(t + MS))} |> last(){self.SPALTEN} |> yield(name: "v{i}")')
            q.append(f'{self.quelle(reihen, flux_zeit(t + MS), bis)} |> first(){self.SPALTEN} |> yield(name: "n{i}")')
        vor, nach = {}, {}
        for z in self.frage('\n'.join(q)):
            i, p = int(z['result'][1:]), (lies_zeit(z['_time']), float(z['_value']))
            k = (z['entity_id'], zeiten[i])
            # Ein Zähler kann mehrere Reihen haben (Import und Live mit anderen Tags)
            if z['result'][0] == 'v': vor[k] = max(vor.get(k, p), p)
            else: nach[k] = min(nach.get(k, p), p)
        return vor, nach

    def raender(self, reihen):
        """Erster und letzter Messwert jeder Reihe überhaupt"""
        q = self.quelle(reihen, '1970-01-01T00:00:00Z', '2200-01-01T00:00:00Z')
        erste, letzte = {}, {}
        for z in self.frage(f'{q} |> first(){self.SPALTEN} |> yield(name: "e")\n{q} |> last(){self.SPALTEN} |> yield(name: "l")'):
            p, e = (lies_zeit(z['_time']), float(z['_value'])), z['entity_id']
            if z['result'] == 'e': erste[e] = min(erste.get(e, p), p)
            else: letzte[e] = max(letzte.get(e, p), p)
        return erste, letzte

    def reihe(self, entity, einheit, von, bis, fenster):
        """Verlauf, ausgedünnt auf den ersten und letzten Messwert je Fenster (Sekunden), dazu die Paare
        aufeinanderfolgender Messwerte über die Fenstergrenzen. Jede Pause, die länger ist als ein Fenster, ist so ein Paar."""
        q = f'{self.quelle({(entity, einheit)}, flux_zeit(von), flux_zeit(bis))} |> window(every: {int(fenster)}s)'
        erste, letzte = {}, {}
        for z in self.frage(f'{q} |> first(){self.SPALTEN} |> yield(name: "e")\n{q} |> last(){self.SPALTEN} |> yield(name: "l")'):
            p = (lies_zeit(z['_time']), float(z['_value'])); k = p[0].timestamp() // int(fenster)
            if z['result'] == 'e': erste[k] = min(erste.get(k, p), p)
            else: letzte[k] = max(letzte.get(k, p), p)
        k = sorted(erste)
        return sorted({*erste.values(), *letzte.values()}), [(letzte[a], erste[b]) for a, b in zip(k, k[1:])]
