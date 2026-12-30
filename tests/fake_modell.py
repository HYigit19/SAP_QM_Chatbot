"""Nachgebaute Modell-Server für die Tests. Sie sprechen die beiden Protokolle,
die der Chatbot nutzt, und antworten mit festem Text. Kein echtes Sprachmodell.

Als Programm gestartet (python tests/fake_modell.py 8099) dient die Datei als
Platzhalter-Modell zum Ausprobieren der Oberfläche.
"""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def demo_answer(prompt: str) -> str:
    """Baut aus der ersten Quelle eine Antwort im geforderten Aufbau."""
    blocks = re.findall(r"\[(\d+)\] ([^:\n]+): [^\n]*\n(.+?)(?=\n\n\[\d+\] |\n\nANHÄNGE:|\n\nFRAGE:)", prompt, re.S)
    text = blocks[0][2].strip() if blocks else ""
    question = prompt.rsplit("FRAGE:", 1)[-1]
    if "Urlaub" in question and "Urlaub" not in prompt.rsplit("FRAGE:", 1)[0]:   # steht für: das Modell erkennt, dass die Quellen nicht passen
        return "KEINE_ANTWORT"
    sap = next((b for b in blocks if b[1].startswith("Offizielle")), None)
    own = next((b for b in blocks if not b[1].startswith("Offizielle")), None)
    if sap and own:                 # beide Arten von Quellen: gegliederte Antwort
        out = f"**Offizielle SAP-Anleitung**\n{sap[2].strip()[:600]} [{sap[0]}]\n\n**Unsere Anleitung**\n{own[2].strip()[:600]} [{own[0]}]"
        if "ANHÄNGE:" in prompt:
            out += "\n\nUnsere Screenshots und das Video dazu stehen unter dieser Antwort."
        return out
    cause = re.search(r"Ursache: ([^|]+)", text)
    fix = re.search(r"Lösung: ([^|]+)", text)
    who = re.search(r"Ansprechpartner: ([^|\n]+)", text)
    if cause and fix:
        steps = [s.strip() for s in re.split(r"(?<=[.])\s+", fix.group(1).strip()) if s.strip()]
        out = f"**Ursache:** {cause.group(1).strip()} [1]\n\n**Lösung:**\n"
        out += "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) + " [1]"
        if who:
            out += f"\n\nBei Rückfragen: {who.group(1).strip()}. [1]"
        return out
    return f"{text[:400]} [1]" if text else "In den Quellen steht dazu nichts."


class Handler(BaseHTTPRequestHandler):
    calls = []          # alle empfangenen Anfragen, für die Tests

    def log_message(self, *args):
        pass

    def _send_stream(self, lines):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for line in lines:
            self.wfile.write(line.encode() + b"\n\n")
            self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        Handler.calls.append({"path": self.path, "headers": dict(self.headers), "body": body})
        prompt = body.get("messages", [{}])[-1].get("content", "")
        answer = demo_answer(prompt) if "QUELLEN:" in prompt else "OK"
        if body.get("model") == "denker":       # Modell, das seine Überlegungen mitschickt
            answer = "<think>Der Anwender fragt nach einer Meldung.\nIch sehe in Quelle 1 nach.</think>\n\n" + answer
        pieces = re.findall(r"\S{1,4}|\s+", answer) if body.get("model") == "denker" else re.findall(r"\S+\s*", answer) or [answer]
        if body.get("model") == "kaputt":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"error":"model crashed"}')
        elif self.path.endswith("/chat/completions"):
            self._send_stream(
                ["data: " + json.dumps({"choices": [{"delta": {"role": "assistant"}}]})]
                + ["data: " + json.dumps({"choices": [{"delta": {"content": p}}]}) for p in pieces]
                + ["data: [DONE]"])
        elif self.path.endswith("/messages"):
            if self.headers.get("x-api-key") != "test-key":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}')
                return
            event = lambda kind, data: f"event: {kind}\ndata: " + json.dumps({"type": kind, **data})
            self._send_stream(
                [event("message_start", {"message": {"role": "assistant"}}),
                 event("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
                 event("ping", {})]
                + [event("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": p}}) for p in pieces]
                + [event("content_block_stop", {"index": 0}), event("message_stop", {})])
        else:
            self.send_response(404)
            self.end_headers()


def start(port: int = 0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    print(f"Platzhalter-Modell auf http://127.0.0.1:{port}/v1 (kein echtes Sprachmodell)")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
