# Arbeitsanweisung Verwendungsentscheid

Erfundene Beispiel-Arbeitsanweisung zu einer SAP-Standardfunktion.

## Voraussetzungen

Alle Pflichtmerkmale des Prüfloses sind in der Ergebniserfassung (QE51N) abgeschlossen.
Offene Kannmerkmale verhindern den Verwendungsentscheid nicht.

## Ablauf

1. Transaktion QA11 aufrufen und das Prüflos eingeben.
2. Auf dem Reiter Fehler prüfen, ob alle Fehler erfasst sind.
3. Den Code für den Verwendungsentscheid wählen, zum Beispiel Annahme oder Rückweisung.
4. Auf dem Reiter Prüflosbestand die Menge buchen: Annahme in den frei verwendbaren Bestand, Rückweisung in den Sperrbestand oder als Rücklieferung.
5. Sichern.

## Nach dem Sichern

Das Prüflos hat den Status VE. Ist die gesamte Menge gebucht, kommt der Status für die abgeschlossene Bestandsbuchung dazu.
Bleibt Menge im Qualitätsprüfbestand, die Buchung in QA12 nachholen.

## Wer entscheidet

Annahme: Prüfer der Schicht. Rückweisung: nur die Leitung Qualitätssicherung.
