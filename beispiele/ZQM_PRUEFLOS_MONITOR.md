# Programm ZQM_PRUEFLOS_MONITOR

Erfundene Beispieldokumentation eines Z-Programms.

## Zweck

Der Prüflos-Monitor zeigt alle Prüflose eines Werks, für die noch kein Verwendungsentscheid getroffen wurde.
Er ersetzt die frühere Excel-Liste der Qualitätssicherung. Aufruf über die Transaktion ZQM_MON.

## Selektion

Pflichtfeld ist das Werk. Optional lassen sich Prüfart, Material und das Alter des Prüfloses in Tagen eingrenzen.
Ohne Altersangabe zeigt das Programm Prüflose, die älter als 14 Tage sind.

## Ausgabe

Die Liste zeigt Prüflos, Material, Charge, Prüfart, Eröffnungsdatum, Alter in Tagen und den Systemstatus.
Prüflose, die älter als 30 Tage sind, erscheinen rot. Ein Doppelklick auf das Prüflos öffnet QA03.

## Berechtigung

Geprüft wird das Berechtigungsobjekt Z_QM_WERK mit der Aktivität Anzeigen. Fehlt die Berechtigung für das Werk,
erscheint die Meldung ZQM 020.

## Bekannte Probleme

Bei mehr als 50.000 Prüflosen im Werk läuft das Programm im Dialog in einen Zeitüberlauf. In diesem Fall das
Alter eingrenzen oder das Programm als Hintergrundjob einplanen. Die Variante ZQM_NACHT läuft jede Nacht um 02:00 Uhr
und legt das Ergebnis im Spool ab.

## Ansprechpartner

Fachlich: Qualitätssicherung Werk 1710. Technisch: SAP-Entwicklung, Paket ZQM.
