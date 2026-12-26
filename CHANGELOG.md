# Changelog

## 3.0.2

### Geändert
* **Temperatur-Automatik:** Die Raum-Solltemperatur ist jetzt in **0,5-K-Schritten** einstellbar (10 bis 26 °C, vorher 1 K). Die Zahl-Entität, die Karte (+/−, Ziehbogen) und der gespeicherte Wert rasten auf 0,5 K ein; ein früher gespeicherter ganzzahliger Wert bleibt gültig.

### Tests
* Neuer Test fürs Einrasten auf 0,5 K und auf den Bereich; Home-Assistant-Tests für die Zahl und den Neustart angepasst.

### Intern
* Version in `manifest.json` und Karte auf 3.0.2.

## 3.0.1

Auswertung des ersten Tags mit der Temperatur-Automatik (30 h, Soll 18 °C: Mittel 17,94 °C, 96 % im Band ±0,5 K, Hz-Regler unverändert sauber) und von 6 Abtauzyklen mit dem warmen Sensor (+0,4 K).

### Geändert
* **Abtauen:** Nach der Haltephase wird der **Arbeitspunkt von vor dem Abtauen** wiederhergestellt (`State.pre_defrost_output`), statt den warmen Abtauwert (Soll + 0,4 K) in 0,3-K-Schritten abzubauen. In allen 6 Zyklen lag der Arbeitspunkt vor dem Abtauen und 40 min danach bei 17,3 bis 17,7 °C, der Regler fuhr dazwischen aber bis auf 17,0 bis 17,1 °C herunter. Das führte zu Unterschwingen der Frequenz (20 bis 40 Hz) und später zu Überschwingen (+6 bis +12 Hz über Ziel). Die Wiederherstellung gilt wie ein Schritt (Reaktion der Anlage wird abgewartet, nicht in die Lernwerte eingerechnet). Beginnt während der Haltephase eine neue Abtauung, bleibt der ursprüngliche Arbeitspunkt erhalten. Beim Ausschalten oder Pausieren mitten in der Abtauung wird er ebenfalls wiederhergestellt. Haltedauer (240 s) und warmer Abtauwert bleiben unverändert.
* **Temperatur-Automatik:** Die Wechselsperre von 2 Stunden vor einem Schritt in Gegenrichtung entfällt, wenn der Raum aktuell (Median der letzten 20 min) mindestens 0,5 K auf der Gegenseite liegt. Dann gilt nur noch das Intervall von 45 min. Am 19.12. hätte das die Anhebung nach einem plötzlichen Temperaturabfall um 1 Stunde vorgezogen (10:11 statt 11:11). Im Hausmodell bleibt die Regelgüte im Dauerbetrieb unverändert.

### Tests
* 5 neue Tests für den Arbeitspunkt nach dem Abtauen, die Wechselsperre wurde in 2 Tests aufgeteilt (kleine Abweichung: Sperre gilt, große: entfällt).
* Der Verlauf des 18.12. 09:35 bis 19.12. 11:30 wurde mit den echten Raumdaten durch das Rechenmodul der Automatik gespielt: Die 14 Schritte des Moduls fallen auf ±5 min mit den tatsächlichen zusammen.

### Intern
* Version in `manifest.json` und Karte auf 3.0.1.

## 3.0.0

Größere Erweiterung: eine **Temperatur-Automatik** über dem unveränderten Hz-Regler. Gelernte Werte bleiben beim Update erhalten.

### Neu
* **Temperatur-Automatik:** Neuer Schalter „Temperatur-Automatik“ (nur einschaltbar, wenn die Hz-Regelung läuft und ein echter Raumsensor konfiguriert ist) und neue Zahl „Solltemperatur (Temperatur-Automatik)“ (10 bis 26 °C, 1 K). Die Solltemperatur wird nicht an die Klimaanlage gesendet. Die Automatik ändert die Ziel-Frequenz sehr langsam, bis die Raumtemperatur passt:
  * Verlauf der letzten Stunde in 10-Minuten-Medianen, robuste Schätzung (Theil-Sen) von Pegel und Trend, Prognose in 90 min.
  * Prognose über Soll + 0,3 K: −5 Hz, unter Soll − 0,3 K: +5 Hz, bei ≥ 1,5 K Abweichung 10 Hz.
  * Eine Abweichung muss 30 min durchgehend bestehen (Tür/Fenster lösen nichts aus), mindestens 45 min zwischen Schritten, 2 h vor einem Schritt in Gegenrichtung, keine weitere Regelung wenn der Raum in 6 h von selbst das Soll erreicht.
  * Untergrenze: erlernte Mindestmodulation wie ohne Automatik, keine feste Obergrenze. Pause bei Abtauen, Haltephase, Überhitzung, fehlenden Daten.
  * Beim Ausschalten wird die Ziel-Frequenz von vor dem Einschalten wiederhergestellt. Ausschalten der Hz-Regelung beendet die Automatik.
  * Zustand, Raum-Soll, gemerkte Ziel-Frequenz und der Verlauf überleben Neustarts.
  * Neuer Diagnose-Sensor „Temperatur-Automatik Status“ (`off`, `collecting`, `ok`, `heat_more`, `heat_less`, `limit`, `blocked`, `no_sensor`) mit Attributen Raumtemperatur, Trend, Prognose, nächster Schritt.
* **Karte:** Das Thermostat ist bei aktiver Hz-Regelung ausgegraut (Anzeige der Anlagen-Solltemperatur). Unter „Hz-Regelung“ gibt es den Schalter „Temperatur-Automatik“. Ist er an, ist das Thermostat bedienbar (Raum-Soll, 10 bis 26 °C, 1 K) und zeigt die echte Raumtemperatur. Darunter stehen Status, Prognose, Trend und Wartezeit.

### Geändert
* **Abtauen:** Während der Abtauung und der Haltephase danach wird der simulierte Sensor auf Soll + 0,4 K gehalten (`DEFROST_WARM_OFFSET_K` in `regelung.py`, nie kälter als der bisherige Wert), damit die Anlage nach dem Abtauen nicht nach oben überschwingt. Danach regelt der Regler vom warmen Wert aus normal weiter. Das ist die einzige Änderung am Regelkern.

### Hinweise zum Update
* Für die Temperatur-Automatik in den Optionen den **echten Raumtemperatursensor** eintragen (z. B. `sensor.climacontrol_proart_srk35_sensor_temperatur`). Ohne ihn lässt sich der Schalter nicht einschalten.
* Die Raum-Solltemperatur der Automatik ist unabhängig von der Solltemperatur der Klimaanlage. Die Anlagen-Solltemperatur bleibt die Basis des Hz-Reglers.

### Tests
* Neu: `tests/test_raumregelung.py` (20 Tests des Rechenmoduls) und 8 Home-Assistant-Tests für Schalter, Zahl, Neustart und Verdrahtung. Abtau-Tests an das neue Verhalten angepasst, das Anlagenmodell in `test_deckel.py` hat einen einstellbaren Thermo-Aus-Abstand.

### Intern
* Neues Modul `raumregelung.py` (ohne Home Assistant), neue Entitäten in `switch.py`, `number.py`, `sensor.py`, Übersetzungen de/en, Version in `manifest.json` und Karte auf 3.0.0.

## 2.5.1

### Behoben
* **Falsch gelernte Mindestmodulation (z. B. 120 Hz):** Die Stagnations-Erkennung hielt eine hohe Frequenz fälschlich für die Mindestmodulation, wenn der Kompressor nicht auf den Sensor reagierte. Das passiert z. B. beim Start des Reglers, während ein anderes Innengerät die Frequenz hochhält. Der Regler hielt danach das „Minimum" von 119,7 Hz und fuhr rund eine Stunde mit Volllast. Zwei Ursachen sind behoben:
  * Es wird nur noch gelernt, wenn die Frequenz höchstens `min(60 Hz, effektives Ziel + 10 Hz)` beträgt. Läuft der Kompressor weit darüber (Anlauf, Abtauung, anderes Innengerät), ist das keine Mindestmodulation.
  * Die Stagnation zählt echte Zeit (mindestens 180 s bzw. 2 × Reaktionszeit) statt Takte. Ereignisgetriebene Zusatztakte (z. B. beim Einschalten des Klimageräts) zählten vorher wie volle Minutentakte, sodass die Anlage nach 72 s statt nach 3 Minuten als „stagniert" galt, noch bevor sie auf den Sensor reagieren konnte.
* Die Stagnationszeit wird bei Pause, Aus und Störung zurückgesetzt (`State.reset_observation()`).

### Tests
* 4 neue Tests (Nachstellung des Vorfalls, echte Zeit statt Takte, Regelbetrieb lernt weiterhin nach 3 Minutentakten, Reset der Stagnationszeit).

### Intern
* `step()` nimmt optional `dt_s` (echte Zeit seit dem letzten Schritt) entgegen. Der Controller liefert sie aus der Monotonuhr (begrenzt auf 5 Takte, nach Pause/Start 0).
* Version in `manifest.json` und in der Karte auf 2.5.1.

## 2.5.0

Änderungen gegenüber 2.4.5. Gelernte Werte bleiben beim Update erhalten, es gibt keine neuen Optionen.

### Neu
* **Vorsteuerung bei großen Zielsprüngen:** Ändert sich die Ziel-Frequenz um mindestens 4 Hz, verschiebt der Regler den Sensorwert sofort um 60 % der aus der erlernten Verstärkung erwarteten Strecke (höchstens 1,0 K). Den Rest holt die normale Regelung in kleinen Schritten nach. Das verkürzt das Einregeln bei großen Sprüngen (im Anlagenmodell etwa um 1 bis 6 Minuten).
  * Greift nicht bei Abweichungen unter 4 Hz, bei Abtauung und Nach-Abtau-Phase, bei stehendem Kompressor, beim Erststart ohne Ausgabewert und wenn der Kompressor bereits kräftig in Zielrichtung läuft.
  * Liegt das Ziel unter der Mindestmodulation, wird nie wärmer als der sichere Halte-Offset gestellt.
  * Der Sprung wird nicht als Einzelschritt in die gelernte Verstärkung eingerechnet.
  * Stellgrößen im Code (`regelung.py`): `FF_GAIN` (0,6), `FF_MAX_K` (1,0), `FF_MIN_JUMP_HZ` (4,0).

### Geändert
* **Gelernte Mindest-Hz bei Zieländerung:** Das Minimum wird nur noch verworfen, wenn das neue Ziel *unter* dem gelernten Minimum liegt. Ein Ziel darüber (z. B. wechselnde Ziele einer PV-Logik) lässt es unberührt, die Anlage wird nicht mehr bei jedem Wechsel zum erneuten Austesten freigegeben. Eine Änderung der Solltemperatur setzt es wie bisher zurück.

### Behoben
* **Alte Schrittbeobachtung nach Pause, Aus oder Störung:** Beim Ausschalten (oder wenn die Anlage nicht heizt, oder nach Ablauf des Störungs-Timeouts) blieb die Beobachtung des letzten Schritts stehen. Nach dem Wiedereinschalten wurde dann die Frequenzänderung durch das Wiederanlaufen als Reaktion auf diesen alten Schritt gewertet und die gelernte Verstärkung falsch gelernt (Beispiel: 15 → ca. 43 Hz/K). Jetzt werden Beobachtung, Trend, Frequenzhistorie, Abtau-Merker und letzte Betriebsfrequenz zurückgesetzt (`State.reset_observation()`). Gelernte Werte und die letzte Ausgabe bleiben erhalten.

### Dokumentation
* README (de/en): Die Ziel-Frequenz-Entität nimmt 10 bis 120 Hz an, nur die Karte begrenzt nach unten; unterhalb der Mindestmodulation regelt der Regler intern auf diese.
* README (de/en): Der Überhitzungsschutz nutzt ohne echten Raumsensor `current_temperature` der Klimaanlage. Meldet sie den simulierten Wert zurück (z. B. ProtoArt), kann er eine echte Überhitzung nicht erkennen. Der Raumsensor wird außerdem für das Neustart-Halten genannt.
* README (de/en): Regeltakt (60 s) und Störungs-Timeout (10 min) sind fest voreingestellt.
* Docstring `regelung.py`: 5 statt 4 Säulen, passend zur README.

### Tests
* 14 neue Tests im Regelkern (Vorsteuerung, Mindest-Hz-Regel, Reset der Beobachtung), 1 neuer Home-Assistant-Test (Pause verwirft Schrittbeobachtung).
* Ein bestehender Test (`test_probing_and_reset_respect_configured_zone_floor`) wurde an die neue Mindest-Hz-Regel angepasst.

### Intern
* Version in `manifest.json` und in der Karte (`ac-pid-frequency-card.js`) auf 2.5.0.
