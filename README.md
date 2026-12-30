# Leitungsplan für Home Assistant

App (früher Add-on) für Home Assistant: Kabel, Rohre, Stromkreise und Erdung eines Hauses mit festen Nummern, gezeichnet in den eigenen Grundrissen. Dazu Suche, QR-Etiketten, Notizen und wahlweise ein eigenes 3D-Modell. Alles läuft lokal, die Oberfläche ist auf Deutsch. Nur wer es einschaltet: Fragen zum Haus beantwortet Claude über die API von Anthropic.

**Die App enthält keine Hausdaten.** Grundrisse und Verzeichnis spielst du beim ersten Öffnen ein.

## Installieren

1. In Home Assistant den App-Store öffnen, oben rechts im Menü „Repositories“ wählen und diese Adresse eintragen:
   `https://github.com/janknieling/leitungsplan-app`
2. „Leitungsplan“ installieren, starten und „In der Seitenleiste anzeigen“ einschalten. Für Updates ohne eigenes Zutun auch „Automatisch aktualisieren“.
3. Beim ersten Öffnen `daten.json` und `grundriss.json` einspielen, einzeln oder zusammen in einem ZIP. Zum Ausprobieren liegt ein erfundenes Haus in [`beispiel/`](beispiel/).

Bedienung, Dateiformate und Optionen: [Dokumentation](leitungsplan/DOCS.md). Was sich geändert hat: [Änderungen](leitungsplan/CHANGELOG.md).

## Entwickeln

```sh
python3 -m unittest discover leitungsplan/tests
cd leitungsplan && DATEN=/tmp/lp EXPORT=/tmp/lp-export PORT=8099 NUR_INGRESS=0 python3 server.py
```

Der Server braucht nur die Python-Standardbibliothek, ab Python 3.12. Home Assistant bietet ein Update erst an, wenn `version` in `leitungsplan/config.yaml` steigt.

## Lizenz

© 2026 janknieling, [CC BY-NC-SA 4.0](LICENSE) ([Zusammenfassung auf Deutsch](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.de)):

- Nutzen, ändern und weitergeben ist für nicht kommerzielle Zwecke erlaubt, mit Nennung des Urhebers und Hinweis auf Änderungen.
- Geänderte Fassungen, die du weitergibst, müssen unter derselben Lizenz stehen.
- Meine Bitte dazu: Veröffentliche dann auch den Quellcode deiner Änderungen, zum Beispiel als Fork.

## Fremde Bestandteile

Für diese Teile gelten ihre eigenen Lizenzen:

- Schrift Barlow, SIL Open Font License 1.1 (`leitungsplan/www/fonts/LICENSE`)
- jsQR, Apache License 2.0 (`leitungsplan/www/lib/LICENSE-jsqr.txt`)
- qrcode-generator von Kazuhiko Arase, MIT-Lizenz (`leitungsplan/www/lib/LICENSE-qrcode.txt`)
