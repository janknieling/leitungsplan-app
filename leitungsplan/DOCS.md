# Leitungsplan

## Erster Start

Die App ist leer. Beim ersten Öffnen wählst du `daten.json` und `grundriss.json` zusammen aus, wahlweise dazu `haus-im-zeitverlauf.html` (eigenes 3D-Modell) und `leitungen.json` (Verläufe im Raum). Ein erfundenes Beispiel liegt im Repo unter `beispiel/`.

Der Zugriff geht nur über die Seitenleiste von Home Assistant, einen offenen Port gibt es nicht.

## Nummern

Der Server vergibt sie: `W` Kabel und Erdungsleiter, `TW` Trinkwasser, `AW` Abwasser, `HZ` Heizung, `LU` Lüftung. Eine Nummer kommt nie zweimal vor. „Entfernen“ setzt eine Leitung nur auf den Stand `entfernt`. Leitungsarten, Farben und Filter stehen in `www/arten.json`.

## Optionen

| Option | Bedeutung |
|---|---|
| `git_repo` | https-Adresse eines eigenen, privaten Repos für den Export. Leer: kein Git-Export |
| `git_token` | Token mit Schreibrecht nur auf den Inhalt dieses Repos (fine-grained, „Contents: Read and write“) |
| `git_branch` | Zielbranch, nie `main` oder `master` |
| `git_ordner` | Ordner im Repo |

Das Token liegt in den Optionen der App und damit auch im Backup. Deshalb das Backup verschlüsseln.

## Backup und Export

- Die Daten liegen in `/data/leitungsplan.sqlite` und damit im Home-Assistant-Backup. Die App hält dafür kurz an.
- Eine Minute nach der letzten Änderung schreibt sie alle Tabellen als CSV und die Verläufe als `leitungen.json` nach `/share/leitungsplan/`.
- Unten auf der Seite gibt es alles als ZIP.

## Abgleich

Wer die Daten zusätzlich als Dateien pflegt, darf auf beiden Seiten ändern. Verglichen wird Feld für Feld mit dem letzten gemeinsamen Stand.

- **Dateien in die App:** ganz unten auf der Seite „Mit neuen Dateien abgleichen“. Bei Widersprüchen wählst du. Ist eine Nummer doppelt vergeben, kann die Leitung aus der App eine neue bekommen. Vorher legt die App eine Kopie der Datenbank an.
- **App in die Dateien:** `python3 abgleich.py <ZIP oder Exportordner> <Ordner der CSV-Dateien>` prüft, mit `--schreiben` werden sie geändert.

Grundrisse und Verläufe ändert die App nicht, da gilt immer die Datei.

## Dateiformate

### daten.json

Die Abschnitte `orte`, `geraete`, `kreise`, `kabel`, `rohre` und `lage` sind Listen. Die Spalten stehen am Anfang von `abgleich.py`, die erste ist jeweils der Schlüssel. Fehlende Felder bleiben leer. `wege` enthält Verläufe im 2D-Plan: `kabel`, `von`, `nach` und `punkte` als `[Geschoss, x, y]`. Ohne Eintrag zeichnet die App eine gerade Verbindung.

### grundriss.json

`geschosse` steht von oben nach unten. Alle Maße in Metern, Ursprung hinten links, `y` zeigt nach vorn.

| Feld | Bedeutung |
|---|---|
| `kuerzel`, `name`, `sub`, `quelle` | Bezeichnung und Herkunft |
| `umriss` | Eckpunkte |
| `raeume`, `flaechen` | `name`, Eckpunkte `p`, Textstelle `t` |
| `waende`, `fenster` | Rechtecke `[x, y, Breite, Höhe]` |
| `linien`, `texte`, `schacht` | Linien, freie Texte, Installationsschacht als Rechteck |
| `auf` | nur bei Nebengebäuden: Ursprung auf dem Grundstück |

Das Kürzel `GS` ist das Grundstück, mit `gebaeude` und `flaechen` statt eines Umrisses. Nebengebäude mit mehreren Geschossen haben dasselbe `auf`, das unterste steht zuerst.

`plan` ist freiwillig und passt die Darstellung an:

| Feld | Bedeutung | ohne Angabe |
|---|---|---|
| `haupt` | Kürzel des Hauptverteilers | `HV` |
| `tiefe` | Haustiefe, für Verläufe aus `leitungen.json` | tiefste Kante der Umrisse |
| `schacht` | Mitte des Schachts `[x, y]` | aus dem Grundriss |
| `hof`, `hoftext`, `name` | Grundstück `[x0, y0, x1, y1]` und Texte im Gesamtbild | aus den Umrissen |
| `gesamt`, `ausschnitt`, `schild` | Bildausschnitte und Beschriftung | berechnet |
| `ueber` | Umwege für `wege` mit `ueber`, je Geschoss `{"aussen": [x, y]}` oder `{"flur": y}` | keine |
| `raeume` | je Verteiler: in welchen `geschosse` das Ziel eines Stromkreises liegt, dazu `namen` (Ziel zu Raumname), `nur` und `beginnt` | keine Markierung |
| `zuleitung_ohne`, `ohne_neu` | Kabel, die keine Zuleitung sind, und Verteiler ohne neue Stromkreise | leer |

### leitungen.json

`ebenen` und `objekte`. Ein Objekt hat `id`, `ebene`, `name`, `text`, `quelle`, `label` und `teile`, ein Teil hat `stand`, `geschoss` und Punkte `p` als `[x, d, h]`: `x` längs der Vorderwand, `d` Tiefe ab Vorderwand nach hinten, `h` Höhe. `kabel` verknüpft es mit einer Nummer. `stand` ist `belegt`, `angabe`, `plan`, `angenommen` oder `geplant`. Angenommene Stücke zeichnet der Plan gepunktet, geplante gestrichelt.

## Lizenz

CC BY-NC-SA 4.0, nicht kommerziell und Weitergabe unter gleichen Bedingungen. Text: [LICENSE](https://github.com/janknieling/leitungsplan-app/blob/master/LICENSE)
