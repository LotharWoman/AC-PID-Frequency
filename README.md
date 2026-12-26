<p align="center">
  <img src="assets/banner.png" alt="AC PID Frequency" width="720">
</p>

# AC PID Frequency

🇬🇧 [English version](README.en.md)

Home-Assistant-Integration (HACS), die einer Klimaanlage einen **vorgetäuschten externen Raumtemperatursensor** liefert und sie damit auf eine **Ziel-Frequenz (Hz)** des Kompressors einpendelt. Die eigentliche Regelung bleibt bei der Anlage – die Integration verschiebt nur deren Eingangsgröße in 0,1-K-Schritten.

Funktioniert mit jeder Anlage, deren Integration einen externen Raumsensor (Home-Assistant-Entität) akzeptiert **und** die Kompressor-Frequenz als Zahlen-Entität liefert. Bei Multisplit wird nur das Master-Innengerät (das zuerst eingeschaltete) angegeben. Erst mal nur **Heizbetrieb**.

## Highlights des intelligenten, selbstlernenden Algorithmus

* **Dynamisches 5-Säulen-System für Mindestmodulation & Abschaltschutz:**
  Liegt die Soll-Hz unterhalb der erreichbaren Mindestmodulation (oder schaltet die Anlage ab), fängt der Regler die Anlage sofort über einen gezielten Kälte-Offset ab und hält sie stabil auf dem Minimum. Weil die physikalische Mindestmodulation je nach Wetter und Sollwert variiert, prüft der Regler die Gültigkeit dynamisch über 5 Säulen:
  1. **Wetterzonen-Trennung:** Erlernte Min-Hz werden getrennt nach Außentemperaturzonen (Frost, Übergang, Mild) gespeichert.
  2. **User-Trigger:** Ändert der Nutzer die Solltemperatur oder setzt er die Soll-Hz unter das gelernte Minimum, wird das gelernte Minimum verworfen – die Anlage darf wieder testen und neu lernen. Ein neues Ziel oberhalb des Minimums (z. B. wechselnde Ziele einer PV-Logik) lässt es unberührt.
  3. **Wetter-Delta-Trigger (Standard: $\ge 5\,\text{K}$):** Ändert sich die Außentemperatur spürbar, wird die Mindestmodulation automatisch zur Re-Validierung freigegeben (in Optionen anpassbar).
  4. **Einstellbare Untergrenze je Zone:** Die Mindest-Hz je Außenzone (Standard Frost 24 / Übergang 18 / Mild 14 Hz) sind in den Optionen einstellbar und dienen als Start-, Reset- und Untergrenze. Läuft deine Anlage stabil tiefer, trage hier den gemessenen Wert ein.
  5. **Soft Probing (Standard: 240 min):** Läuft die Anlage über längere Zeit stabil auf Mindestmodulation, tastet sich der Regler behutsam 1 Hz tiefer vor, um ungenutztes Modulationspotenzial zu heben (in Optionen anpassbar).
* **Selbstlernende Reaktionszeit & Verstärkung:** Ermittelt dynamisch aus echten Sprungantworten der Anlage die Totzeit und den Hz-Sprung je 0,1 K. Ein manuelles Einstellen von Reaktionszeiten oder Regelverstärkungen entfällt.
* **Vorsteuerung bei großen Zielsprüngen:** Ändert sich die Ziel-Frequenz um mindestens 4 Hz, verschiebt der Regler den Sensorwert sofort um 60 % der aus der erlernten Verstärkung erwarteten Strecke (höchstens 1,0 K). Den Rest holt die normale Regelung in kleinen Schritten nach. Das verkürzt das Einregeln bei großen Sprüngen deutlich; bei kleinen Änderungen, laufendem Abtauen, stehendem Kompressor oder bereits kräftig anlaufendem Kompressor bleibt alles wie bisher.
* **Momentum-Erkennung (Trend-Entkopplung):** Bewegt sich der Kompressor bereits dynamisch auf das Ziel zu, wartet der Regler geduldig ab und verhindert überhastetes Nachlegen.
* **Vollständige Abtau- & Post-Defrost-Behandlung:** Erkennt Abtauzyklen (über `hvac_action` oder Sensor), hält den Sensor während der Abtauung und der anschließenden 240-sekündigen Haltephase auf Soll + 0,4 K (nie kälter als bisher, damit die Anlage nicht nach oben überschwingt) und stellt danach den **Arbeitspunkt von vor dem Abtauen** wieder her, bevor normal geregelt wird. Die Haltephase erscheint als eigener Status `post_defrost`.
* **Wetterabhängiges 2D-Arbeitspunkt-Lernen:** Lernt den nötigen Grund-Offset getrennt nach Außentemperaturzonen (Frost `< 2 °C`, Übergang `2–10 °C`, Mild `> 10 °C`) und Frequenzbereichen.
* **Thermischer Überhitzungsschutz:** Drosselt die Frequenz sanft, wenn die tatsächliche Raumtemperatur die Solltemperatur um mehr als z. B. 1,0 K überschreitet.
* **Kein Neustart bei warmem Raum:** Steht der Kompressor und der echte Raum liegt noch bei oder über Soll (plus einstellbarem Abstand), schiebt der Regler die Anlage nicht sofort wieder an, sondern sendet Soll +0,3 K (Status `restart_wait`). Erst wenn der Raum abgekühlt ist, wird angeschoben. Der Stopp wird dabei nicht als Mindestmodulation gelernt. Gilt nur mit konfiguriertem Raumsensor.
* **Echte Raumtemperatur durchreichen:** Ist der Regler aus (oder die Anlage heizt nicht), gibt der erzeugte Sensor die echte Raumtemperatur 1:1 weiter – die Anlage rechnet dann weiter mit deinem Raumthermometer statt mit ihrem oft zu warmen Deckensensor.
* **Minimale Konfiguration:** Keine Notbremse oder Dutzende verwirrende Parameter mehr – das Feintuning übernimmt der Algorithmus selbst! In den Optionen sind nur noch Totband (Standard 2 Hz), Mindest-Hz je Außenzone (24/18/14 Hz), Neustart-Abstand, Sicherheitsgrenzen sowie Wettertrigger ($\ge 5\,\text{K}$) und Soft-Probing-Intervall (240 min) konfigurierbar. Regeltakt (60 s) und Störungs-Timeout (10 min) sind fest voreingestellt.

## Installation

1. HACS → Benutzerdefinierte Repositories → dieses Repository als *Integration* hinzufügen → installieren → **Home Assistant neu starten**.
   (Manuell: Ordner `custom_components/ac_pid_frequency` nach `/config/custom_components/` kopieren und neu starten.)
2. Einstellungen → Geräte & Dienste → Integration hinzufügen → **AC PID Frequency**.
3. Auswählen:
   * **Master-Klimaanlage** (Pflicht)
   * **Kompressor-Frequenz** (Pflicht)
   * **Außentemperatur** (optional: Sensor oder Wetter-Entität)
   * **Echter Raumtemperatursensor** (optional: Überhitzungsschutz, Durchreichen bei ausgeschalteter Regelung und Neustart-Halten bei warmem Raum). Ohne ihn nutzt der Überhitzungsschutz das Attribut `current_temperature` der Klimaanlage. Meldet die Anlage dort den simulierten Wert zurück (z. B. ProtoArt), kann er eine echte Überhitzung nicht erkennen – dann bitte einen echten Raumsensor angeben.
   * **Abtau-Sensor** (optional: Binary Sensor oder Sensor)
   * **Weitere Innengeräte** (optional: nur Anzeige)
4. In der Integration der Klimaanlage den erzeugten Sensor **„Simulierte Raumtemperatur“** als externen Raumsensor eintragen.
5. Karte hinzufügen (siehe unten), **Hz-Regelung** einschalten (ist nach der Einrichtung bewusst aus).

Alles lässt sich später ändern: Integration → *Konfigurieren* → „Entitäten ändern“ bzw. „Regelparameter ändern“.

## Entitäten

| Entität | Zweck |
|---|---|
| `sensor` Simulierte Raumtemperatur | Wert für die Anlage (0,1 K). Regler aus oder Anlage heizt nicht: **echte Raumtemperatur wird durchgereicht** (Offset 0,0 K, Änderungen sofort). **Wird `unavailable`**, wenn dann der Raumsensor fehlt bzw. keiner konfiguriert ist oder wenn bei laufender Regelung Daten zu lange fehlen → die Anlage nutzt ihren eigenen Innensensor |
| `number` Ziel-Frequenz | Gewünschte Kompressor-Hz (zulässig 10 bis 120 Hz). Liegt das Ziel unter der erlernten Mindestmodulation, regelt der Regler intern auf diese; nur die Karte begrenzt die Eingabe schon nach unten. Hier schreiben eigene Automationen hinein (z. B. PV-Logik) |
| `switch` Hz-Regelung | Regler ein/aus |
| `switch` Temperatur-Automatik | Passt die Ziel-Frequenz langsam an eine Raum-Solltemperatur an (siehe unten). Nur einschaltbar, wenn die Hz-Regelung läuft und ein echter Raumsensor konfiguriert ist |
| `number` Solltemperatur (Temperatur-Automatik) | Raum-Soll der Automatik, 10 bis 26 °C in 0,5-K-Schritten. Wird **nicht** an die Klimaanlage gesendet |
| `button` Mindest-Hz zurücksetzen | Setzt nur die erlernte Mindestmodulation der Außentemperaturzonen auf die Basiswerte zurück (z. B. zum manuellen Neu-Testen) |
| `button` Gelernte Werte zurücksetzen | Setzt alle Lerntabellen (Arbeitspunkt-Offsets, Mindestmodulation, Reaktionszeit) vollständig auf Werkseinstellungen zurück |
| `sensor` Temperatur-Automatik Status | Zustand der Automatik (`off`, `collecting`, `ok`, `heat_more`, `heat_less`, `limit`, `blocked`, `no_sensor`) mit Attributen: geglättete Raumtemperatur, Trend, Prognose, nächster Schritt |
| Diagnose-Sensoren | Status (inkl. `defrost`, `post_defrost`, `restart_wait`, `overheat` und `min_mod`), Offset, gelernter Offset, Frequenzabweichung, erlernte Mindestmodulation |

Beispiel für eine eigene Automation (z. B. PV-Logik):

```yaml
action: number.set_value
target:
  entity_id: number.ac_pid_frequency_ziel_frequenz
data:
  value: "{{ 48 if is_state('input_boolean.pv_ueberschuss', 'on') else 22 }}"
```

## Temperatur-Automatik

Der Hz-Regler regelt auf eine **Frequenz**, nicht auf eine Temperatur. Die Temperatur-Automatik legt darüber einen sehr langsamen äußeren Regelkreis: Sie vergleicht die **echte Raumtemperatur** mit einer Raum-Solltemperatur und verschiebt dafür die **Ziel-Frequenz**. Der Regelkern bleibt dabei unverändert, die Automatik schreibt nur die Ziel-Frequenz (wie du es von Hand oder per Automation tun würdest).

**Voraussetzungen:** Die Hz-Regelung läuft, und in den Optionen ist ein **echter Raumtemperatursensor** eingetragen (sonst würde die Regelung ihre eigene, simulierte Temperatur messen). Wird die Hz-Regelung ausgeschaltet, endet auch die Automatik.

**Ablauf:**

* Die Raumtemperatur wird dauernd gesammelt und zu 10-Minuten-Medianen verdichtet. Aus der letzten Stunde werden Pegel und Trend robust geschätzt (Theil-Sen) und die Temperatur in 90 Minuten vorhergesagt.
* Liegt die Prognose **über Soll + 0,3 K**, sinkt die Ziel-Frequenz um 5 Hz, liegt sie **unter Soll − 0,3 K**, steigt sie um 5 Hz. Bei einer aktuellen Abweichung ab 1,5 K sind es 10 Hz.
* **Langsam und ruhig:** Eine Abweichung muss 30 Minuten durchgehend bestehen, bevor reagiert wird (offene Tür oder Fenster lösen nichts aus). Zwischen zwei Schritten liegen mindestens 45 Minuten, vor einem Schritt in Gegenrichtung 2 Stunden (entfällt bei einer aktuellen Abweichung ab 0,5 K). Nähert sich der Raum bei aktueller Steigung innerhalb von 6 Stunden von selbst dem Soll, wird nicht weiter nachgeregelt.
* **Grenzen:** Untergrenze ist die erlernte Mindestmodulation, die auch ohne Automatik gelten würde. Eine feste Obergrenze gibt es nicht (maximal 120 Hz). Ist es auch bei Mindestfrequenz zu warm, hält die Automatik (Status `limit`), die Anlage kann nicht weniger.
* **Pausen:** Bei Abtauen, Haltephase danach, Überhitzungsschutz oder fehlenden Daten ändert die Automatik nichts (Status `blocked`). Nach dem Einschalten kommt der erste Schritt frühestens nach 10 Minuten. Der Verlauf der letzten Stunde bleibt über Neustarts erhalten.
* **Ausschalten:** Die Ziel-Frequenz von vor dem Einschalten wird wiederhergestellt.

Der Zustand (an/aus, Raum-Soll, gemerkte Ziel-Frequenz, Verlauf) überlebt einen Neustart von Home Assistant. Die Raum-Solltemperatur der Automatik hat nichts mit der Solltemperatur der Klimaanlage zu tun: Letztere bleibt die Basis des Hz-Reglers.

## Durchreichen der echten Raumtemperatur

| Situation | Sensor „Simulierte Raumtemperatur“ |
|---|---|
| Regler **ein**, Anlage heizt | Regelwert (Soll − Offset) |
| Regler **aus** *oder* Anlage nicht im Heizbetrieb, Raumsensor liefert Wert | echte Raumtemperatur, auf 0,1 K gerundet; folgt jeder Änderung **sofort** |
| Regler aus / kein Heizbetrieb, Raumsensor fehlt oder nicht konfiguriert | `unavailable` → Anlage nutzt ihren eigenen Sensor |
| Regler ein, aber Soll-Temperatur/Hz fehlen > Fehler-Wartezeit | `unavailable` (Status `fault`) |

Die Diagnose-Attribute des Status-Sensors zeigen mit `passthrough: true`, wann durchgereicht wird; die Karte blendet das ebenfalls ein.

## Lovelace-Karte

Wird von der Integration mitgeliefert und automatisch geladen (kein Eintrag unter *Ressourcen* nötig). Im Dashboard „Karte hinzufügen“ → **AC PID Frequency**, oder per YAML:

```yaml
type: custom:ac-pid-frequency-card
entity: climate.mein_master_innengeraet
# name: Flur            (optional)
# show_units: false     (weitere Innengeräte ausblenden)
# controller: sensor.…_status   (nur falls die automatische Zuordnung scheitert)
```

Das Thermostat in der Karte ist bei aktiver Hz-Regelung **ausgegraut** (es wird dann nicht auf Temperatur geregelt, die Anzeige zeigt die Solltemperatur der Anlage). Unter dem Schalter „Hz-Regelung“ gibt es den Schalter **Temperatur-Automatik**: Ist er an, ist das Thermostat wieder bedienbar, stellt die Raum-Solltemperatur der Automatik (10 bis 26 °C, 0,5 K) ein und zeigt die echte Raumtemperatur; darunter stehen Status, Prognose, Trend und die Wartezeit bis zum nächsten Schritt. Die Karte sieht aus wie die Thermostat-Karte (Ziehbogen, +/-, Betriebsarten) und zeigt zusätzlich Kompressor-Ist-Hz mit Balken (Ziel = weiß), Eingabefeld mit +/- für die Ziel-Hz (nach unten automatisch auf die erlernte Mindest-Hz begrenzt), Regler-Schalter mit Status (inkl. Abtau-, Mindestmodulations- und Überhitzungsanzeige), Anzeige der erlernten Mindest-Hz mit manuellem Reset-Button sowie weitere Innengeräte. Ein Klick auf ein weiteres Innengerät öffnet dessen Klima-Dialog (Temperatur, Lüfter usw.).

## Logo / Branding

Die Logos liegen im Ordner `custom_components/ac_pid_frequency/brand/` (`icon`, `logo`, jeweils `dark_` und `@2x`). Ab **Home Assistant 2026.3** werden sie von dort automatisch genutzt – ohne Eintrag im brands-Repository. Im Repository-Root liegen `icon.png` und `logo.png` für HACS/GitHub, unter `assets/` das Banner (`banner.png`, auch als `social-preview.png` für die GitHub-Repo-Einstellungen) und die SVG-Quellen.

## Entwicklung / Tests

```bash
pip install pytest-homeassistant-custom-component home-assistant-frontend
python -m pytest
```

## Beispiel: Markdown-Karte mit Statusübersicht

`examples/markdown-card.yaml` zeigt Frequenz, Temperaturen, Sendetemperatur, Phase und gelernten Erfahrungswert als Tabellen. Nur die Entität des Status-Sensors in der ersten Template-Zeile muss angepasst werden, alles andere liest das Template aus dessen Attributen.
