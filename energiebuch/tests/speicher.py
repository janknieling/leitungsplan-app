"""Ersatz für InfluxDB in den Tests und erfundene Messwerte. Keine echten Verbrauchsdaten."""
import bisect, math, random
from datetime import datetime, timedelta, timezone


class Speicher:
    """Gleiche Methoden wie influx.Influx, Daten liegen in {entity: [(Zeit, Wert), ...]}"""
    def __init__(self, daten): self.daten = {e: sorted((t.astimezone(timezone.utc), v) for t, v in p) for e, p in daten.items()}

    def nachbarn(self, reihen, zeiten, spanne):
        vor, nach = {}, {}
        for e, _ in reihen:
            p = self.daten.get(e, [])
            for t in zeiten:
                i = bisect.bisect_right(p, (t, float('inf')))
                if i and (spanne is None or p[i - 1][0] >= t - spanne): vor[e, t] = p[i - 1]
                if i < len(p) and (spanne is None or p[i][0] < t + spanne): nach[e, t] = p[i]
        return vor, nach

    def raender(self, reihen):
        da = [e for e, _ in reihen if self.daten.get(e)]
        return {e: self.daten[e][0] for e in da}, {e: self.daten[e][-1] for e in da}

    def reihe(self, entity, einheit, von, bis, fenster):
        p = [p for p in self.daten.get(entity, []) if von <= p[0] < bis]
        return p, list(zip(p, p[1:]))


def erfinde(zone, jetzt, takt=2):
    """Monatliche Ablesungen ab 2024, seit 1.8.2026 live. Am PV-Zähler fehlt ein Stück."""
    z = random.Random(1); start, live = datetime(2024, 3, 1, 8, tzinfo=zone), datetime(2026, 8, 1, 9, tzinfo=zone)
    def last(t):
        h, d = t.hour + t.minute / 60, t.timetuple().tm_yday
        winter = (1 + math.cos((d - 15) / 365 * 2 * math.pi)) / 2
        sonne = max(0, math.sin((h - 6 - 2 * winter) / (12 - 4 * winter) * math.pi)) if 6 + 2 * winter < h < 18 - 2 * winter else 0
        haus = .35 + (.5 if 17 < h < 22 else 0) + (.3 if 6 < h < 8 else 0)
        return haus, .3 + 2.2 * winter, sonne * (9 - 7 * winter), 7 if t.weekday() in (1, 4) and 19 <= h < 21 else 0
    n = {k: 0. for k in ('netzbezug_zaehlerstand', 'einspeisung_zaehlerstand', 'haushalt_zaehlerstand', 'pv_zaehlerstand', 'wallbox_zaehlerstand', 'wasser_zaehlerstand')}
    r = {k: [] for k in n}; zuletzt = {}
    t, monat = start, None
    while t <= jetzt:
        dt = takt / 60 if t >= live else 1
        haus, wp, pv, auto = last(t); haus *= z.uniform(.6, 1.4); pv *= z.uniform(.5, 1)
        eigen = min(pv, haus + wp + auto)
        for k, v in zip(n, (haus + wp + auto - eigen, pv - eigen, max(0, haus - eigen), pv, auto, .02 if 6 < t.hour < 22 else 0)): n[k] += v * dt
        if t >= live or (t.month != monat and t.day >= 1):
            for k, v in n.items():
                w = round(v + 1000, 2 if k.startswith('wasser') else 3)
                if zuletzt.get(k) == w: continue  # Home Assistant schreibt nur Änderungen
                zuletzt[k] = w; r[k].append((t + timedelta(seconds=z.randint(0, 59)) if t >= live else t, w))
        monat = t.month; t += timedelta(hours=dt)
    a, b = datetime(2026, 12, 10, 10, 20, tzinfo=zone), datetime(2026, 12, 11, 9, 5, tzinfo=zone)
    r['pv_zaehlerstand'] = [p for p in r['pv_zaehlerstand'] if not a < p[0] < b]
    r['pv_zaehlerstand_alt'] = [(datetime(2022, 5, 1, tzinfo=zone), 0.), (datetime(2023, 6, 1, tzinfo=zone), 5000.), (datetime(2024, 2, 29, tzinfo=zone), 8000.)]
    return r


def zeilen(daten, einheit=lambda e: 'm³' if e.startswith('wasser') else 'kWh'):
    """Line Protocol, wie Home Assistant und ein Import es schreiben"""
    for e, p in daten.items():
        for i, (t, v) in enumerate(p):
            tags = ',quelle=import' if i % 2 else ''  # mal mit, mal ohne Tag
            yield f'{einheit(e)},domain=sensor,entity_id={e}{tags} value={v!r},friendly_name_str="x" {round(t.timestamp() * 1e6) * 1000}'
