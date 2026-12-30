"""Tests: python -m pytest tests -q"""
import io
import json
import re
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake_modell  # noqa: E402
from app.main import Settings, create_app  # noqa: E402
from app.modell import ModelConfig  # noqa: E402
from app.wissen import MAX_CHUNK, Store, extract_text, find_codes, split_chunks  # noqa: E402

BEISPIELE = Path(__file__).resolve().parent.parent / "beispiele"


@pytest.fixture(scope="session")
def fake():
    server = fake_modell.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def make(tmp_path, **kw):
    model = kw.pop("model", ModelConfig(provider="keins"))
    cfg = Settings(data_dir=str(tmp_path), admin_password="admin-geheim", model=model, **kw)
    return TestClient(create_app(cfg))


def admin(client):
    assert client.post("/api/login", json={"password": "admin-geheim"}).status_code == 200
    return client


def load_examples(client):
    files = [("files", (p.name, p.read_bytes())) for p in sorted(BEISPIELE.iterdir()) if p.is_file() and p.name != "LIESMICH.md"]
    rows = client.post("/api/admin/docs", files=files, data={"category": "Beispiel"}).json()
    assert [r["status"] for r in rows] == ["neu"] * 3, rows


def ask(client, question, history=None):
    response = client.post("/api/chat", json={"question": question, "session": "t", "history": history or []})
    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.splitlines() if line]
    text = ""
    for event in events:
        if event["type"] == "text":
            text += event["t"]
        elif event["type"] == "replace":
            text = event["t"]
    last = [e for e in events if e["type"] == "sources"][-1]
    return {"text": text, "sources": last["sources"], "media": last["media"], "done": events[-1],
            "notice": next((e["t"] for e in events if e["type"] == "notice"), None)}


# ---------------------------------------------------------------- Bausteine

def test_fehlernummern_erkennen():
    assert find_codes("Meldung M7 021, ZQM012 und 06-010 sowie qv-151") == ["M7021", "ZQM012", "06010", "QV151"]
    assert find_codes("Werk 1710, Transaktion QA32, Jahr 2026, Menge 12345") == []


def test_abschnitte_bleiben_klein_und_kennen_ihre_ueberschrift():
    text = "# Handbuch\n\n## Kapitel A\n\n" + ("Ein langer Satz über Prüflose. " * 200) + "\n\n## Kapitel B\n\nKurz."
    chunks = split_chunks(text)
    assert all(len(body) <= MAX_CHUNK for _, body in chunks)
    assert chunks[0][0] == "Handbuch › Kapitel A" and chunks[-1] == ("Handbuch › Kapitel B", "Kurz.")


def test_dateitypen_lesen():
    import docx
    import openpyxl
    from reportlab.pdfgen import canvas
    document = docx.Document()
    document.add_heading("Freigabe", level=1)
    document.add_paragraph("Der Prüfplan wird in QP02 freigegeben.")
    table = document.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Meldung", "Lösung"
    table.rows[1].cells[0].text, table.rows[1].cells[1].text = "ZQM 030", "Plan freigeben"
    buffer = io.BytesIO()
    document.save(buffer)
    text = extract_text("a.docx", buffer.getvalue())
    assert "# Freigabe" in text and "Meldung: ZQM 030 | Lösung: Plan freigeben" in text

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Fehler"
    sheet.append(["Nummer", "Text"])
    sheet.append(["ZQM 031", "Stichprobe fehlt"])
    buffer = io.BytesIO()
    book.save(buffer)
    assert "Nummer: ZQM 031 | Text: Stichprobe fehlt" in extract_text("a.xlsx", buffer.getvalue())

    buffer = io.BytesIO()
    page = canvas.Canvas(buffer)
    page.drawString(72, 720, "Meldung ZQM 032 bedeutet: Charge gesperrt.")
    page.save()
    assert "ZQM 032" in extract_text("a.pdf", buffer.getvalue())

    assert "Zeile eins" in extract_text("a.html", b"<h1>Titel</h1><script>x()</script><p>Zeile eins</p>")
    assert "x()" not in extract_text("a.html", b"<h1>Titel</h1><script>x()</script><p>Zeile eins</p>")
    with pytest.raises(ValueError):
        extract_text("a.exe", b"MZ")


def test_suche(tmp_path):
    store = Store(str(tmp_path / "w.db"))
    for path in BEISPIELE.iterdir():
        if path.is_file() and path.name != "LIESMICH.md":
            store.add_document(path.name, path.read_bytes())
    top = lambda q: (store.search(q) or [{"heading": None}])[0]["heading"]
    assert "ZQM Fehlermeldungen" in top("zqm012")
    assert "ZQM Fehlermeldungen" in top("Kein Prüfplan gefunden")
    assert "Berechtigung" in top("Welche Berechtigung prüft der Monitor?")
    assert "Bekannte Probleme" in top("Zeitueberlauf im Pruefloss-Monitor".replace("ss", "s"))   # ue statt ü
    assert "Wer entscheidet" in top("Wer darf eine Rückweisung entscheiden?")
    assert store.search("Wie wird das Wetter morgen?") == []
    assert store.search("Warum bekomme ich diese Fehlermeldung?") == []
    faq = store.save_faq("Was tun bei ZQM 012?", "Plan zuordnen und Stichprobe berechnen.", "ZQM 012")
    assert store.search("ZQM-012")[0]["faq_id"] == faq              # gepflegte Antwort hat Vorrang
    store.delete_faq(faq)
    assert store.search("ZQM 012")[0]["faq_id"] is None


# ---------------------------------------------------------------- Webdienst

def test_zugang(tmp_path):
    client = make(tmp_path, user_password="anwender-geheim")
    assert client.get("/api/me").json()["role"] is None
    assert client.post("/api/chat", json={"question": "ZQM 012"}).status_code == 401
    assert client.post("/api/login", json={"password": "falsch"}).status_code == 401
    assert client.post("/api/login", json={"password": "anwender-geheim"}).json() == {"role": "user"}
    assert client.post("/api/chat", json={"question": "ZQM 012"}).status_code == 200
    assert client.get("/api/admin/docs").status_code == 403
    assert client.post("/api/admin/docs", files=[("files", ("a.txt", b"x"))]).status_code == 403
    client.cookies.set("sapchat", "admin.9999999999.gefaelscht")
    assert client.get("/api/admin/docs").status_code == 403
    client.cookies.clear()                      # das gefälschte Cookie wieder entfernen
    admin(client)
    assert client.get("/api/admin/docs").status_code == 200
    client.post("/api/logout")
    assert client.get("/api/admin/docs").status_code == 403


def test_fehlversuche_werden_gebremst(tmp_path):
    client = make(tmp_path)
    codes = [client.post("/api/login", json={"password": f"x{i}"}).status_code for i in range(10)]
    assert codes[:8] == [401] * 8 and codes[8:] == [429, 429]


def test_seite_laedt_nichts_von_aussen(tmp_path):
    client = make(tmp_path)
    page = client.get("/")
    assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]
    for name in ("index.html", "app.js", "app.css"):
        source = client.get(f"/static/{name}").text          # keine fremden Skripte, Schriften, Bilder oder Aufrufe
        for pattern in (r"(?:src|href)\s*=\s*.https?:", r"url\(\s*.?https?:", r"fetch\(\s*.https?:",
                        r"@import", r"\bimport\s", r"<iframe", r"XMLHttpRequest", r"WebSocket", r"sendBeacon"):
            assert not re.search(pattern, source), (name, pattern)


def test_dokumente_pflegen(tmp_path):
    client = admin(make(tmp_path))
    load_examples(client)
    assert len(client.get("/api/admin/docs").json()) == 3
    again = client.post("/api/admin/docs", files=[("files", ("ZQM_PRUEFLOS_MONITOR.md", (BEISPIELE / "ZQM_PRUEFLOS_MONITOR.md").read_bytes()))]).json()
    assert again[0]["status"] == "unverändert"
    new = client.post("/api/admin/docs", files=[("files", ("ZQM_PRUEFLOS_MONITOR.md", "# Neu\n\nDer Monitor heißt jetzt Prüfcockpit.".encode()))]).json()
    assert new[0]["status"] == "ersetzt" and len(client.get("/api/admin/docs").json()) == 3
    assert "Prüfcockpit" in ask(client, "Monitor Prüfcockpit")["text"]
    assert ask(client, "Zeitüberlauf Hintergrundjob")["done"]["found"] is False      # alte Fassung ist weg
    bad = client.post("/api/admin/docs", files=[("files", ("a.exe", b"MZ")), ("files", ("leer.txt", b"  "))]).json()
    assert [r["status"] for r in bad] == ["fehler", "fehler"]
    doc_id = client.get("/api/admin/docs").json()[0]["id"]
    assert client.delete(f"/api/admin/docs/{doc_id}").json() == {"ok": True}
    assert client.delete(f"/api/admin/docs/{doc_id}").status_code == 404


def test_lernen_ueber_offene_fragen(tmp_path):
    client = admin(make(tmp_path))
    load_examples(client)
    miss = ask(client, "Was bedeutet ZQM 099?")
    assert miss["done"]["found"] is False and "nichts gefunden" in miss["text"] and miss["sources"] == []
    hit = ask(client, "ZQM 013")
    assert hit["done"]["found"] and "QE51N" in hit["text"]
    assert client.post("/api/feedback", json={"id": hit["done"]["id"], "rating": -1, "note": "zu knapp"}).status_code == 200
    gaps = client.get("/api/admin/gaps").json()
    assert {g["question"] for g in gaps} == {"Was bedeutet ZQM 099?", "ZQM 013"}
    assert client.get("/api/admin/status").json()["counts"]["open_gaps"] == 2
    gap = next(g for g in gaps if not g["found"])
    client.post("/api/admin/faq", json={"question": "Was bedeutet ZQM 099?", "codes": "ZQM 099", "from_message": gap["id"],
                                        "answer": "Die Charge ist gesperrt. Bitte die Qualitätssicherung anrufen."})
    assert len(client.get("/api/admin/gaps").json()) == 1
    learned = ask(client, "zqm099")
    assert "Charge ist gesperrt" in learned["text"] and learned["sources"][0]["kind"] == "faq"
    faq_id = client.get("/api/admin/faq").json()[0]["id"]
    client.put(f"/api/admin/faq/{faq_id}", json={"question": "Was bedeutet ZQM 099?", "codes": "ZQM 099",
                                                 "answer": "Die Charge ist gesperrt. Bitte ein Ticket anlegen."})
    assert "Ticket" in ask(client, "ZQM 099")["text"]
    assert "Ticket" in client.get(f"/api/source/{ask(client, 'ZQM 099')['sources'][0]['id']}").json()["text"]
    assert client.delete("/api/admin/fragen").json()["deleted"] >= 4


def test_ohne_protokoll_wird_nichts_gespeichert(tmp_path):
    client = admin(make(tmp_path, chat_log=False))
    load_examples(client)
    result = ask(client, "ZQM 012")
    assert result["done"]["id"] is None and "vorgemerkt" not in ask(client, "ZQM 099")["text"]
    assert client.get("/api/admin/status").json()["counts"]["questions"] == 0
    assert client.post("/api/feedback", json={"id": 1, "rating": 1}).status_code == 409


# ---------------------------------------------------------------- Anhänge und offizielle SAP-Dokumentation

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63f8ffffff7f0009fb03fd2a86e38a0000000049454e44ae426082")   # 1 x 1 Pixel
SAP_DOC = BEISPIELE / "sap_offiziell" / "Platzhalter_Pruefplan_anlegen.md"


def pruefplan_thema(client):
    faq_id = client.post("/api/admin/faq", json={
        "question": "Wie erstelle ich einen Prüfplan?",
        "answer": "Bei uns immer mit Vorlage: Plangruppe ZVORLAGE kopieren, Stichprobenverfahren SP01 verwenden."}).json()["id"]
    rows = client.post(f"/api/admin/faq/{faq_id}/medien", files=[
        ("files", ("Pruefplan_Schritt_1.png", PNG)), ("files", ("Pruefplan_anlegen.mp4", b"\x00" * 5000)),
        ("files", ("Checkliste.pdf", b"%PDF-1.4 test")), ("files", ("boese.svg", b"<svg onload='x()'/>")),
        ("files", ("leer.png", b""))]).json()
    assert [r["status"] for r in rows] == ["neu", "neu", "neu", "fehler", "fehler"]
    assert client.post(f"/api/admin/faq/{faq_id}/links", json={
        "title": "SAP Help: Prüfplan anlegen", "url": "https://help.sap.com/beispiel", "official": True}).status_code == 200
    return faq_id


def test_anhaenge(tmp_path):
    client = admin(make(tmp_path))
    faq_id = pruefplan_thema(client)
    for bad in ("javascript:alert(1)", "ftp://x.y/z", "https://a b"):
        assert client.post(f"/api/admin/faq/{faq_id}/links", json={"title": "Böse", "url": bad}).status_code == 422
    assert client.post("/api/admin/faq/999/links", json={"title": "Titel", "url": "https://x.example"}).status_code == 404
    assert client.post("/api/admin/faq/999/medien", files=[("files", ("a.png", PNG))]).status_code == 404
    assert len(list((tmp_path / "medien").iterdir())) == 3            # nichts bleibt von abgelehnten Dateien liegen

    result = ask(client, "Wie lege ich einen Prüfplan an?")
    kinds = {m["kind"]: m for m in result["media"]}
    assert set(kinds) == {"bild", "video", "datei", "sap"} and kinds["sap"]["href"] == "https://help.sap.com/beispiel"
    assert "Vorlage" in result["text"]
    assert ask(client, "Video Schritt Checkliste")["media"]            # Titel der Anhänge sind auffindbar

    image = client.get(kinds["bild"]["href"].replace("api/", "/api/"))
    assert image.content == PNG and image.headers["content-type"] == "image/png"
    assert image.headers["content-disposition"].startswith("inline") and image.headers["x-content-type-options"] == "nosniff"
    part = client.get(f"/api/media/{kinds['video']['id']}", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and len(part.content) == 100        # Vorspulen im Video
    assert client.get(f"/api/media/{kinds['datei']['id']}").headers["content-disposition"].startswith("attachment")
    assert client.get(f"/api/media/{kinds['sap']['id']}").status_code == 404   # Links haben keine Datei

    assert client.delete(f"/api/admin/medien/{kinds['bild']['id']}").status_code == 200
    assert len(list((tmp_path / "medien").iterdir())) == 2 and client.get(f"/api/media/{kinds['bild']['id']}").status_code == 404
    assert len(client.get("/api/admin/faq").json()[0]["media"]) == 3
    assert client.delete(f"/api/admin/faq/{faq_id}").status_code == 200
    assert list((tmp_path / "medien").iterdir()) == [] and ask(client, "Wie lege ich einen Prüfplan an?")["media"] == []


def test_anhaenge_nur_fuer_angemeldete(tmp_path):
    client = admin(make(tmp_path, user_password="anwender-geheim"))
    pruefplan_thema(client)
    media_id = client.get("/api/admin/faq").json()[0]["media"][0]["id"]
    client.post("/api/logout")
    assert client.get(f"/api/media/{media_id}").status_code == 401
    assert client.post("/api/admin/faq/1/medien", files=[("files", ("a.png", PNG))]).status_code == 403
    client.post("/api/login", json={"password": "anwender-geheim"})
    assert client.get(f"/api/media/{media_id}").status_code == 200
    assert client.delete(f"/api/admin/medien/{media_id}").status_code == 403


def test_offizielle_sap_quelle_und_gegliederte_antwort(tmp_path, fake):
    client = admin(make(tmp_path))
    assert client.post("/api/admin/docs", files=[("files", ("a.md", b"# A\n\nText"))],
                       data={"origin": "sap", "url": "javascript:x"}).status_code == 422
    row = client.post("/api/admin/docs", files=[("files", (SAP_DOC.name, SAP_DOC.read_bytes()))],
                      data={"origin": "sap", "url": "https://help.sap.com/beispiel"}).json()[0]
    assert row["status"] == "neu" and client.get("/api/admin/docs").json()[0]["origin"] == "sap"
    only_sap = ask(client, "Wie erstelle ich einen Prüfplan?")
    assert {s["kind"] for s in only_sap["sources"]} == {"sap"} and only_sap["sources"][0]["url"] == "https://help.sap.com/beispiel"

    pruefplan_thema(client)
    both = ask(client, "Wie erstelle ich einen Prüfplan?")             # ohne Sprachmodell
    assert {s["kind"] for s in both["sources"]} == {"sap", "faq"} and len(both["media"]) == 4
    sap_at, own_at = both["text"].index("**Offizielle SAP-Anleitung**"), both["text"].index("**Unsere Anleitung**")
    assert sap_at < own_at and "QP01" in both["text"][sap_at:own_at] and "ZVORLAGE" in both["text"][own_at:]

    model = ModelConfig(provider="lokal", local_url=f"{fake}/v1", local_model="test-modell")
    client = admin(make(tmp_path, model=model))                         # dieselbe Wissensbasis, jetzt mit Modell
    answer = ask(client, "Wie erstelle ich einen Prüfplan?")
    prompt = fake_modell.Handler.calls[-1]["body"]["messages"]
    assert "Offizielle SAP-Dokumentation: " in prompt[-1]["content"] and "Gepflegter FAQ-Eintrag: " in prompt[-1]["content"]
    assert "ANHÄNGE: Screenshot „Pruefplan Schritt 1“; Video „Pruefplan anlegen“" in prompt[-1]["content"]
    assert "**Offizielle SAP-Anleitung**" in prompt[0]["content"]
    assert answer["text"].index("**Offizielle SAP-Anleitung**") < answer["text"].index("**Unsere Anleitung**")
    assert "unter dieser Antwort" in answer["text"] and len(answer["media"]) == 4


# ---------------------------------------------------------------- Sprachmodelle (nachgebaut)

def test_lokales_modell(tmp_path, fake):
    model = ModelConfig(provider="lokal", local_url=f"{fake}/v1", local_model="test-modell")
    client = admin(make(tmp_path, model=model, org_name="Musterwerk"))
    load_examples(client)
    fake_modell.Handler.calls.clear()
    result = ask(client, "Warum kommt ZQM 011?")
    assert result["text"].startswith("**Ursache:** Dem Material ist im Werk kein freigegebener Prüfplan")
    assert "1. In QP02" in result["text"] and result["notice"] is None
    call = fake_modell.Handler.calls[-1]["body"]
    assert call["model"] == "test-modell" and call["stream"] is True
    assert call["messages"][0]["role"] == "system" and "Musterwerk" in call["messages"][0]["content"]
    assert "ausschließlich die QUELLEN" in call["messages"][0]["content"]
    user = call["messages"][-1]["content"]
    assert user.startswith("QUELLEN:\n[1] ") and user.endswith("FRAGE: Warum kommt ZQM 011?")
    assert "Arbeitsanweisung" not in user or user.index("ZQM 011") < user.index("Arbeitsanweisung")

    # Anschlussfrage ohne eigene Suchwörter: findet über die vorige Frage, Verlauf geht mit
    history = [{"role": "user", "content": "Warum kommt ZQM 011?"}, {"role": "assistant", "content": result["text"]}]
    follow = ask(client, "Und wer hilft mir dabei?", history)
    assert follow["done"]["found"] is True
    roles = [m["role"] for m in fake_modell.Handler.calls[-1]["body"]["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    assert client.post("/api/admin/modelltest").json()["ok"] is True

    # Fundstelle passt nur zufällig (ein Wort): das Modell meldet KEINE_ANTWORT, die Frage wird vorgemerkt
    off = ask(client, "Wie beantrage ich Urlaub?")
    assert "nichts gefunden" in off["text"] and "KEINE_ANTWORT" not in off["text"] and off["done"]["found"] is False
    assert "Wie beantrage ich Urlaub?" in [g["question"] for g in client.get("/api/admin/gaps").json()]


def test_ueberlegungen_des_modells_werden_nicht_gezeigt(tmp_path, fake):
    from app.modell import _without_thinking
    assert "".join(_without_thinking(iter(["Hallo <th", "ink>geheim</thi", "nk> Welt", " <"]))) == "Hallo Welt <"
    assert "".join(_without_thinking(iter(["<think>x</think>", "\n", "\nA b"]))) == "A b"
    client = admin(make(tmp_path, model=ModelConfig(provider="lokal", local_url=f"{fake}/v1", local_model="denker")))
    load_examples(client)
    text = ask(client, "ZQM 013")["text"]
    assert text.startswith("**Ursache:**") and "think" not in text and "Der Anwender fragt" not in text


def test_modell_ausfall_zeigt_fundstellen(tmp_path, fake):
    client = admin(make(tmp_path, model=ModelConfig(provider="lokal", local_url=f"{fake}/v1", local_model="kaputt")))
    load_examples(client)
    result = ask(client, "ZQM 014")
    assert "nicht erreichbar" in result["notice"] and "QA12" in result["text"] and result["done"]["found"]
    down = admin(make(tmp_path / "b", model=ModelConfig(provider="lokal", local_url="http://127.0.0.1:9/v1", local_model="x", timeout=3)))
    load_examples(down)
    assert "nicht erreichbar" in ask(down, "ZQM 014")["notice"]
    assert down.post("/api/admin/modelltest").json()["ok"] is False


def test_claude_ueber_anthropic(tmp_path, fake):
    model = ModelConfig(provider="anthropic", anthropic_url=f"{fake}/v1/messages", anthropic_model="claude-test",
                        anthropic_api_key="test-key")
    client = admin(make(tmp_path, model=model))
    load_examples(client)
    result = ask(client, "ZQM 020")
    assert "Berechtigungsobjekt Z_QM_WERK" in result["text"] and result["notice"] is None
    call = fake_modell.Handler.calls[-1]
    sent = {k.lower(): v for k, v in call["headers"].items()}
    assert call["path"] == "/v1/messages" and sent["anthropic-version"] == "2023-06-01" and sent["x-api-key"] == "test-key"
    assert call["body"]["model"] == "claude-test" and call["body"]["stream"] is True
    assert isinstance(call["body"]["system"], str) and call["body"]["messages"][-1]["role"] == "user"
    assert "temperature" not in call["body"]

    wrong = ModelConfig(provider="anthropic", anthropic_url=f"{fake}/v1/messages", anthropic_model="claude-test",
                        anthropic_api_key="falsch")
    client = admin(make(tmp_path / "b", model=wrong))
    load_examples(client)
    assert "401" in ask(client, "ZQM 020")["notice"]            # Fachteam sieht den Grund
    missing = admin(make(tmp_path / "c", model=ModelConfig(provider="anthropic")))
    assert len(missing.get("/api/admin/status").json()["problems"]) == 2


def test_claude_ueber_bedrock_aufruf(tmp_path, monkeypatch):
    seen = {}

    class Client:
        def converse_stream(self, **kwargs):
            seen.update(kwargs)
            return {"stream": [{"messageStart": {"role": "assistant"}},
                               {"contentBlockDelta": {"delta": {"text": "Antwort "}}},
                               {"contentBlockDelta": {"delta": {"text": "aus Bedrock [1]"}}},
                               {"messageStop": {"stopReason": "end_turn"}}]}

    def client(service, region_name=None):
        seen["service"], seen["region"] = service, region_name
        return Client()

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=client))
    model = ModelConfig(provider="bedrock", bedrock_region="eu-central-1", bedrock_model_id="mein-modell")
    app_client = admin(make(tmp_path, model=model))
    load_examples(app_client)
    assert ask(app_client, "ZQM 010")["text"] == "Antwort aus Bedrock [1]"
    assert seen["service"] == "bedrock-runtime" and seen["region"] == "eu-central-1" and seen["modelId"] == "mein-modell"
    assert seen["messages"][-1]["content"][0]["text"].startswith("QUELLEN:") and seen["system"][0]["text"]
    assert app_client.get("/api/admin/status").json()["model"]["leaves_server"] is True
