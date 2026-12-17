"""LLM configuration: .env defaults + an optional override saved from the Settings page.

Effective value of each field = override if set, else the .env default for the chosen provider.
Safety rules:
  * saved API keys are encrypted at rest (Fernet; key derived from SETTINGS_SECRET, else API_KEY) and never
    returned by the API (only "set" and the last 4 characters);
  * an .env key is only ever sent to that provider's own default URL, never to a URL typed in the UI;
  * a saved key is dropped when the provider or URL changes, so it cannot be sent to a different host.
"""
import base64
import hashlib
import ipaddress
import json
from dataclasses import dataclass
from urllib.parse import urlparse

from app.config import Settings
from app.extraction.llm import LLMConfig, LLMError, LLMProvider, build_provider

KEY = "llm"
PROVIDERS = {
    "gemini": {"label": "Google Gemini", "needs_key": True, "needs_url": False, "local": False},
    "openai": {"label": "OpenAI-compatible (OpenAI, Groq, OpenRouter, LM Studio, vLLM…)", "needs_key": False,
               "needs_url": True, "local": False},
    "anthropic": {"label": "Anthropic (Claude)", "needs_key": True, "needs_url": False, "local": False},
    "ollama": {"label": "Ollama (local)", "needs_key": False, "needs_url": True, "local": True},
    "rules": {"label": "Rules only (no LLM)", "needs_key": False, "needs_url": False, "local": True},
}


class SettingsError(ValueError):
    pass


# ----------------------------------------------------------------------------- .env defaults
def provider_defaults(s: Settings, provider: str) -> dict:
    """The .env values for one provider: model, base_url, api_key."""
    if provider == "gemini":
        return {"model": s.gemini_model, "base_url": "https://generativelanguage.googleapis.com", "api_key": s.gemini_api_key}
    if provider == "openai":
        return {"model": s.openai_model, "base_url": s.openai_base_url, "api_key": s.openai_api_key}
    if provider == "anthropic":
        return {"model": s.anthropic_model, "base_url": s.anthropic_base_url, "api_key": s.anthropic_api_key}
    if provider == "ollama":
        return {"model": s.ollama_model, "base_url": s.ollama_url, "api_key": ""}
    return {"model": "", "base_url": "", "api_key": ""}


def default_provider_name(s: Settings) -> str:
    return s.llm_provider if s.llm_provider in PROVIDERS else "rules"


def _config(s: Settings, provider: str, model: str, base_url: str, api_key: str) -> LLMConfig | None:
    if provider == "rules":
        return None
    return LLMConfig(provider=provider, model=model, base_url=base_url, api_key=api_key,
                     thinking=s.gemini_thinking, timeout=s.llm_timeout_s)


def default_config(s: Settings) -> LLMConfig | None:
    p = default_provider_name(s)
    d = provider_defaults(s, p)
    return _config(s, p, d["model"], d["base_url"], d["api_key"])


# ----------------------------------------------------------------------------- encryption
def _fernet(s: Settings):
    from cryptography.fernet import Fernet
    secret = s.settings_secret or s.api_key
    if not secret:
        raise SettingsError("set SETTINGS_SECRET (or API_KEY) in .env before saving an API key")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("docintel-llm|" + secret).encode()).digest()))


def encrypt_key(s: Settings, key: str) -> str:
    return _fernet(s).encrypt(key.encode()).decode()


def decrypt_key(s: Settings, token: str) -> str:
    from cryptography.fernet import InvalidToken
    try:
        return _fernet(s).decrypt(token.encode()).decode()
    except (InvalidToken, SettingsError):
        return ""                       # secret changed: treat as "no saved key", never crash a job


def encryption_source(s: Settings) -> str:
    return "SETTINGS_SECRET" if s.settings_secret else ("API_KEY" if s.api_key else "none")


# ----------------------------------------------------------------------------- storage
def _ensure(session):
    from sqlalchemy import text
    session.execute(text("CREATE TABLE IF NOT EXISTS app_settings (key text PRIMARY KEY, value jsonb NOT NULL, "
                         "updated_at timestamptz NOT NULL DEFAULT now())"))


def load_override(session) -> dict | None:
    from sqlalchemy import text
    _ensure(session)
    row = session.execute(text("SELECT value, updated_at FROM app_settings WHERE key=:k"), {"k": KEY}).first()
    if not row:
        return None
    v = dict(row[0])
    v["updated_at"] = row[1].isoformat()
    return v


def save_override(session, value: dict) -> None:
    from sqlalchemy import text
    _ensure(session)
    session.execute(text("INSERT INTO app_settings(key,value) VALUES (:k, CAST(:v AS jsonb)) "
                         "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()"),
                    {"k": KEY, "v": json.dumps(value)})


def delete_override(session) -> None:
    from sqlalchemy import text
    _ensure(session)
    session.execute(text("DELETE FROM app_settings WHERE key=:k"), {"k": KEY})


# ----------------------------------------------------------------------------- validation
BLOCKED_HOSTS = {"metadata.google.internal", "metadata"}


def validate_base_url(url: str) -> str:
    """http(s) only; cloud-metadata addresses are refused. Localhost/private hosts stay allowed (local LLMs)."""
    url = url.strip()
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise SettingsError("base URL must start with http:// or https://")
    host = u.hostname.lower()
    if host in BLOCKED_HOSTS:
        raise SettingsError("this host is not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None                       # a hostname, not a literal IP
    if ip is not None and (ip.is_link_local or ip.is_unspecified or ip.is_multicast):
        raise SettingsError("this address is not allowed")
    if u.username or u.password:
        raise SettingsError("do not put credentials in the URL; use the API key field")
    return url.rstrip("/")


def clean_override(p: dict) -> dict:
    provider = (p.get("provider") or "").strip()
    if provider not in PROVIDERS:
        raise SettingsError(f"provider must be one of: {', '.join(PROVIDERS)}")
    out = {"provider": provider}
    model = (p.get("model") or "").strip()
    if model:
        if len(model) > 200 or any(c.isspace() for c in model):
            raise SettingsError("invalid model name")
        out["model"] = model
    if (p.get("base_url") or "").strip() and PROVIDERS[provider]["needs_url"]:
        out["base_url"] = validate_base_url(p["base_url"])
    return out


# ----------------------------------------------------------------------------- effective config
@dataclass
class Effective:
    provider: str
    model: str
    base_url: str
    api_key: str
    source: dict            # field -> "override" | "default"
    key_source: str         # override | default | none

    def config(self, s: Settings) -> LLMConfig | None:
        return _config(s, self.provider, self.model, self.base_url, self.api_key)


def effective(s: Settings, override: dict | None) -> Effective:
    o = override or {}
    default_p = default_provider_name(s)
    provider = o.get("provider") or default_p
    d = provider_defaults(s, provider)
    model = o.get("model") or d["model"]
    base_url = o.get("base_url") or d["base_url"]
    src = {"provider": "override" if o.get("provider") and o["provider"] != default_p else "default",
           "model": "override" if o.get("model") else "default",
           "base_url": "override" if o.get("base_url") else "default"}
    key, key_source = "", "none"
    if o.get("api_key_enc"):
        key = decrypt_key(s, o["api_key_enc"])
        key_source = "override" if key else "none"
    if not key and d["api_key"] and base_url == d["base_url"]:
        key, key_source = d["api_key"], "default"      # .env key only goes to that provider's own default URL
    return Effective(provider, model, base_url, key, src, key_source)


def resolve_provider(s: Settings) -> LLMProvider | None:
    """What the worker uses for one document: None = rules-only (or a config that cannot be built).
    Uses its own short transaction so a settings-table problem cannot poison the caller's."""
    from app.db import session
    try:
        with session() as db:
            override = load_override(db)
        cfg = effective(s, override).config(s)
        return build_provider(cfg) if cfg else None
    except LLMError:
        return None
    except Exception:                    # a settings-table problem must not take document processing down
        return None
