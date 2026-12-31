# Leitungsplan

## Erster Start

Die App ist leer. Beim ersten Öffnen wählst du `daten.json` und `grundriss.json` zusammen aus, wahlweise dazu `haus-im-zeitverlauf.html` (eigenes 3D-Modell) und `leitungen.json` (Verläufe im Raum). Ein erfundenes Beispiel liegt im Repo unter `beispiel/`.

Der Zugriff geht nur über die Seitenleiste von Home Assistant, einen offenen Port gibt es nicht.

## Nummern

Die App vergibt sie, je Leitungsart mit eigenem Präfix:

| Präfix | Leitung |
|---|---|
| `ST` | Strom, auch Steuerleitungen und PV |
| `NC` | Netzwerk Kupfer |
| `NF` | Netzwerk Glasfaser |
| `EL` | Erdung |
| `TW` | Trinkwasser |
| `AW` | Abwasser |
| `HZ` | Heizung |
| `LU` | Lüftung |

Danach folgen drei zufällig gezogene Stellen, zum Beispiel `NC3T4`: zuerst eine Ziffer von 1 bis 9, dann zwei Zeichen aus 0 bis 9 und A bis Z ohne I und O, mindestens ein Buchstabe. Die App zieht möglichst Nummern, die sich von jeder vorhandenen an zwei Stellen unterscheiden, damit ein Tippfehler nicht bei einem anderen Kabel landet. Die Suche nimmt auch Kleinbuchstaben und liest O als 0 und I als 1.

Bis 0.14 hießen Kabel `W001` und Rohre `TW001`. Dosen hießen bis 0.15 `ND001`. Zum Umstellen steht in `kabel`, `rohre` und `netzgeraete` die neue Nummer in `id` und die bisherige in der Spalte `alt`. Beim Einspielen benennt die App die Leitung oder Dose dann überall um, samt Notizen, Stromkreis, Duplexpartner, Ports und Weg. Die Suche findet weiter beide Nummern. Solange die eingespielten Kabel alle noch `W` heißen, vergibt die App auch neue Kabel mit `W`.

Kupfer lässt sich nachträglich nicht in Glasfaser ändern, weil das Präfix daran hängt. Leg das Kabel dann neu an.

Eine Nummer kommt nie zweimal vor. „Entfernen“ setzt eine Leitung nur auf den Stand `entfernt`. Leitungsarten, Farben und Filter stehen in `www/arten.json`.

Netzgeräte bekommen eine ID aus Rack und Kennbuchstabe: `NS-X01` Patchfeld, `NS-K01` Switch, Router oder Server, `NS-G01` USV. Dosen heißen `ND` mit drei zufälligen Stellen wie bei den Leitungen, zum Beispiel `ND3T4`, Geräte außerhalb eines Racks `NK001`. Ein Port ist `<Gerät>:<Port>`, zum Beispiel `NS-X01:11` oder `NS-K01:SFP1`.

## Netzwerk

Der Reiter „Netzwerk“ zeigt jedes Rack von vorn. Geräte sitzen auf ihren Höheneinheiten, belegte Ports sind farbig. Ein Tipp auf ein Gerät zeigt Einzelheiten und alle Ports groß, ein Tipp auf einen Port seinen Weg. Auf dem Telefon tippst du zuerst auf das Gerät. Auf einer freien Höheneinheit baust du ein vorhandenes Gerät ein oder legst ein neues an.

Fachböden, Bürstenleisten, Kabelführungen, Steckdosenleisten und Blenden brauchen keine ID. Sie stehen am Rack unter „Zubehör“, jeweils mit ihrer Höheneinheit davor: `3 Fachboden, 11 Bürstenleiste, 5-6 Blende`. Kleine Geräte wie NAS oder Raspberry Pi dürfen sich eine Höheneinheit teilen und stehen dann nebeneinander, auch auf einem Fachboden.

- **Festes Kabel:** liegt in der Wand und hat eine Nummer mit `NC` oder `NF`. Seine beiden Enden stehen im Kabel selbst unter „Von“ und „Nach“. Am Port trägst du die Nummer ein oder `neu`, dann vergibt die App die nächste.
- **Duplexkabel:** zwei verschweißte Kabel. Jedes hat seine eigene Nummer, seinen Port und seine Etiketten. In der Spalte `duplex` der zweiten Hälfte steht die Nummer der ersten. Der Weg steht nur bei der ersten, die zweite übernimmt ihn. Die beiden Nummern folgen nicht aufeinander, das Paar hält die Spalte `duplex` zusammen. „Entfernen“ gilt für beide.
- **Doppeldose:** eine Dose mit zwei Ports, `ND3T4:1` links und `ND3T4:2` rechts. Die erste Hälfte eines Duplexkabels kommt auf die linke Buchse.
- **Glasfaser:** `typ` ist die Faserklasse, zum Beispiel `OS2` oder `OM4`, sonst `Singlemode` oder `Multimode`. In `adern` steht die Zahl der Fasern.
- **Patchkabel:** verbindet zwei Ports direkt und hat keine Nummer. Ein Eintrag an einem Ende reicht. Ist der Port am Gerät unbekannt, genügt die Geräte-ID.
- **Weg:** wechselt an Patchfeldern und Dosen zwischen festem Kabel und Patchkabel und endet an einem aktiven Gerät.
- **Etiketten:** Jedes Kabelende bekommt eines, der Code enthält nur die Kabelnummer. „Etikett scannen“ in der App öffnet damit Kabel und Netzwerkweg. Auch Ports und Geräte haben eines. Die Kamera-App des Telefons zeigt nur die Nummer an.

## Optionen

| Option | Bedeutung |
|---|---|
| `git_repo` | https-Adresse eines eigenen, privaten Repos für den Export. Leer: kein Git-Export |
| `git_token` | Token mit Schreibrecht nur auf den Inhalt dieses Repos (fine-grained, „Contents: Read and write“) |
| `git_branch` | Zielbranch, nie `main` oder `master` |
| `git_ordner` | Ordner im Repo |
| `chat_schluessel` | API-Schlüssel von Anthropic für den Reiter „Fragen“. Leer: keine Fragen |
| `chat_modell` | Modell für die Antworten |

Token und Schlüssel liegen in den Optionen der App und damit auch im Backup. Deshalb das Backup verschlüsseln.

## Fragen

Der Reiter „Fragen“ braucht zwei Dinge: einen API-Schlüssel aus der [Claude Console](https://platform.claude.com/) in `chat_schluessel` und die Datei `wissen.json`, die du ganz unten auf der Seite einspielst. Nach dem Eintragen des Schlüssels die Seite neu laden.

- An Anthropic gehen die Frage, das laufende Gespräch und die dazu gefundenen Auszüge, sonst nichts. Abgerechnet wird nach Verbrauch, die geschätzten Kosten stehen unter jeder Antwort. Ein Ausgabenlimit setzt du in der Console.
- Claude kann in den Daten nur suchen und nichts ändern. Kabel, Rohre, Orte und Verläufe liest es aus dem aktuellen Stand der App.
- Die App prüft die Nummern in der Antwort und warnt, wenn eine nicht existiert oder nicht nachgeschlagen wurde. Ob der Inhalt stimmt, prüfst du an den Quellen.
- Das Gespräch bleibt im Browser-Tab und wird nicht gespeichert.

## Backup und Export

- Die Daten liegen in `/data/leitungsplan.sqlite` und damit im Home-Assistant-Backup. Die App hält dafür kurz an.
- Eine Minute nach der letzten Änderung schreibt sie alle Tabellen als CSV und die Verläufe als `leitungen.json` nach `/share/leitungsplan/`.
- Unten auf der Seite gibt es alles als ZIP.

## Abgleich

Wer die Daten zusätzlich als Dateien pflegt, darf auf beiden Seiten ändern. Verglichen wird Feld für Feld mit dem letzten gemeinsamen Stand.

- **Dateien in die App:** ganz unten auf der Seite „Mit neuen Dateien abgleichen“. Bei Widersprüchen wählst du. Ist eine Nummer doppelt vergeben, kann die Leitung aus der App eine neue bekommen. Vorher legt die App eine Kopie der Datenbank an.
- **App in die Dateien:** `python3 abgleich.py <ZIP oder Exportordner> <Ordner der CSV-Dateien>` prüft, mit `--schreiben` werden sie geändert.

Grundrisse und Verläufe ändert die App nicht, da gilt immer die Datei.

### Kennung des Datenstands

Ganz unten auf der Seite steht eine Kennung wie `7F3A-91C2`. Sie wird aus dem Inhalt aller eingespielten Dateien berechnet, samt Zeitverlauf und `wissen.json`. Gleiche Kennung heißt gleicher Datenstand. Ob eine andere Kennung neuer oder älter ist, sagt sie nicht.

Eigene Änderungen in der App ändern die Kennung nicht, sie stehen daneben. Daten aus einer Version vor 0.14.0 bekommen ihre Kennung beim nächsten Einspielen. Dafür müssen einmal alle Dateien dabei sein. `python3 abgleich.py --kennung <ZIP oder Ordner>` berechnet sie aus den Dateien.

## Eigene Seiten

Über das `+` rechts in der Reiterleiste legst du eigene Reiter an. Jeder zeigt eine oder mehrere HTML-Dateien. Mehrere Dateien sind Fassungen derselben Seite: Die App zeigt zuerst `index.html`, sonst die letzte nach Namen (`stand-10` kommt nach `stand-9`). Oben wählst du eine andere. Eine Datei mit demselben Namen ersetzt die bisherige.

- **Im ZIP zum Einspielen:** Ordner `seiten/<Name>/` mit den HTML-Dateien. Gibt es die Seite schon, kommen die Dateien dazu, ältere bleiben. Der Ordnername bleibt der Schlüssel, auch wenn du den Reiter in der App umbenennst.
- **Anforderungen:** Jede Datei muss allein lauffähig sein, also Bilder, Schriften und Skripte enthalten, und darf rund 20 MB groß sein. Links auf andere Fassungen im selben Ordner funktionieren, auch in einem `iframe` der Seite. Andere Links öffnen einen neuen Tab.
- **Abschottung:** Das HTML läuft in einem Rahmen mit eigener Herkunft (`sandbox`). Es kann die App, Home Assistant und deine Anmeldung nicht lesen. Es kann deshalb auch nichts im Browser speichern und außer den Fassungen derselben Seite nichts aus der App nachladen.
- **Sicherung:** Die Dateien liegen bei den Daten der App und sind in deren Backup enthalten. Im Export und in der Kennung des Datenstands stehen sie nicht.

## Dateiformate

### daten.json

Die Abschnitte `orte`, `geraete`, `kreise`, `kabel`, `rohre` und `lage` sind Listen. Die Spalten stehen am Anfang von `abgleich.py`, die erste ist jeweils die sichtbare ID. Fehlende Felder bleiben leer. `wege` enthält Verläufe im 2D-Plan: `kabel`, `von`, `nach` und `punkte` als `[Geschoss, x, y]`. Ohne Eintrag zeichnet die App eine gerade Verbindung.

### Feste ID im Hintergrund

Die letzte Spalte `schluessel` ist die feste ID eines Eintrags, acht zufällige Zeichen wie `k7m2x9qa`. Angezeigt wird sie nicht. Es gibt sie in `orte`, `geraete`, `kreise`, `kabel`, `rohre`, `netzgeraete` und `ports`. `racks` und `lage` gehören zu ihrem Ort.

- Verweise wie `kreise.kabel` oder `kabel.von` nennen weiter die sichtbare ID, damit die Dateien lesbar bleiben.
- Steht in den Dateien bei gleichem `schluessel` eine andere sichtbare ID, benennt der Abgleich den Eintrag in der App um, samt Verweisen, Ports und Notizen. In den Dateien selbst müssen auch die Verweise angepasst sein.
- Fehlt der Schlüssel, vergibt ihn die App. Bei zwei verschiedenen gilt der aus der Datei. In CSV-Dateien ergänzt ihn `python3 abgleich.py --schluessel <Ordner>`.
- Beim Kopieren einer Zeile die Spalte leeren. Doppelte Schlüssel lehnt die App ab.

Freiwillig sind `racks`, `netzgeraete` und `ports`. Fehlt einer davon, bleibt er in der App, wie er ist. `einbau` ist das Zubehör eines Racks, `he` bei Geräten die unterste belegte Höheneinheit, `ports` eine Liste wie `24` oder `8, SFP1, SFP2`. In `ports` stehen nur Ports, zu denen es etwas zu sagen gibt. `patch` ist der Port oder das Gerät am Patchkabel, `ziel` freier Text, `status` ist `belegt`, `reserviert`, `frei` oder leer.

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

### wissen.json

`art` ist `haus-chat`, `version` ist `1`. Beim Einspielen ersetzt die Datei das vorige Wissen ganz.

| Abschnitt | Inhalt |
|---|---|
| `haus` | `anweisung` (Beschreibung des Hauses für das Modell). Freiwillig: `geschosse` je Kürzel mit `namen`, `hoehe` `[von, bis]` und `leitung` (angenommene Höhe der Linien aus dem 2D-Plan), `aussen`, `orte`, `hoehe_bezug`, `genauigkeit`, `ueberholte_ebenen`, `schwaerzen` (Paare aus Suchmuster und Ersatz, etwa für Namen) |
| `dokumente` | Unterlagen mit `id`, `datum`, `art`, `gebaeude`, `inhalt`, `hinweise` |
| `abschnitte` | Texte dazu: `dok`, `titel`, `textart`, `inhalt`, `text` |
| `bauteile` | Teile aus der Statik, `dokument` nennt die Unterlage |
| `waende` | `id`, `geschoss`, `name`, `raum_a`, `raum_b`, `dicke`, `baustoff`, `tragend`, `stand`, `beleg`, `hinweis` und die Lage `x0`, `x1`, `d0`, `d1`, `h0`, `h1` wie in `leitungen.json` |

Alle Spalten stehen am Anfang von `chat.py`.

## Lizenz

CC BY-NC-SA 4.0, nicht kommerziell und Weitergabe unter gleichen Bedingungen. Text: [LICENSE](https://github.com/janknieling/leitungsplan-app/blob/master/LICENSE)
