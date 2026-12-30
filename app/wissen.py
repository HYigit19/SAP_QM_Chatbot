"""Wissensbasis: Ablage in SQLite, Text aus Dateien gewinnen, Suche.

Alles bleibt in einer Datei auf dem eigenen Server. Die Suche ist eine
Volltextsuche (SQLite FTS5) und braucht kein Sprachmodell.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from html.parser import HTMLParser

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  id INTEGER PRIMARY KEY, title TEXT, filename TEXT, category TEXT,
  uploaded_at REAL, chars INTEGER, chunks INTEGER, sha TEXT,
  origin TEXT DEFAULT 'eigen', url TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS faq(
  id INTEGER PRIMARY KEY, question TEXT, answer TEXT, codes TEXT, category TEXT,
  created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, doc_id INTEGER, faq_id INTEGER, seq INTEGER,
  heading TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS chunks_faq ON chunks(faq_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  text, heading, keys, tokenize="unicode61 remove_diacritics 2 tokenchars '_'");
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, session TEXT, question TEXT, answer TEXT, sources TEXT,
  found INTEGER, provider TEXT, created_at REAL, rating INTEGER DEFAULT 0,
  note TEXT DEFAULT '', resolved INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS media(
  id INTEGER PRIMARY KEY, faq_id INTEGER, kind TEXT, title TEXT, filename TEXT, stored TEXT,
  mime TEXT, size INTEGER, url TEXT, created_at REAL);
CREATE INDEX IF NOT EXISTS media_faq ON media(faq_id);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

MAX_CHUNK = 1200          # Zeichen je Textabschnitt
SUFFIXES = (".txt", ".md", ".log", ".abap", ".csv", ".html", ".htm", ".docx", ".xlsx", ".pdf")

# Wörter, die für die Suche nichts aussagen
STOP = set("""
aber alle als also am an auch auf aus bei beim bin bis bitte da dann das dass dem den der des
die dies diese diesem diesen dieser dieses doch dort du durch ein eine einem einen einer eines er
es etwas euch für hab habe haben hat hatte hier ich ihr im in ist ja kann kein keine können mal man
mein meine mich mir mit muss nach nicht noch nun nur ob oder sein sich sie sind so soll um und
uns unter vom von vor wann warum was weil wenn wer werde werden wie wieso wir wird wo zu zum zur
bekomme bekommen bekommt kommt erscheint erhalte fehlermeldung fehlernummer fehlercode
wozu dient welche welcher welches brauche braucht gibt geht mache machen tun bedeutet heißt heisst
hallo danke gerne mehr dazu genau denn eigentlich
the a an and are as at be but by can do does for from get got have how i if in is it me my of on
or that this to was what when where which who why with you error message
""".split())

# SAP-Meldungsnummern: Nachrichtenklasse + dreistellige Nummer, z. B. "M7 021", "ZQM012", "06-010"
CODE_RE = re.compile(
    r"(?<![A-Za-z0-9_/])(?:([A-Za-z][A-Za-z0-9_/]{0,19}?)[ \-]?(\d{3})|(\d{2})[ \-](\d{3}))(?![A-Za-z0-9])")
WORD_RE = re.compile(r"[0-9A-Za-zÄÖÜäöüß_]+")


def plain(text: str) -> str:
    """Kleinbuchstaben ohne Akzente und Umlautpunkte (wie der Suchindex)."""
    text = unicodedata.normalize("NFKD", text.lower().replace("ß", "ss"))
    return "".join(c for c in text if not unicodedata.combining(c))


def find_codes(text: str) -> list[str]:
    """Meldungsnummern in einheitlicher Schreibweise, z. B. 'M7 021' -> 'M7021'."""
    out = []
    for m in CODE_RE.finditer(text):
        cls, num = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        key = re.sub(r"[^A-Z0-9_]", "", cls.upper()) + num
        if key not in out:
            out.append(key)
    return out


def _stem(word: str) -> str:
    stem = plain(word)
    if len(stem) >= 6 and not any(c.isdigit() for c in stem) and "_" not in stem:
        for end in ("en", "er", "es", "em", "e", "n", "s"):
            if stem.endswith(end) and len(stem) - len(end) >= 4:
                return stem[: -len(end)]
    return stem


def fold(text: str) -> str:
    """Wie plain(), zusätzlich ae/oe/ue wie ä/ö/ü behandelt (für den Wortvergleich)."""
    return re.sub(r"([aou])e", r"\1", plain(text))


def query_terms(question: str) -> list[tuple[str, list[str]]]:
    """Aussagekräftige Wörter der Frage: (Wortstamm, weitere Schreibweisen für die Suche)."""
    terms, seen = [], set()
    for word in WORD_RE.findall(question):
        low = word.lower()
        if low in STOP or len(low) < 2:
            continue
        stem = _stem(low)
        if stem in seen:
            continue
        seen.add(stem)
        spelled = low.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
        alts = {_stem(spelled), _stem(re.sub(r"([aou])e", r"\1", low))} - {stem}
        terms.append((stem, sorted(alts)))
    return terms


# ---------------------------------------------------------------- Text aus Dateien

class _HtmlText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in ("p", "div", "li", "tr", "br", "table"):
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p"):
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


ROW_BREAK = "\n\n\u241e\n\n"     # trennt Tabellenzeilen: jede Zeile wird ein eigener Abschnitt


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace")


def _rows_to_text(rows) -> str:
    """Tabellenzeilen als 'Spalte: Wert'-Sätze; eine Zeile bleibt ein Absatz."""
    header, out = None, []
    for row in rows:
        cells = ["" if c is None else str(c).strip() for c in row]
        if not any(cells):
            continue
        if header is None:
            header = cells
            continue
        parts = [f"{h}: {c}" if h else c for h, c in zip(header, cells) if c]
        parts += [c for c in cells[len(header):] if c]
        if parts:
            out.append(" | ".join(parts))
    return ROW_BREAK.join(out)


def extract_text(filename: str, raw: bytes) -> str:
    """Liest den Text einer hochgeladenen Datei. Überschriften werden zu '# ...'-Zeilen."""
    name = filename.lower()
    if name.endswith((".txt", ".md", ".log", ".abap")):
        return _decode(raw)
    if name.endswith((".html", ".htm")):
        parser = _HtmlText()
        parser.feed(_decode(raw))
        return "".join(parser.out)
    if name.endswith(".csv"):
        text = _decode(raw)
        try:
            dialect = csv.Sniffer().sniff(text[:4000], delimiters=";,\t|")
        except csv.Error:
            dialect = csv.excel
            dialect.delimiter = ";" if text.count(";") > text.count(",") else ","
        return _rows_to_text(csv.reader(io.StringIO(text), dialect))
    if name.endswith(".xlsx"):
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        parts = []
        for sheet in book.worksheets:
            body = _rows_to_text(sheet.iter_rows(values_only=True))
            if body:
                parts.append(f"# {sheet.title}\n\n{body}")
        return "\n\n".join(parts)
    if name.endswith(".docx"):
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        document = docx.Document(io.BytesIO(raw))
        parts = []
        for child in document.element.body.iterchildren():
            if child.tag.endswith("}p"):
                para = Paragraph(child, document)
                text = para.text.strip()
                if not text:
                    continue
                style = (para.style.name or "") if para.style is not None else ""
                level = re.search(r"(?:Heading|Überschrift|berschrift)\s*(\d)", style)
                if level:
                    text = "#" * int(level.group(1)) + " " + text
                elif style.lower() == "title" or style == "Titel":
                    text = "# " + text
                parts.append(text)
            elif child.tag.endswith("}tbl"):
                table = Table(child, document)
                parts.append("\u241e\n\n" + _rows_to_text([[c.text for c in row.cells] for row in table.rows]) + "\n\n\u241e")
        return "\n\n".join(parts)
    if name.endswith(".pdf"):
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(raw))
        parts = []
        for number, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            if text:
                parts.append(f"# Seite {number}\n\n{text}")
        return "\n\n".join(parts)
    raise ValueError("Dieser Dateityp wird nicht unterstützt.")


HEAD_MD = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
HEAD_NUM = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+([A-ZÄÖÜ][^.!?]{2,80})$")


def split_chunks(text: str) -> list[tuple[str, str]]:
    """Zerlegt Text in Abschnitte von höchstens MAX_CHUNK Zeichen: (Überschrift, Text)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    stack: list[tuple[int, str]] = []
    chunks: list[tuple[str, str]] = []
    buffer: list[str] = []

    def heading() -> str:
        return " › ".join(title for _, title in stack)

    def flush():
        if buffer:
            chunks.append((heading(), "\n\n".join(buffer)))
            buffer.clear()

    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if para == "\u241e":
            flush()
            continue
        first = para.split("\n", 1)[0].strip()
        match = HEAD_MD.match(first)
        level = len(match.group(1)) if match else 0
        title = match.group(2) if match else ""
        if not match and "\n" not in para:
            numbered = HEAD_NUM.match(first)
            if numbered:
                level, title = numbered.group(1).count(".") + 1, first
        if level:
            flush()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            para = para.split("\n", 1)[1].strip() if match and "\n" in para else ""
            if not para:
                continue
        pieces = [para]
        if len(para) > MAX_CHUNK:               # sehr lange Absätze an Satzenden teilen
            pieces, current = [], ""
            for sentence in re.split(r"(?<=[.!?])\s+|\n", para):
                while len(sentence) > MAX_CHUNK:
                    pieces.append(sentence[:MAX_CHUNK])
                    sentence = sentence[MAX_CHUNK:]
                if current and len(current) + len(sentence) + 1 > MAX_CHUNK:
                    pieces.append(current)
                    current = sentence
                else:
                    current = f"{current} {sentence}".strip()
            if current:
                pieces.append(current)
        for piece in pieces:
            if buffer and sum(len(b) + 2 for b in buffer) + len(piece) > MAX_CHUNK:
                flush()
            buffer.append(piece)
    flush()
    return chunks


# ---------------------------------------------------------------- Ablage

class Store:
    def __init__(self, path: str):
        self.path = path
        with self.con() as con:
            con.executescript(SCHEMA)
            have = {r["name"] for r in con.execute("PRAGMA table_info(docs)")}
            if "origin" not in have:       # Datenbank aus der ersten Fassung
                con.execute("ALTER TABLE docs ADD COLUMN origin TEXT DEFAULT 'eigen'")
                con.execute("ALTER TABLE docs ADD COLUMN url TEXT DEFAULT ''")

    @contextmanager
    def con(self):
        con = sqlite3.connect(self.path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    # -- Einstellungen
    def setting(self, key: str, default: str = "") -> str:
        with self.con() as con:
            row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        with self.con() as con:
            con.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    # -- Abschnitte
    @staticmethod
    def _add_chunk(con, doc_id, faq_id, seq, heading, text, extra_keys="", extra_text=""):
        cur = con.execute("INSERT INTO chunks(doc_id,faq_id,seq,heading,text) VALUES(?,?,?,?,?)",
                          (doc_id, faq_id, seq, heading, text))
        keys = " ".join(find_codes(f"{heading}\n{text}\n{extra_keys}"))
        con.execute("INSERT INTO chunks_fts(rowid,text,heading,keys) VALUES(?,?,?,?)",
                    (cur.lastrowid, f"{text}\n{extra_text}" if extra_text else text, heading, keys))

    @staticmethod
    def _drop_chunks(con, where: str, value: int):
        ids = [r["id"] for r in con.execute(f"SELECT id FROM chunks WHERE {where}=?", (value,))]
        con.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in ids])
        con.execute(f"DELETE FROM chunks WHERE {where}=?", (value,))

    # -- Dokumente
    def add_document(self, filename: str, raw: bytes, category: str = "", origin: str = "eigen",
                     url: str = "") -> dict:
        """Nimmt eine Datei auf. Gleicher Dateiname ersetzt die ältere Fassung."""
        sha = hashlib.sha256(raw).hexdigest()
        text = extract_text(filename, raw)
        chunks = split_chunks(text)
        if not chunks:
            raise ValueError("In der Datei wurde kein lesbarer Text gefunden.")
        title = re.sub(r"\.[A-Za-z0-9]+$", "", filename).replace("_", " ").strip() or filename
        with self.con() as con:
            old = con.execute("SELECT id, sha FROM docs WHERE filename=?", (filename,)).fetchone()
            if old and old["sha"] == sha:
                con.execute("UPDATE docs SET category=?, origin=?, url=? WHERE id=?", (category, origin, url, old["id"]))
                return {"id": old["id"], "filename": filename, "status": "unverändert"}
            if old:
                self._drop_chunks(con, "doc_id", old["id"])
                con.execute("DELETE FROM docs WHERE id=?", (old["id"],))
            cur = con.execute(
                "INSERT INTO docs(title,filename,category,uploaded_at,chars,chunks,sha,origin,url) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (title, filename, category, time.time(), len(text), len(chunks), sha, origin, url))
            for seq, (heading, body) in enumerate(chunks):
                self._add_chunk(con, cur.lastrowid, None, seq, f"{title} › {heading}" if heading else title, body)
            return {"id": cur.lastrowid, "filename": filename, "chunks": len(chunks),
                    "status": "ersetzt" if old else "neu"}

    def list_documents(self) -> list[dict]:
        with self.con() as con:
            return [dict(r) for r in con.execute(
                "SELECT id,title,filename,category,uploaded_at,chars,chunks,origin,url FROM docs ORDER BY uploaded_at DESC")]

    def delete_document(self, doc_id: int) -> bool:
        with self.con() as con:
            self._drop_chunks(con, "doc_id", doc_id)
            return con.execute("DELETE FROM docs WHERE id=?", (doc_id,)).rowcount > 0

    # -- FAQ-Einträge (von Fachleuten gepflegt, haben Vorrang vor Dokumenten)
    def _index_faq(self, con, faq_id: int):
        row = con.execute("SELECT question,answer,codes FROM faq WHERE id=?", (faq_id,)).fetchone()
        titles = " ".join(r["title"] for r in con.execute("SELECT title FROM media WHERE faq_id=?", (faq_id,)))
        self._drop_chunks(con, "faq_id", faq_id)
        self._add_chunk(con, None, faq_id, 0, row["question"], row["answer"], extra_keys=row["codes"], extra_text=titles)

    def save_faq(self, question: str, answer: str, codes: str = "", category: str = "",
                 faq_id: int | None = None) -> int:
        now = time.time()
        with self.con() as con:
            if faq_id:
                done = con.execute(
                    "UPDATE faq SET question=?,answer=?,codes=?,category=?,updated_at=? WHERE id=?",
                    (question, answer, codes, category, now, faq_id)).rowcount
                if not done:
                    raise KeyError(faq_id)
            else:
                faq_id = con.execute(
                    "INSERT INTO faq(question,answer,codes,category,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                    (question, answer, codes, category, now, now)).lastrowid
            self._index_faq(con, faq_id)
        return faq_id

    def list_faq(self) -> list[dict]:
        with self.con() as con:
            entries = [dict(r) for r in con.execute("SELECT * FROM faq ORDER BY updated_at DESC")]
        media = self.media_of([e["id"] for e in entries])
        for entry in entries:
            entry["media"] = [m for m in media if m["faq_id"] == entry["id"]]
        return entries

    def delete_faq(self, faq_id: int) -> list[str] | None:
        """Löscht den Eintrag samt Anhängen. Gibt die Namen der zu löschenden Dateien zurück, None = gab es nicht."""
        with self.con() as con:
            stored = [r["stored"] for r in con.execute("SELECT stored FROM media WHERE faq_id=? AND stored<>''", (faq_id,))]
            con.execute("DELETE FROM media WHERE faq_id=?", (faq_id,))
            self._drop_chunks(con, "faq_id", faq_id)
            return stored if con.execute("DELETE FROM faq WHERE id=?", (faq_id,)).rowcount else None

    # -- Anhänge eines FAQ-Eintrags: Screenshots, Videos, Dateien, Links
    def add_media(self, faq_id: int, kind: str, title: str, filename: str = "", stored: str = "",
                  mime: str = "", size: int = 0, url: str = "") -> int:
        with self.con() as con:
            if not con.execute("SELECT 1 FROM faq WHERE id=?", (faq_id,)).fetchone():
                raise KeyError(faq_id)
            media_id = con.execute(
                "INSERT INTO media(faq_id,kind,title,filename,stored,mime,size,url,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (faq_id, kind, title, filename, stored, mime, size, url, time.time())).lastrowid
            self._index_faq(con, faq_id)
            return media_id

    def media_of(self, faq_ids: list[int]) -> list[dict]:
        if not faq_ids:
            return []
        marks = ",".join("?" * len(faq_ids))
        with self.con() as con:
            return [dict(r) for r in con.execute(
                f"SELECT id,faq_id,kind,title,filename,mime,size,url FROM media WHERE faq_id IN ({marks}) ORDER BY id",
                faq_ids)]

    def media(self, media_id: int) -> dict | None:
        with self.con() as con:
            row = con.execute("SELECT * FROM media WHERE id=?", (media_id,)).fetchone()
        return dict(row) if row else None

    def delete_media(self, media_id: int) -> str | None:
        """Gibt den Namen der abgelegten Datei zurück ('' bei Links), None = gab es nicht."""
        with self.con() as con:
            row = con.execute("SELECT faq_id, stored FROM media WHERE id=?", (media_id,)).fetchone()
            if not row:
                return None
            con.execute("DELETE FROM media WHERE id=?", (media_id,))
            self._index_faq(con, row["faq_id"])
            return row["stored"] or ""

    def chunk(self, chunk_id: int) -> dict | None:
        with self.con() as con:
            row = con.execute("SELECT id,doc_id,faq_id,heading,text FROM chunks WHERE id=?", (chunk_id,)).fetchone()
        return dict(row) if row else None

    def counts(self) -> dict:
        with self.con() as con:
            one = lambda sql: con.execute(sql).fetchone()[0]
            return {"docs": one("SELECT COUNT(*) FROM docs"), "faq": one("SELECT COUNT(*) FROM faq"),
                    "chunks": one("SELECT COUNT(*) FROM chunks"), "media": one("SELECT COUNT(*) FROM media"),
                    "questions": one("SELECT COUNT(*) FROM messages"),
                    "open_gaps": one("SELECT COUNT(*) FROM messages WHERE resolved=0 AND (found=0 OR rating<0)")}

    # -- Suche
    def search(self, question: str, limit: int = 6) -> list[dict]:
        """Die passendsten Abschnitte zur Frage, beste zuerst. Leere Liste = nichts Passendes."""
        codes = find_codes(question)
        terms = query_terms(question)
        code_parts = {plain(p) for c in CODE_RE.finditer(question) for p in c.groups() if p}
        words = [fold(t) for t, _ in terms if t not in code_parts or not codes]
        parts = [f'keys:"{c}"' for c in codes]
        for term, alts in terms:
            for variant in [term, *alts]:
                quoted = variant.replace('"', "")
                parts.append(f'"{quoted}"*' if len(quoted) >= 3 else f'"{quoted}"')
        if not parts:
            return []
        with self.con() as con:
            try:
                rows = con.execute(
                    "SELECT c.id,c.doc_id,c.faq_id,c.heading,c.text,f.text AS indexed,f.keys,d.origin,d.url, "
                    "bm25(chunks_fts, 1.0, 3.0, 12.0) AS rank "
                    "FROM chunks_fts f JOIN chunks c ON c.id=f.rowid LEFT JOIN docs d ON d.id=c.doc_id "
                    "WHERE chunks_fts MATCH ? ORDER BY rank LIMIT 40", (" OR ".join(parts),)).fetchall()
            except sqlite3.OperationalError:
                return []
        hits = []
        for row in rows:
            body = fold(f"{row['heading']} {row['indexed']}")
            keys = (row["keys"] or "").split()
            code_hit = any(c in keys for c in codes)
            matched = [t for t in words if t in body]
            strong = [t for t in matched if len(t) >= 4 or any(ch.isdigit() for ch in t)]
            if not code_hit and not strong:
                continue                      # nur Füllwörter getroffen
            coverage = len(matched) / len(words) if words else 1.0
            unique = [t for t in matched if "_" in t or any(ch.isdigit() for ch in t) or len(t) >= 9]
            if not code_hit and not unique and len(words) >= 3 and len(matched) < 2:
                continue                      # ein einzelnes Wort aus einer langen Frage reicht nicht
            score = (max(-row["rank"], 0.0) + 3.0 * coverage + (6.0 if code_hit else 0.0)
                     + (1.5 if row["faq_id"] else 0.0) + 1.0 * len(unique))
            hits.append({"id": row["id"], "doc_id": row["doc_id"], "faq_id": row["faq_id"],
                         "heading": row["heading"], "text": row["text"], "score": round(score, 3),
                         "kind": "faq" if row["faq_id"] else "sap" if row["origin"] == "sap" else "doc",
                         "url": row["url"] or "", "code_hit": code_hit})
        hits.sort(key=lambda h: -h["score"])
        if codes and any(h["code_hit"] for h in hits):
            hits = [h for h in hits if h["code_hit"]] + [h for h in hits if not h["code_hit"]][:2]
        if hits:
            # Schwache Treffer fallen weg. SAP-Dokumentation und eigene Quellen werden je für sich
            # bewertet, damit ein starker eigener Eintrag die SAP-Fundstelle nicht verdrängt (und umgekehrt).
            group = lambda h: "sap" if h["kind"] == "sap" else "eigen"
            tops: dict[str, float] = {}
            for hit in hits:
                tops.setdefault(group(hit), hit["score"])
            best = hits[0]["score"]
            hits = [h for h in hits if h["score"] >= tops[group(h)] * 0.45 and tops[group(h)] >= best * 0.25]
        return hits[:limit]

    # -- Fragenprotokoll und Rückmeldungen
    def log_message(self, session, question, answer, sources, found, provider) -> int:
        import json
        with self.con() as con:
            return con.execute(
                "INSERT INTO messages(session,question,answer,sources,found,provider,created_at) VALUES(?,?,?,?,?,?,?)",
                (session, question, answer, json.dumps(sources, ensure_ascii=False), int(found), provider,
                 time.time())).lastrowid

    def rate(self, message_id: int, rating: int, note: str) -> bool:
        with self.con() as con:
            return con.execute("UPDATE messages SET rating=?, note=?, resolved=0 WHERE id=?",
                               (rating, note, message_id)).rowcount > 0

    def gaps(self) -> list[dict]:
        """Fragen ohne Treffer oder mit schlechter Bewertung, die noch niemand bearbeitet hat."""
        with self.con() as con:
            return [dict(r) for r in con.execute(
                "SELECT id,question,answer,found,rating,note,created_at,provider FROM messages "
                "WHERE resolved=0 AND (found=0 OR rating<0) ORDER BY created_at DESC LIMIT 200")]

    def resolve(self, message_id: int) -> bool:
        with self.con() as con:
            return con.execute("UPDATE messages SET resolved=1 WHERE id=?", (message_id,)).rowcount > 0

    def clear_messages(self) -> int:
        with self.con() as con:
            return con.execute("DELETE FROM messages").rowcount
