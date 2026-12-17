"""LLM providers behind one interface. All return a dict matching LLM_SCHEMA, or raise LLMError."""
import json
import time
from abc import ABC, abstractmethod

import httpx

from app.config import Settings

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


class LLMProvider(ABC):
    name = "base"

    @abstractmethod
    def extract(self, text: str) -> dict: ...


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, s: Settings):
        if not s.gemini_api_key:
            raise LLMError("GEMINI_API_KEY is not set")
        self.key, self.model, self.timeout = s.gemini_api_key, s.gemini_model, s.llm_timeout_s
        self.thinking = s.gemini_thinking

    def extract(self, text: str) -> dict:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": f"Invoice text:\n\n{text}"}]}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": LLM_SCHEMA,
            },
        }
        if self.model.startswith("gemini-3"):
            # measured: default thinking made single calls take 25-90 s under load
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": self.thinking}
        delay = 2.0
        for attempt in range(4):
            try:
                r = httpx.post(url, json=body, headers={"x-goog-api-key": self.key}, timeout=self.timeout)
            except httpx.HTTPError as e:
                if attempt == 3:
                    raise LLMError(f"gemini network error: {e}") from e
            else:
                if r.status_code == 200:
                    try:
                        parts = r.json()["candidates"][0]["content"]["parts"]
                        data = json.loads("".join(p.get("text", "") for p in parts))
                        if isinstance(data, list):          # some models wrap the object in a list
                            data = next((x for x in data if isinstance(x, dict)), {})
                        if not isinstance(data, dict):
                            raise ValueError("not a JSON object")
                        return data
                    except (KeyError, IndexError, ValueError) as e:
                        raise LLMError(f"gemini returned an unusable response: {e}") from e
                if r.status_code not in RETRY_STATUS or attempt == 3:
                    # never include the key in errors; the URL carries none, the key is in a header
                    raise LLMError(f"gemini HTTP {r.status_code}: {r.text[:200]}")
            time.sleep(delay)
            delay *= 2
        raise LLMError("gemini: retries exhausted")


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, s: Settings):
        self.url, self.model, self.timeout = s.ollama_url.rstrip("/"), s.ollama_model, s.llm_timeout_s * 4

    def extract(self, text: str) -> dict:
        body = {
            "model": self.model,
            "stream": False,
            "format": LLM_SCHEMA,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Invoice text:\n\n{text}"},
            ],
        }
        try:
            r = httpx.post(f"{self.url}/api/chat", json=body, timeout=self.timeout)
            r.raise_for_status()
            return json.loads(r.json()["message"]["content"])
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise LLMError(f"ollama error: {e}") from e


def get_provider(s: Settings) -> LLMProvider | None:
    """None means rules-only. A misconfigured provider degrades to rules rather than failing."""
    try:
        if s.llm_provider == "gemini":
            return GeminiProvider(s)
        if s.llm_provider == "ollama":
            return OllamaProvider(s)
    except LLMError:
        return None
    return None
