# Energiebuch

Zählerstände zu jeder Minute nachschlagen, dazu Verbrauch, Strombilanz, Kosten und Jahresprognose. Läuft lokal und liest nur aus einer InfluxDB 2, in die Home Assistant schreibt. Ins Internet geht die App nur, wenn eine Wetterstation eingetragen ist.

**Stand:** Früh. Getestet mit InfluxDB 2.7, erfundenen Messwerten und nachgebauten Wetterdateien, noch nicht mit dem Server des Wetterdienstes.

## Warum nicht das Energie-Dashboard von Home Assistant?

Das bleibt für den täglichen Blick sinnvoll. Es zeigt aber Verbrauch, keine Zählerstände zu einem Zeitpunkt, und keine Prognose. Einzelne Zustände hält Home Assistant ab Werk nur 10 Tage, danach bleiben [Stundenwerte](https://www.home-assistant.io/docs/configuration/long-term-statistics/). Die InfluxDB behält jede Änderung, je nach Einstellung des Buckets ohne Ablauf. Auch frühere, von Hand abgelesene Stände lassen sich dort eintragen.

## Was die Seite zeigt

- **Zählerstände:** Zeitpunkt wählen, mit den Knöpfen oder dem Regler verschieben oder in den Verlauf tippen. Angezeigt wird der letzte Messwert bis zu dieser Minute.
- **Lücken:** Ein stehender Zähler sendet nichts Neues, das ist normal. Als Lücke gilt eine Pause von über 30 Minuten, nach der der Stand um mehr als `sprung` höher liegt (0,5 kWh, Wasser 0,05 m³). Dann steht dort ein geschätzter Stand mit ≈ und die Spanne, in der der wahre Wert sicher liegt. Dasselbe gilt zwischen zwei von Hand abgelesenen Ständen. Eine Lücke, die noch andauert, ist erst nach dem nächsten Messwert erkennbar. Bis dahin hilft die Spalte „Letzte Änderung davor“.
- **Verbrauch:** je Stunde, Tag, Monat und Jahr mit Vorjahr, auch über einen Zählertausch hinweg. Dazu Autarkiegrad, Eigenverbrauchsquote und, sobald Tarife eingetragen sind, Ersparnis und Vergütung durch die PV. Ersparnis = Eigenverbrauch mal Arbeitspreis des Netzbezugs, der zu der Zeit galt.
- **Prognose:** Verbrauch desselben Zeitraums im Vorjahr mal Verhältnis der letzten Monate zum Vorjahr (mindestens 90 Tage, begrenzt auf 50 bis 200 %). Ohne Vorjahr wird gleichmäßig hochgerechnet, das steht dann dabei. Mit eingetragenen Tarifen kommen Kosten und Nachzahlung oder Guthaben dazu.
- **Prognose mit Wetter:** Für die Wärmepumpe und alles, was sie enthält (Netzbezug, Gesamtverbrauch), rechnet die App mit Gradtagen. Aus den letzten drei Jahren bestimmt sie einen festen Teil je Tag und einen Teil je Gradtag. Für den Rest des Jahres gilt das mittlere Wetter der letzten zehn Jahre. Sie braucht dafür mindestens zwölf volle Monate, sonst gilt die Rechnung mit dem Vorjahr.
- **Export:** Zählerstände und Verbrauch aller Zähler je Stunde, Tag oder Monat als Excel oder CSV. Höchstens rund 400 Zeilen je Datei.

## Einrichten

Vorausgesetzt ist eine InfluxDB 2, in die Home Assistant über die Integration InfluxDB schreibt.

1. **Token anlegen:** Oberfläche der InfluxDB > Load Data > API Tokens > Generate API Token > Custom API Token, beim Bucket von Home Assistant nur **Read**.
2. In der Konfiguration der App `influx_token` eintragen und `influx_url`, `influx_org` und `influx_bucket` an deine InfluxDB anpassen.
3. App einmal starten, dann die eigenen Zähler eintragen, siehe unten, und neu starten.
4. Unter „Prognose“ die Tarife eintragen, beim Netzbezug und bei der Einspeisung. Daraus entsteht auch die PV-Ersparnis.
5. Wahlweise `wetterstation` eintragen: die Nummer einer Station des Deutschen Wetterdienstes mit Temperaturmessung, aus der [Stationsliste](https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/kl/recent/KL_Tageswerte_Beschreibung_Stationen.txt). Die App lädt dann alle sechs Stunden die öffentlichen Tageswerte dieser Station. Übertragen wird nur die Stationsnummer. Leer lassen heißt: kein Abruf.

Die Tarife liegen in `/data/tarife.json` und sind im Backup von Home Assistant enthalten.

## Eigene Zähler eintragen

Die mitgelieferte [`zaehler.json`](zaehler.json) ist ein erfundenes Beispiel. Kopiere sie in den Konfigurationsordner der App (`app_configs/…_energiebuch/zaehler.json`, in älteren Versionen `addon_configs`) und passe sie dort an. Diese Fassung hat Vorrang und bleibt bei Updates erhalten. Jeder Zähler bekommt seine `entity` aus der InfluxDB (ohne `sensor.`). Nach Änderungen die App neu starten.

| Feld | Bedeutung |
|---|---|
| `vorgaenger` | frühere Zähler an derselben Stelle, neuester zuerst |
| `ertrag` | Erzeugung oder Einspeisung, Tarif zählt als Vergütung |
| `sprung` | ab welchem Sprung eine Pause als Lücke gilt |
| `heizung` | Zähler, dessen Verbrauch mit dem Wetter steigt und der hier enthalten ist |
| `formel` | bei `berechnet`: Zähler und Faktor, z. B. Wärmepumpe = Netzbezug − Haushalt − Wallbox |

## Bekannte Grenzen

- Tageswerte des Wetterdienstes reichen bis gestern. Quelle: Deutscher Wetterdienst, CC BY 4.0.
- Einen PDF-Export gibt es nicht.
- „Wärmepumpe“ ist gerechnet und so gut wie der ungenaueste der beteiligten Zähler.
- Fällt ein Zähler auf einen kleineren Stand zurück, zeigt die App für diesen Zeitraum keinen Verbrauch.

## Tests

```sh
python3 -m unittest discover energiebuch/tests
```

Der Vergleich mit einer echten InfluxDB läuft nur mit einer leeren Testdatenbank, nie mit deiner eigenen, denn er schreibt erfundene Werte:

```sh
docker run -d --name ebinflux -p 18086:8086 -e DOCKER_INFLUXDB_INIT_MODE=setup \
  -e DOCKER_INFLUXDB_INIT_USERNAME=test -e DOCKER_INFLUXDB_INIT_PASSWORD=testtest1 \
  -e DOCKER_INFLUXDB_INIT_ORG=test -e DOCKER_INFLUXDB_INIT_BUCKET=homeassistant \
  -e DOCKER_INFLUXDB_INIT_ADMIN_TOKEN=probe influxdb:2.7-alpine
INFLUX_TEST_URL=http://127.0.0.1:18086 INFLUX_TEST_TOKEN=probe python3 -m unittest discover energiebuch/tests
```
