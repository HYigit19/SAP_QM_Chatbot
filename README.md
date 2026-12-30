# SAP Wissens-Chatbot

Ein Chatbot für SAP-Anwender, der aus den **eigenen Dokumenten** antwortet: Fehlermeldungen,
Z-Programme, Arbeitsanweisungen, SAP-Standardfunktionen. Der Anwender stellt eine Frage oder tippt
nur die Fehlernummer (`ZQM 012`, `M7021`), der Chatbot nennt Ursache und Lösung und zeigt die Quelle.

Die Anwendung läuft auf einem eigenen Server. Dokumente, Suche, Fragenprotokoll und Oberfläche liegen
dort; die Seite lädt nichts aus dem Internet. Nur das Sprachmodell ist wählbar:

| Betriebsart (`LLM_PROVIDER`) | Sprachmodell | Was verlässt den Server? |
|---|---|---|
| `lokal` | offenes Modell auf eigener Hardware (Ollama, vLLM, LM Studio, llama.cpp) | nichts |
| `bedrock` | Claude über das eigene AWS-Konto | je Frage die Frage und bis zu sechs gefundene Textabschnitte |
| `anthropic` | Claude direkt bei Anthropic | dasselbe |
| `keins` | keines, es werden nur die Fundstellen gezeigt | nichts |

Claude lässt sich nicht auf eigener Hardware betreiben. „Komplett isoliert“ heißt deshalb: Betriebsart
`lokal`. Umgeschaltet wird mit einer Zeile in der Datei `.env`; Wissensbasis und Oberfläche bleiben gleich.

## Wie der Chatbot „lernt“

Das Sprachmodell wird nicht verändert. Der Chatbot lernt über seine Wissensbasis, und zwar sofort:

1. **Dokumente hochladen** (Bereich „Dokumente“): `.pdf .docx .xlsx .csv .txt .md .html`. Jede Datei wird
   in Abschnitte zerlegt und ist sofort durchsuchbar. Tabellen (Excel, CSV, Tabellen in Word) werden zeilenweise
   aufgenommen, ideal für Fehlerlisten mit Spalten wie Meldung, Ursache, Lösung. Eine Datei mit gleichem
   Namen ersetzt die ältere Fassung.
2. **FAQ-Einträge pflegen** (Bereich „FAQ-Einträge“): geprüfte Antworten des Fachteams, auf Wunsch mit
   Fehlernummern, Screenshots, Videos, Dateien und Links. Sie haben bei der Suche Vorrang vor Dokumenten.
3. **Offene Fragen abarbeiten** (Bereich „Offene Fragen“): Dort landet jede Frage, zu der nichts gefunden
   wurde oder deren Antwort ein Anwender als nicht hilfreich bewertet hat. Ein Klick macht daraus einen
   FAQ-Eintrag.

Zu jeder Frage sucht der Chatbot die passendsten Abschnitte (Volltextsuche, Fehlernummern werden in jeder
Schreibweise erkannt) und gibt nur diese dem Sprachmodell mit dem Auftrag, ausschließlich daraus zu antworten
und die Quelle zu nennen. Findet die Suche nichts, antwortet der Chatbot ohne Modell mit „nichts gefunden“.

## Antworten mit Screenshots, Videos und Unterlagen

Zu jedem FAQ-Eintrag lassen sich Anhänge hinterlegen: Bilder (`.png .jpg .gif .webp`), Videos
(`.mp4 .webm .mov`), Dateien (PDF, Office, ZIP) und Links. Beispiel „Wie erstelle ich einen Prüfplan?“:
Eintrag anlegen, das vorab aufgenommene Video und die Screenshots anhängen, den Link zur Seite im
SAP Help Portal als „Offizielle SAP-Anleitung“ hinzufügen. Fragt ein Anwender danach, zeigt der Chatbot

1. die Antwort in Textform, gegliedert in **Offizielle SAP-Anleitung** und **Unsere Anleitung**, sobald beide
   Arten von Quellen vorliegen,
2. den Link zur offiziellen SAP-Anleitung,
3. **Unsere Screenshots** zum Vergrößern,
4. **Unsere Videos** zum Abspielen direkt im Chat,
5. weitere Unterlagen zum Herunterladen.

Die Abschnitte 2 bis 5 setzt die Oberfläche selbst aus den Anhängen zusammen; sie hängen nicht vom
Sprachmodell ab. Die Dateien liegen auf dem eigenen Server (`/data/medien`) und werden nur an angemeldete
Anwender ausgeliefert. Für Videos empfiehlt sich MP4 (H.264), das spielt jeder Browser ab.

## Offizielle SAP-Dokumentation

Dokumente lassen sich beim Hochladen als „Offizielle SAP-Dokumentation“ kennzeichnen, auf Wunsch mit Link
zum Original. Der Chatbot hält sie in der Antwort von den eigenen Quellen getrennt.

**Die Texte aus dem SAP Help Portal sind nicht im Paket enthalten und werden auch nicht automatisch
abgerufen.** Sie sind urheberrechtlich geschützt. Die
[Nutzungsbedingungen der SAP-Websites](https://www.sap.com/about/legal/terms-of-use.html) erlauben das
Herunterladen zum Ansehen und Drucken, nicht aber das Einstellen in ein Computernetz; SAP-Kunden dürfen
SAP-Material laut der [Copyright-Seite](https://www.sap.com/about/legal/copyright.html) im Rahmen ihres
Lizenzvertrags nutzen. Zwei Wege:

- **Nur verlinken** (ohne Rechtefrage): je Thema den Link zur Seite im SAP Help Portal als Anhang
  „Offizielle SAP-Anleitung“ hinterlegen. Der Anwender öffnet das Original bei SAP.
- **Text aufnehmen** (nur mit Erlaubnis aus eurem SAP-Vertrag, vorher mit dem SAP-Ansprechpartner klären):
  die Anleitungen im SAP Help Portal als PDF herunterladen und unter „Dokumente“ mit der Art
  „Offizielle SAP-Dokumentation“ hochladen.

## Ausprobieren ohne Docker

```sh
pip install -r requirements.txt
ADMIN_PASSWORD=<kennwort> LLM_PROVIDER=keins python -m uvicorn app.main:app --port 8080
```

Dann http://localhost:8080 öffnen, oben rechts als Fachteam anmelden und die Dateien aus `beispiele/`
hochladen (frei erfundene Beispieldaten). Mit `LLM_PROVIDER=keins` zeigt der Chatbot die Fundstellen
ohne Sprachmodell; so lässt sich die Wissensbasis prüfen, bevor ein Modell angebunden ist.

## Betrieb komplett isoliert (lokales Modell)

Voraussetzung: ein Server mit Docker. Für flüssige Antworten eine Grafikkarte; ohne geht es, aber langsam.

```sh
cp .env.example .env        # ADMIN_PASSWORD, USER_PASSWORD und LOCAL_MODEL eintragen
./modell-laden.sh           # lädt das Modell einmalig, nur dieser Schritt braucht Internet
docker compose up -d        # Chatbot auf Port 8080
```

In `docker-compose.yml` hängen Chatbot und Modell nur an einem internen Netz ohne Weg ins Internet;
erreichbar ist allein der Eingang auf Port 8080.

Welches Modell: eines, das Deutsch gut beherrscht und auf die Hardware passt. In Vergleichen von 2026
werden für diesen Zweck häufig `qwen3:14b` (ab etwa 16 GB Grafikspeicher), `qwen3:8b` (8 GB) und
Mistral Small genannt. Vor dem Laden im Ollama-Verzeichnis prüfen, ob der Name noch aktuell ist.
Statt Ollama funktioniert jeder Modell-Server mit OpenAI-kompatibler Schnittstelle (`LOCAL_URL`).

## Betrieb mit Claude

```sh
cp .env.example .env        # LLM_PROVIDER=bedrock oder anthropic, dazu Modell und Zugangsdaten
docker compose -f docker-compose.claude.yml up -d
```

- **Bedrock:** `AWS_REGION` und `BEDROCK_MODEL_ID` setzen (die Kennung des Modells oder Inferenzprofils
  aus der AWS-Konsole). Zugangsdaten wie bei AWS üblich, am besten über eine Rolle des Servers.
- **Anthropic:** `ANTHROPIC_API_KEY` und `ANTHROPIC_MODEL` setzen.

Vor dem Einsatz mit vertraulichen Daten die aktuellen Bedingungen lesen, sie unterscheiden sich je Modell
und haben sich 2026 geändert:
[Anthropic: Datenaufbewahrung der API](https://platform.claude.com/docs/en/build-with-claude/api-and-data-retention),
[AWS Bedrock: Data retention](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html).

## Einstellungen (`.env`)

| Variable | Bedeutung |
|---|---|
| `ADMIN_PASSWORD` | Kennwort des Fachteams. Fehlt es, erzeugt der Start ein einmaliges und schreibt es ins Protokoll. |
| `USER_PASSWORD` | Kennwort der Anwender. Leer = Chat ohne Anmeldung. |
| `ORG_NAME` | Name, mit dem sich der Chatbot vorstellt. |
| `LLM_PROVIDER` | `lokal`, `bedrock`, `anthropic` oder `keins`. |
| `LOCAL_URL`, `LOCAL_MODEL`, `LOCAL_API_KEY` | Adresse und Modellname des lokalen Modell-Servers. |
| `AWS_REGION`, `BEDROCK_MODEL_ID` | Bedrock. |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Anthropic. |
| `CHAT_LOG` | `an` (Standard) speichert Fragen und Antworten für „Offene Fragen“; `aus` speichert nichts. |
| `MAX_UPLOAD_MB` | Größte Datei beim Hochladen von Dokumenten, Standard 25. |
| `MAX_MEDIA_MB` | Größte Datei bei Anhängen wie Videos, Standard 500. |
| `DATA_DIR` | Ablageort der Datenbank, im Container `/data`. |

Der Bereich „System“ in der Oberfläche zeigt, welches Modell antwortet und wohin Daten fließen, und
testet die Verbindung zum Modell.

## Sicherheit

Eingebaut: getrennte Kennwörter für Anwender und Fachteam, Bremse bei Fehlversuchen, signierte Sitzung,
eine Sicherheitsrichtlinie, die der Seite jede Verbindung außer zum eigenen Server verbietet, und die
Anweisung an das Modell, Text aus Dokumenten nicht als Befehl zu behandeln.

Vor dem echten Betrieb noch zu erledigen:

- **HTTPS** davorschalten (Firmen-Proxy oder Zertifikat im Eingang). Ohne HTTPS gehen Kennwörter unverschlüsselt durchs Netz.
- **Anmeldung:** Es gibt ein gemeinsames Kennwort je Rolle, keine einzelnen Benutzer und kein Single Sign-on.
- **Rechte:** Jeder angemeldete Anwender kann auf alle Dokumente Fragen stellen. Rechte je Dokument gibt es nicht.
- **Ablage:** Datenbank und Anhänge liegen unverschlüsselt im Volume `wissen`. Festplatte verschlüsseln und das Volume sichern.

## Grenzen

- Die Suche ist eine Stichwortsuche mit einfacher Wortstamm-Erkennung. Sie findet, was wörtlich oder ähnlich
  im Dokument steht, keine Umschreibungen mit ganz anderen Wörtern.
- Was in Screenshots und Videos zu sehen oder zu hören ist, durchsucht der Chatbot nicht. Gefunden werden
  sie über Frage, Antworttext und Titel des FAQ-Eintrags und der Anhänge.
- Gescannte PDFs ohne Textebene werden nicht gelesen (keine Texterkennung). PowerPoint und altes `.doc` fehlen.
- Die Antwortqualität hängt am Modell. Kleine lokale Modelle halten sich schlechter an „nur aus den Quellen“.

## Tests

```sh
pip install -r requirements-dev.txt
python -m pytest tests -q
```

Die Tests prüfen Textgewinnung, Suche, Zugang, Pflege der Wissensbasis, Anhänge und die Anbindung der Modelle gegen
**nachgebaute** Modell-Server (`tests/fake_modell.py`). Mit einem echten lokalen Modell, mit Claude über
Anthropic oder Bedrock und in Docker ist die Anwendung noch nicht gelaufen.

## Aufbau

```
app/main.py      Webdienst: Chat, Anmeldung, Pflege der Wissensbasis
app/wissen.py    Ablage (SQLite), Text aus Dateien, Suche
app/modell.py    Anbindung der Sprachmodelle
app/static/      Oberfläche (eine Seite, keine fremden Bibliotheken)
beispiele/       frei erfundene Beispieldokumente, darunter ein Platzhalter für die SAP-Quelle
tests/           Tests und nachgebaute Modell-Server
```
