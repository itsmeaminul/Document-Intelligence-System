"""LLM providers behind one interface. All return a dict matching LLM_SCHEMA, or raise LLMError.

Providers: gemini, openai (any OpenAI-compatible endpoint), anthropic, ollama. A provider is built from an
LLMConfig (see app/llm_config.py), which merges the .env defaults with an optional override saved in the UI.
"""
import copy
import json
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from .schema import LLM_SCHEMA

SYSTEM_PROMPT = """You extract data from a single invoice. Rules:
- Use ONLY information that is literally present in the text. Never guess or infer.
- If a field is absent or you are not sure, return null for it.
- Dates must be ISO format YYYY-MM-DD. Currency must be an ISO 4217 code (e.g. USD).
- Numbers must be plain numbers without currency symbols or thousands separators.
- supplier_name is the party issuing the invoice; customer_name is the party being billed.
- line_items: one entry per purchased item; leave the list empty if there are none.
- The text may contain OCR errors; copy values exactly as they appear."""

RETRY_STATUS = {429, 500, 502, 503, 504}


class LLMError(Exception):
    pass


@dataclass
class LLMConfig:
    provider: str                 # gemini | openai | anthropic | ollama
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    thinking: str = "low"         # Gemini 3.x only
    timeout: int = 60


def standard_schema(node=None):
    """LLM_SCHEMA uses OpenAPI-style `nullable`; other providers want plain JSON Schema (type: [x, "null"])."""
    node = copy.deepcopy(LLM_SCHEMA) if node is None else node
    if isinstance(node, dict):
        if node.pop("nullable", False) and isinstance(node.get("type"), str):
            node["type"] = [node["type"], "null"]
        for k, v in list(node.items()):
            node[k] = standard_schema(v)
    elif isinstance(node, list):
        return [standard_schema(v) for v in node]
    return node


def parse_json_object(raw: str) -> dict:
    """Models sometimes wrap JSON in ``` fences or in a one-element list."""
    t = raw.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I)
    try:
        data = json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)          # last resort: first {...} block
        if not m:
            raise
        data = json.loads(m.group(0))
    if isinstance(data, list):
        data = next((x for x in data if isinstance(x, dict)), {})
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


class LLMProvider(ABC):
    name = "base"

    tries = 4                     # attempts per call (429/5xx/network backoff); the Settings test uses 1

    def __init__(self, cfg: LLMConfig):
        self.cfg = cfg

    @abstractmethod
    def extract(self, text: str) -> dict: ...

    # -- shared plumbing -------------------------------------------------------------------------
    def _clean(self, msg: str) -> str:
        """Never let the API key reach an error message, a log or the database."""
        k = self.cfg.api_key
        return msg.replace(k, "***") if k else msg

    def _post(self, url: str, body: dict, headers: dict, retry=True) -> httpx.Response:
        """POST with backoff on 429/5xx and network errors. Returns the final response (any status)."""
        delay, tries = 2.0, self.tries if retry else 1
        for attempt in range(tries):
            try:
                r = httpx.post(url, json=body, headers=headers, timeout=self.cfg.timeout)
            except httpx.HTTPError as e:
                if attempt == tries - 1:
                    raise LLMError(self._clean(f"{self.name} network error: {e}")) from e
            else:
                if r.status_code not in RETRY_STATUS or attempt == tries - 1:
                    return r
            time.sleep(delay)
            delay *= 2
        raise LLMError(f"{self.name}: retries exhausted")

    def _fail(self, r: httpx.Response) -> LLMError:
        return LLMError(self._clean(f"{self.name} HTTP {r.status_code}: {r.text[:200]}"))

    def _usable(self, parse, what: str):
        try:
            return parse()
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise LLMError(self._clean(f"{self.name} returned an unusable response ({what}): {e}")) from e


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, cfg: LLMConfig):
        if not cfg.api_key:
            raise LLMError("Gemini API key is not set")
        super().__init__(cfg)

    def extract(self, text: str) -> dict:
        c = self.cfg
        url = f"{(c.base_url or 'https://generativelanguage.googleapis.com').rstrip('/')}/v1beta/models/{c.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": f"Invoice text:\n\n{text}"}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": LLM_SCHEMA},
        }
        if c.model.startswith("gemini-3"):
            # measured: default thinking made single calls take 25-90 s under load
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": c.thinking}
        r = self._post(url, body, {"x-goog-api-key": c.api_key})
        if r.status_code != 200:
            raise self._fail(r)
        return self._usable(lambda: parse_json_object(
            "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])), "json")


class OpenAICompatibleProvider(LLMProvider):
    """Chat Completions API: OpenAI, Groq, OpenRouter, Together, DeepSeek, Mistral, LM Studio, vLLM, llama.cpp, ..."""
    name = "openai"

    def __init__(self, cfg: LLMConfig):
        if not cfg.base_url:
            raise LLMError("base URL is not set")
        super().__init__(cfg)

    def extract(self, text: str) -> dict:
        c = self.cfg
        url = f"{c.base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {c.api_key}"} if c.api_key else {}
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Invoice text:\n\n{text}"}]
        base = {"model": c.model, "temperature": 0, "messages": messages}
        # Not every compatible server supports json_schema; fall back to json_object, then to plain text + prompt.
        formats = [
            {"type": "json_schema", "json_schema": {"name": "invoice", "schema": standard_schema()}},
            {"type": "json_object"},
            None,
        ]
        last: httpx.Response | None = None
        for i, fmt in enumerate(formats):
            body = dict(base)
            if fmt:
                body["response_format"] = fmt
            if fmt is None or fmt["type"] == "json_object":
                body["messages"] = messages[:1] + [{"role": "user", "content":
                    messages[1]["content"] + "\n\nReply with ONLY a JSON object with keys: "
                    + ", ".join(LLM_SCHEMA["properties"]) + "."}]
            r = self._post(url, body, headers)
            if r.status_code == 200:
                return self._usable(lambda: parse_json_object(r.json()["choices"][0]["message"]["content"]), "json")
            last = r
            if r.status_code not in (400, 422) or i == len(formats) - 1:   # only a format rejection is worth retrying
                break
        raise self._fail(last)


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, cfg: LLMConfig):
        if not cfg.api_key:
            raise LLMError("Anthropic API key is not set")
        super().__init__(cfg)

    def extract(self, text: str) -> dict:
        c = self.cfg
        url = f"{(c.base_url or 'https://api.anthropic.com').rstrip('/')}/v1/messages"
        body = {
            "model": c.model, "max_tokens": 4096, "temperature": 0, "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": f"Invoice text:\n\n{text}"}],
            # forced tool call = schema-constrained JSON
            "tools": [{"name": "record_invoice", "description": "Record the extracted invoice fields.",
                       "input_schema": standard_schema()}],
            "tool_choice": {"type": "tool", "name": "record_invoice"},
        }
        r = self._post(url, body, {"x-api-key": c.api_key, "anthropic-version": "2023-06-01"})
        if r.status_code != 200:
            raise self._fail(r)

        def parse():
            block = next(b for b in r.json()["content"] if b.get("type") == "tool_use")
            if not isinstance(block["input"], dict):
                raise ValueError("tool input is not an object")
            return block["input"]
        return self._usable(parse, "tool call")


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, cfg: LLMConfig):
        if not cfg.base_url:
            raise LLMError("Ollama URL is not set")
        cfg.timeout *= 4                      # local models on CPU are slow
        super().__init__(cfg)
        # People paste the OpenAI-style URL (http://host:11434/v1). The native API lives at the root.
        root = cfg.base_url.strip().rstrip("/")
        for suffix in ("/v1", "/api"):
            if root.endswith(suffix):
                root = root[: -len(suffix)]
        self.root = root

    def extract(self, text: str) -> dict:
        c = self.cfg
        body = {
            "model": c.model, "stream": False, "format": LLM_SCHEMA, "options": {"temperature": 0},
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": f"Invoice text:\n\n{text}"}],
        }
        r = self._post(f"{self.root}/api/chat", body, {}, retry=False)
        if r.status_code != 200:
            raise self._fail(r)
        return self._usable(lambda: parse_json_object(r.json()["message"]["content"]), "json")


PROVIDER_CLASSES = {"gemini": GeminiProvider, "openai": OpenAICompatibleProvider,
                    "anthropic": AnthropicProvider, "ollama": OllamaProvider}


def build_provider(cfg: LLMConfig) -> LLMProvider:
    """Raises LLMError when the config is incomplete (e.g. a missing API key)."""
    cls = PROVIDER_CLASSES.get(cfg.provider)
    if cls is None:
        raise LLMError(f"unknown provider {cfg.provider!r}")
    if not cfg.model:
        raise LLMError("model is not set")
    return cls(cfg)


def get_provider(s) -> LLMProvider | None:
    """Provider from the .env defaults only. None means rules-only; a misconfigured one degrades to rules."""
    from app.llm_config import default_config
    cfg = default_config(s)
    try:
        return build_provider(cfg) if cfg else None
    except LLMError:
        return None
