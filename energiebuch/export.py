"""Zählerstände und Verbrauch als Excel- oder CSV-Datei. Nur Standardbibliothek."""
import csv, io, zipfile
from datetime import datetime, timedelta
from xml.sax.saxutils import escape

HOECHSTENS = 400   # Zeilen je Datei, damit die Abfrage einen kleinen Rechner nicht minutenlang beschäftigt


def zeiten(buch, von, bis, schritt):
    """Grenzen von Tag von bis einschließlich Tag bis, in Ortszeit, nicht über jetzt hinaus"""
    n, r = buch.jetzt(), []
    if schritt == 'stunde':
        a, b = buch.mitternacht(von).timestamp(), buch.mitternacht(bis + timedelta(days=1)).timestamp()
        if (b - a) / 3600 > HOECHSTENS + 25: return None
        r = [datetime.fromtimestamp(a + 3600 * k, buch.zone) for k in range(int((b - a) // 3600) + 1)]
    else:
        d, ende = von, bis + timedelta(days=1)
        while d < ende:
            r.append(buch.mitternacht(d))
            if len(r) > HOECHSTENS: return None
            d = d + timedelta(days=1) if schritt == 'tag' else d.replace(year=d.year + d.month // 12, month=d.month % 12 + 1, day=1)
        r.append(buch.mitternacht(ende))
    return [t for t in r if t < n] + ([n] if r[-1] >= n else [])


def tabellen(buch, von, bis, schritt):
    """(Name, Kopf, Einheiten, Zeilen) für Zählerstände und Verbrauch"""
    g = zeiten(buch, von, bis, schritt)
    if g is None: return None
    buch.nachbarn(buch.zaehler, g)
    echte, alle = list(buch.zaehler.values()), list(buch.alle.values())
    kopf = lambda l, *v: [*v, *[f'{z["name"]} ({z["einheit"]})' for z in l], 'Geschätzt']
    staende, verbrauch = [], []
    for t in g:
        s = [buch.stand(z['id'], t) for z in echte]
        staende.append([t, *[x['wert'] for x in s], ', '.join(z['name'] for z, x in zip(echte, s) if x['art'] == 'geschaetzt')])
    for a, b in zip(g, g[1:]):
        v = [buch.verbrauch(z['id'], a, b) for z in alle]
        # Unvollständige Zeiträume (Zähler kam erst später) bleiben leer, sonst sähen sie wie ein kleiner Verbrauch aus
        verbrauch.append([a, b, *[None if x['unvollstaendig'] else x['wert'] for x in v], ', '.join(z['name'] for z, x in zip(alle, v) if x['geschaetzt'] and not x['unvollstaendig'])])
    e = lambda l: [z['einheit'] for z in l]
    return [('Zählerstände', kopf(echte, 'Zeitpunkt'), [None, *e(echte), None], staende),
            ('Verbrauch', kopf(alle, 'Von', 'Bis'), [None, None, *e(alle), None], verbrauch)]


def runde(v, einheit): return round(v, 3) + 0.0 if einheit else v


def als_csv(tab):
    _, kopf, einheiten, zeilen = tab; o = io.StringIO(); w = csv.writer(o, delimiter=';', lineterminator='\r\n'); w.writerow(kopf)
    def text(v, e):
        if v is None: return ''
        if isinstance(v, datetime): return v.strftime('%d.%m.%Y %H:%M')
        return f'{runde(v, e):.3f}'.replace('.', ',') if e else v
    w.writerows([[text(v, e) for v, e in zip(z, einheiten)] for z in zeilen])
    return ('\ufeff' + o.getvalue()).encode()  # mit BOM erkennt Excel die Umlaute


def spalte(n):
    s = ''
    while n >= 0: s = chr(65 + n % 26) + s; n = n // 26 - 1
    return s


def als_xlsx(tabs):
    kopf = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'; haupt = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    bez = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'; paket = 'http://schemas.openxmlformats.org/package/2006/'
    def zelle(z, s, v, e):
        r = f'{spalte(s)}{z}'
        if v is None or v == '': return ''
        if isinstance(v, datetime): return f'<c r="{r}" s="2"><v>{(v.replace(tzinfo=None) - datetime(1899, 12, 30)) / timedelta(days=1):.10f}</v></c>'
        if e: return f'<c r="{r}" s="{4 if e == "m³" else 3}"><v>{runde(v, e)!r}</v></c>'
        return f'<c r="{r}" t="inlineStr"{" s=\"1\"" if z == 1 else ""}><is><t>{escape(v)}</t></is></c>'
    def blatt(tab):
        _, k, e, zeilen = tab; alle = [(k, [None] * len(k)), *[(z, e) for z in zeilen]]
        return (f'{kopf}<worksheet xmlns="{haupt}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
                f'<cols><col min="1" max="{len(k)}" width="19" customWidth="1"/></cols><sheetData>'
                + ''.join(f'<row r="{n}">' + ''.join(zelle(n, s, v, x) for s, (v, x) in enumerate(zip(z, ein))) + '</row>' for n, (z, ein) in enumerate(alle, 1)) + '</sheetData></worksheet>')
    n = range(1, len(tabs) + 1); o = io.BytesIO()
    with zipfile.ZipFile(o, 'w', zipfile.ZIP_DEFLATED) as z:
        ct = 'application/vnd.openxmlformats-officedocument.spreadsheetml.'
        z.writestr('[Content_Types].xml', f'{kopf}<Types xmlns="{paket}content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   f'<Override PartName="/xl/workbook.xml" ContentType="{ct}sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="{ct}styles+xml"/>' + ''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{ct}worksheet+xml"/>' for i in n) + '</Types>')
        z.writestr('_rels/.rels', f'{kopf}<Relationships xmlns="{paket}relationships"><Relationship Id="rId1" Type="{bez}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml', f'{kopf}<workbook xmlns="{haupt}" xmlns:r="{bez}"><sheets>' + ''.join(f'<sheet name="{escape(t[0])}" sheetId="{i}" r:id="rId{i}"/>' for i, t in enumerate(tabs, 1)) + '</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', f'{kopf}<Relationships xmlns="{paket}relationships">' + ''.join(f'<Relationship Id="rId{i}" Type="{bez}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in n) + f'<Relationship Id="rId{len(tabs) + 1}" Type="{bez}/styles" Target="styles.xml"/></Relationships>')
        z.writestr('xl/styles.xml', f'{kopf}<styleSheet xmlns="{haupt}"><numFmts count="2"><numFmt numFmtId="164" formatCode="dd\\.mm\\.yyyy\\ hh:mm"/><numFmt numFmtId="165" formatCode="#,##0.000"/></numFmts>'
                   '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
                   '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
                   '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf>' + ''.join(f'<xf numFmtId="{f}" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>' for f in (164, 4, 165)) + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        for i, t in enumerate(tabs, 1): z.writestr(f'xl/worksheets/sheet{i}.xml', blatt(t))
    return o.getvalue()
