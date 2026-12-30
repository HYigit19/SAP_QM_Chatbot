"""Anbindung des Sprachmodells. Welcher Weg genutzt wird, bestimmt LLM_PROVIDER.

lokal      offenes Modell auf eigenem Server (OpenAI-kompatible Schnittstelle:
           Ollama, vLLM, LM Studio, llama.cpp). Keine Daten verlassen das eigene Netz.
bedrock    Claude über das eigene AWS-Konto (Amazon Bedrock).
anthropic  Claude direkt über die Schnittstelle von Anthropic.
keins      kein Sprachmodell: der Chatbot zeigt nur die gefundenen Textstellen.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Iterator
from urllib.parse import urlparse

PROVIDERS = ("lokal", "bedrock", "anthropic", "keins")


class ModelError(Exception):
    """Das Sprachmodell war nicht erreichbar oder hat einen Fehler gemeldet."""


@dataclass
class ModelConfig:
    provider: str = "lokal"
    local_url: str = "http://modell:11434/v1"
    local_model: str = ""
    local_api_key: str = ""
    anthropic_url: str = "https://api.anthropic.com/v1/messages"
    anthropic_model: str = ""
    anthropic_api_key: str = field(default="", repr=False)
    bedrock_region: str = ""
    bedrock_model_id: str = ""
    max_tokens: int = 1200
    timeout: int = 180

    @classmethod
    def from_env(cls, env=os.environ) -> "ModelConfig":
        provider = env.get("LLM_PROVIDER", "lokal").strip().lower()
        if provider not in PROVIDERS:
            raise SystemExit(f"LLM_PROVIDER muss einer von {', '.join(PROVIDERS)} sein, nicht '{provider}'.")
        return cls(
            provider=provider,
            local_url=env.get("LOCAL_URL", cls.local_url).rstrip("/"),
            local_model=env.get("LOCAL_MODEL", ""),
            local_api_key=env.get("LOCAL_API_KEY", ""),
            anthropic_url=env.get("ANTHROPIC_URL", cls.anthropic_url),
            anthropic_model=env.get("ANTHROPIC_MODEL", ""),
            anthropic_api_key=env.get("ANTHROPIC_API_KEY", ""),
            bedrock_region=env.get("AWS_REGION", env.get("AWS_DEFAULT_REGION", "")),
            bedrock_model_id=env.get("BEDROCK_MODEL_ID", ""),
            max_tokens=int(env.get("MAX_TOKENS", "1200")),
            timeout=int(env.get("MODEL_TIMEOUT", "180")),
        )

    def describe(self) -> dict:
        """Für die Systemseite: wohin gehen Frage und Textstellen?"""
        if self.provider == "lokal":
            return {"provider": "lokal", "label": "Lokales Modell", "model": self.local_model or "(nicht gesetzt)",
                    "endpoint": urlparse(self.local_url).netloc, "leaves_server": False,
                    "flow": "Frage und gefundene Textstellen gehen nur an den eigenen Modell-Server."}
        if self.provider == "bedrock":
            return {"provider": "bedrock", "label": "Claude über Amazon Bedrock",
                    "model": self.bedrock_model_id or "(nicht gesetzt)",
                    "endpoint": f"bedrock-runtime.{self.bedrock_region or '?'}.amazonaws.com", "leaves_server": True,
                    "flow": "Frage und gefundene Textstellen gehen verschlüsselt an das eigene AWS-Konto. "
                            "Die Dokumente selbst bleiben auf diesem Server."}
        if self.provider == "anthropic":
            return {"provider": "anthropic", "label": "Claude über Anthropic",
                    "model": self.anthropic_model or "(nicht gesetzt)",
                    "endpoint": urlparse(self.anthropic_url).netloc, "leaves_server": True,
                    "flow": "Frage und gefundene Textstellen gehen verschlüsselt an Anthropic. "
                            "Die Dokumente selbst bleiben auf diesem Server."}
        return {"provider": "keins", "label": "Ohne Sprachmodell", "model": "-", "endpoint": "-",
                "leaves_server": False, "flow": "Es wird nur gesucht. Nichts verlässt diesen Server."}

    def problems(self) -> list[str]:
        """Fehlende Einstellungen, in Worten."""
        missing = []
        if self.provider == "lokal" and not self.local_model:
            missing.append("LOCAL_MODEL fehlt (Name des lokalen Modells).")
        if self.provider == "anthropic":
            if not self.anthropic_api_key:
                missing.append("ANTHROPIC_API_KEY fehlt.")
            if not self.anthropic_model:
                missing.append("ANTHROPIC_MODEL fehlt.")
        if self.provider == "bedrock":
            if not self.bedrock_model_id:
                missing.append("BEDROCK_MODEL_ID fehlt.")
            if not self.bedrock_region:
                missing.append("AWS_REGION fehlt.")
        return missing


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # ohne Umweg über einen Proxy


def _post_stream(url: str, body: dict, headers: dict, timeout: int, direct: bool = False):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    try:
        return (_DIRECT.open if direct else urllib.request.urlopen)(request, timeout=timeout)
    except urllib.error.HTTPError as err:
        detail = err.read(600).decode("utf-8", "replace")
        raise ModelError(f"Das Modell antwortet mit Fehler {err.code}: {detail}") from None
    except (urllib.error.URLError, OSError) as err:
        raise ModelError(f"Das Modell ist nicht erreichbar ({getattr(err, 'reason', err)}).") from None


def _sse(response) -> Iterator[dict]:
    """Liest 'data: {...}'-Zeilen eines Datenstroms."""
    try:
        with response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    return
                try:
                    yield json.loads(payload)
                except json.JSONDecodeError:
                    continue
    except OSError as err:
        raise ModelError(f"Die Verbindung zum Modell ist abgebrochen ({err}).") from None


def _without_thinking(pieces: Iterator[str]) -> Iterator[str]:
    """Manche offenen Modelle schicken ihre Überlegungen als <think>...</think> mit. Die gehören nicht in die Antwort."""
    buffer, inside, trim = "", False, False

    def out(text: str):
        nonlocal trim
        if trim:
            text = text.lstrip()
            trim = not text
        return text

    for piece in pieces:
        buffer += piece
        while True:
            if inside:
                end = buffer.find("</think>")
                if end < 0:
                    buffer = buffer[-8:]
                    break
                buffer, inside, trim = buffer[end + 8:], False, True
            else:
                start = buffer.find("<think>")
                if start >= 0:
                    text = out(buffer[:start])
                    if text:
                        yield text
                    buffer, inside = buffer[start + 7:], True
                    continue
                keep = next((k for k in range(min(6, len(buffer)), 0, -1) if "<think>".startswith(buffer[-k:])), 0)
                text = out(buffer[: len(buffer) - keep])
                if text:
                    yield text
                buffer = buffer[len(buffer) - keep:]
                break
    if buffer and not inside:
        text = out(buffer)
        if text:
            yield text


def _local(cfg: ModelConfig, system: str, messages: list[dict]) -> Iterator[str]:
    yield from _without_thinking(_local_raw(cfg, system, messages))


def _local_raw(cfg: ModelConfig, system: str, messages: list[dict]) -> Iterator[str]:
    headers = {"Authorization": f"Bearer {cfg.local_api_key}"} if cfg.local_api_key else {}
    body = {"model": cfg.local_model, "stream": True, "temperature": 0.1, "max_tokens": cfg.max_tokens,
            "messages": [{"role": "system", "content": system}, *messages]}
    for event in _sse(_post_stream(f"{cfg.local_url}/chat/completions", body, headers, cfg.timeout, direct=True)):
        if event.get("error"):
            raise ModelError(str(event["error"]))
        for choice in event.get("choices") or []:
            text = (choice.get("delta") or {}).get("content")
            if text:
                yield text


def _anthropic(cfg: ModelConfig, system: str, messages: list[dict]) -> Iterator[str]:
    headers = {"x-api-key": cfg.anthropic_api_key, "anthropic-version": "2023-06-01"}
    body = {"model": cfg.anthropic_model, "max_tokens": cfg.max_tokens, "system": system,
            "messages": messages, "stream": True}
    for event in _sse(_post_stream(cfg.anthropic_url, body, headers, cfg.timeout)):
        kind = event.get("type")
        if kind == "error":
            raise ModelError(str((event.get("error") or {}).get("message", event)))
        if kind == "content_block_delta" and (event.get("delta") or {}).get("type") == "text_delta":
            yield event["delta"].get("text", "")


def _bedrock(cfg: ModelConfig, system: str, messages: list[dict]) -> Iterator[str]:
    try:
        import boto3
    except ImportError:
        raise ModelError("Für Bedrock fehlt das Paket boto3 (pip install boto3).") from None
    try:
        client = boto3.client("bedrock-runtime", region_name=cfg.bedrock_region)
        response = client.converse_stream(
            modelId=cfg.bedrock_model_id,
            system=[{"text": system}],
            messages=[{"role": m["role"], "content": [{"text": m["content"]}]} for m in messages],
            inferenceConfig={"maxTokens": cfg.max_tokens})
        for event in response["stream"]:
            text = (event.get("contentBlockDelta") or {}).get("delta", {}).get("text")
            if text:
                yield text
    except ModelError:
        raise
    except Exception as err:  # boto-Fehler haben viele Klassen; die Meldung genügt
        raise ModelError(f"Bedrock meldet: {err}") from None


def stream_answer(cfg: ModelConfig, system: str, messages: list[dict]) -> Iterator[str]:
    """Liefert die Antwort des Modells stückweise. Wirft ModelError, wenn es nicht klappt."""
    missing = cfg.problems()
    if missing:
        raise ModelError(" ".join(missing))
    if cfg.provider == "lokal":
        yield from _local(cfg, system, messages)
    elif cfg.provider == "anthropic":
        yield from _anthropic(cfg, system, messages)
    elif cfg.provider == "bedrock":
        yield from _bedrock(cfg, system, messages)
    else:
        raise ModelError("Es ist kein Sprachmodell eingestellt.")
