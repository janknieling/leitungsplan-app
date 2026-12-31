# Änderungen

## 0.17.0

- Eigene Seiten als Reiter: über das `+` in der Reiterleiste anlegen, umbenennen, sortieren und löschen. Eine Seite zeigt HTML-Dateien, etwa ein 3D-Modell oder einen Entwurf. Mehrere Dateien sind Fassungen, zwischen denen du umschaltest.
- Die Seiten gehen auch über das ZIP zum Einspielen, im Ordner `seiten/<Name>/`.
- Das HTML läuft abgeschottet. Es kommt weder an die Daten der App noch an Home Assistant.

## 0.16.0

- Netzwerkdosen bekommen eine zufällige Nummer wie die Leitungen, zum Beispiel `ND3T4`.
- Vorhandene Dosen benennt der Abgleich um, sobald die Dateien die neuen Nummern haben, samt Ports, Kabeln und Notizen. Suche und Etikett-Scan finden auch die frühere Nummer.
- Orte, Geräte, Stromkreise, Leitungen, Netzgeräte und Ports haben im Hintergrund eine feste ID (Spalte `schluessel`), die sich nie ändert. Heißt etwas in den Dateien anders, erkennt der Abgleich es daran und benennt es überall um, statt es zu löschen und neu anzulegen. Auch ein Tausch zweier Plätze geht.
- `abgleich.py --schluessel <Ordner>` ergänzt fehlende feste IDs in den CSV-Dateien.
- Neue Spalten am Ende: `alt` in `netzgeraete`, `schluessel` in sieben Tabellen. Dateien ohne diese Spalten gehen weiter.

## 0.15.0

- Jede Leitungsart hat ein eigenes Präfix: `ST` Strom, `NC` Netzwerk Kupfer, `NF` Glasfaser, `EL` Erdung, dazu wie bisher `TW`, `AW`, `HZ` und `LU`. Danach drei zufällig gezogene Stellen, zuerst eine Ziffer, ohne I und O, zum Beispiel `NC3T4`. Eine Nummer kommt nie zweimal vor.
- Die neuen Nummern kommen mit den Dateien. Beim Abgleich benennt die App vorhandene Leitungen überall um, samt Notizen, Stromkreisen und Wegen. Bis dahin geht es mit `W` weiter.
- Suche, Etikett-Scan und Fragen finden auch die frühere Nummer, sie steht bei der Leitung.
- `kabel.csv` und `rohre.csv` haben am Ende die neue Spalte `alt`. Dateien ohne diese Spalte gehen weiter.

## 0.14.0

- Ganz unten auf der Seite steht eine kurze Kennung des eingespielten Datenstands, zum Beispiel `7F3A-91C2`. Sie gilt für alle Dateien samt Zeitverlauf. Eigene Änderungen in der App ändern sie nicht, sie stehen daneben.
- Beim Vergleichen vor dem Abgleich siehst du die neue und die bisherige Kennung, auch ob der Stand schon eingespielt ist.
- `python3 abgleich.py --kennung <ZIP>` berechnet dieselbe Kennung aus den Dateien.
- Duplexkabel: Unter „Neu anlegen“ legst du zwei verschweißte Kupferkabel in einem Schritt an. Jedes bekommt eine eigene Nummer und den nächsten Port, auf Wunsch kommt die Doppeldose gleich dazu. Im Plan erscheinen sie als eine Leitung mit gemeinsamem Schild, Typ, Länge und Stand gelten für beide. Vorhandene Kabel lassen sich beim Bearbeiten verbinden.
- Netzwerkkabel: Auswahl zwischen Kupfer und Glasfaser, danach der Typ. Bei Glasfaser Singlemode oder Multimode, die Faserklasse und die Zahl der Fasern oder Faserpaare.
- `kabel.csv` hat am Ende die neue Spalte `duplex`. Dateien ohne diese Spalte gehen weiter.
- Die Zeile „Dateien: geschrieben am“ heißt jetzt „Export nach share/leitungsplan“, denn sie meint den Export und nicht die eingespielten Daten.

## 0.13.1

- Hausplan: Schilder und Leitungsnummern überdecken sich nicht mehr. Ist auf der Leitung kein Platz, steht die Nummer daneben und ein Strich führt zur Leitung. Findet sich auch dort keiner, entfällt die Nummer in dieser Ansicht, die gewählte Leitung behält ihre immer.
- Wer mit der Maus über eine Leitung fährt, sieht Nummer und Bezeichnung.
- Schilder decken die Namen der Geschosse nicht mehr zu.
- Zeitverlauf: Das 3D-Modell füllt genau die Höhe unter dem Kopf, ohne Spalt und ohne zweites Scrollen am Handy.

## 0.13.0

- Oberfläche überarbeitet, Bedienung und Daten bleiben gleich.
- Der Hausplan sitzt in einem Rahmen wie ein Zeichenblatt: Geschosse und Leitungsarten oben, die Legende gezeichnet darunter. Steht der Filter auf „Alles“, sind alle Leitungsarten in voller Farbe zu sehen.
- Die Einzelheiten rechts bleiben beim Blättern in langen Listen stehen.
- Listen: Kopfzeile bleibt oben stehen, die gewählte Zeile ist gelb markiert, der Stand hat ein Zeichen (voll für Bestand, gestrichelt für geplant, leer für Reserve), offene Angaben treten zurück.
- Handy: Jeder Eintrag einer Liste beginnt mit ID und Bezeichnung, Geschosse und Leitungsarten lassen sich in einer Zeile wischen.
- Ruhigere Knöpfe und Auswahlfelder, auch im dunklen Modus.

## 0.12.1

- Ein einzelnes kleines Gerät auf einem Fachboden wird nicht mehr über die ganze Rackbreite gezeichnet.

## 0.12.0

- Racks erscheinen als Frontansicht: Rahmen mit Höheneinheiten, darin Patchfelder, Switches und andere Geräte in ihrer Höhe. Belegte Ports sind direkt am Gerät farbig.
- Ein Tipp auf eine freie Höheneinheit baut auch ein schon erfasstes Gerät dort ein.
- Zubehör ohne ID wie Fachboden, Bürstenleiste oder Kabelführung lässt sich am Rack eintragen (neue Spalte `einbau` in `racks`).
- Kleine Geräte dürfen sich eine Höheneinheit teilen, zum Beispiel auf einem Fachboden.
- Neue Gerätearten: Gateway, NAS, Einplatinenrechner, Glasfasermodem, Powerline-Adapter. Geräte dieser Arten aus eingespielten Dateien ließen sich bisher nicht bearbeiten.

## 0.11.0

- Neuer Reiter „Netzwerk“: Racks mit ihren Höheneinheiten, darin Patchfelder, Switches und andere Geräte mit allen Ports. Patchfelder sind als Keystone oder fest eingebaut gekennzeichnet.
- Ein Tipp auf einen Port zeigt den ganzen Netzwerkweg, vom Switch über Patchkabel, Patchfeld und festes Kabel bis zur Dose oder zum anderen Rack. Alle beteiligten Ports werden markiert.
- Racks, Geräte und Ports lassen sich in der App anlegen und ändern, IDs vergibt sie selbst.
- Netzwerkkabel haben ein Etikett je Ende. Der Code öffnet beim Scannen in der App den Netzwerkweg.
- Neue, freiwillige Abschnitte `racks`, `netzgeraete` und `ports` in `daten.json`. Dateien ohne sie funktionieren weiter und lassen vorhandene Einträge in Ruhe.
- Behoben: Leitungen mit bekanntem Verlauf fehlten im Hausplan, wenn ein Ende keinen Platz im Plan hat.

## 0.10.1

- Beim Einspielen geht auch ein ZIP mit den Dateien. Ordner darin stören nicht.

## 0.10.0

- Neuer Reiter „Fragen“: Claude beantwortet Fragen zum Haus aus Unterlagen, Wänden und Leitungen, mit Quellen. Er erscheint erst, wenn ein API-Schlüssel eingetragen oder `wissen.json` eingespielt ist. Ohne beides bleibt alles wie bisher und lokal.
- Neue Optionen `chat_schluessel` und `chat_modell`.

## 0.9.0

- Eigenes Repo, Home Assistant holt Updates selbst.
- Alles, was nur zu einem bestimmten Haus passt, steht jetzt unter `plan` in `grundriss.json`. Ohne Angabe leitet die App es aus den Umrissen ab.
- Freie Plätze lassen sich in jedem Verteiler belegen.
- Erfundenes Beispielhaus zum Ausprobieren.
