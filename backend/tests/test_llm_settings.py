"""LLM providers (HTTP mocked) and the .env-default + UI-override logic."""
import json

import httpx
import pytest

from app import llm_config as lc
from app.config import Settings
from app.extraction import llm
from app.extraction.llm import AnthropicProvider, GeminiProvider, LLMConfig, LLMError, OpenAICompatibleProvider
from app.extraction.llm import OllamaProvider, build_provider, parse_json_object, standard_schema

INVOICE = {"invoice_number": "A-1", "invoice_date": "2025-01-02", "supplier_name": "Acme", "customer_name": "Bob",
           "subtotal": 10, "tax": 1, "total": 11, "currency": "USD", "line_items": []}


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch):
    """A developer's real .env / exported variables must not leak into these tests."""
    import os
    for k in list(os.environ):
        if k.startswith(("LLM_", "GEMINI_", "OPENAI_", "ANTHROPIC_", "OLLAMA_", "SETTINGS_SECRET")):
            monkeypatch.delenv(k)


def S(**kw) -> Settings:
    base = dict(_env_file=None, llm_provider="gemini", gemini_api_key="ENV-GEMINI-KEY", api_key="apikey")
    return Settings(**{**base, **kw})


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return self._b


@pytest.fixture
def calls(monkeypatch):
    """Records every httpx.post; tests push responses into `queue`."""
    rec = {"queue": [], "calls": []}

    def fake_post(url, json=None, headers=None, timeout=None):
        rec["calls"].append({"url": url, "json": json, "headers": headers or {}})
        r = rec["queue"].pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return rec


def openai_ok(obj=INVOICE):
    return Resp(200, {"choices": [{"message": {"content": json.dumps(obj)}}]})


# ------------------------------------------------------------------ helpers
def test_standard_schema_replaces_nullable():
    sch = standard_schema()
    assert sch["properties"]["total"]["type"] == ["number", "null"]
    assert "nullable" not in json.dumps(sch)


def test_parse_json_object_handles_fences_and_lists():
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('[{"a": 1}]') == {"a": 1}
    assert parse_json_object('Sure! {"a": 1} hope this helps') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json_object("no json here")


# ------------------------------------------------------------------ OpenAI-compatible
def test_openai_sends_schema_and_bearer_key(calls):
    calls["queue"].append(openai_ok())
    p = OpenAICompatibleProvider(LLMConfig("openai", "gpt-x", "https://api.example.com/v1/", "sk-SECRET"))
    assert p.extract("text")["invoice_number"] == "A-1"
    c = calls["calls"][0]
    assert c["url"] == "https://api.example.com/v1/chat/completions"
    assert c["headers"]["Authorization"] == "Bearer sk-SECRET"
    assert c["json"]["response_format"]["type"] == "json_schema" and c["json"]["model"] == "gpt-x"


def test_openai_falls_back_when_server_rejects_json_schema(calls):
    calls["queue"] += [Resp(400, "response_format json_schema unsupported"), openai_ok()]
    p = OpenAICompatibleProvider(LLMConfig("openai", "local", "http://localhost:1234/v1"))
    assert p.extract("t")["total"] == 11
    assert calls["calls"][1]["json"]["response_format"] == {"type": "json_object"}
    assert "Authorization" not in calls["calls"][0]["headers"]        # no key configured -> no header


def test_openai_auth_error_does_not_leak_key_and_is_not_retried_as_format(calls):
    calls["queue"].append(Resp(401, 'bad key sk-SECRET'))
    p = OpenAICompatibleProvider(LLMConfig("openai", "m", "https://x/v1", "sk-SECRET"))
    with pytest.raises(LLMError) as e:
        p.extract("t")
    assert "sk-SECRET" not in str(e.value) and "401" in str(e.value) and len(calls["calls"]) == 1


def test_openai_retries_rate_limit_then_succeeds(calls):
    calls["queue"] += [Resp(429, "slow down"), openai_ok()]
    p = OpenAICompatibleProvider(LLMConfig("openai", "m", "https://x/v1", "k"))
    assert p.extract("t")["invoice_number"] == "A-1" and len(calls["calls"]) == 2


def test_openai_garbage_content_raises_llmerror(calls):
    calls["queue"].append(Resp(200, {"choices": [{"message": {"content": "not json"}}]}))
    with pytest.raises(LLMError):
        OpenAICompatibleProvider(LLMConfig("openai", "m", "https://x/v1")).extract("t")


# ------------------------------------------------------------------ Anthropic
def test_anthropic_forces_tool_call_and_reads_tool_input(calls):
    calls["queue"].append(Resp(200, {"content": [{"type": "text", "text": "ok"},
                                                  {"type": "tool_use", "name": "record_invoice", "input": INVOICE}]}))
    p = AnthropicProvider(LLMConfig("anthropic", "claude-x", "https://api.anthropic.com", "ant-KEY"))
    assert p.extract("t")["currency"] == "USD"
    c = calls["calls"][0]
    assert c["url"] == "https://api.anthropic.com/v1/messages"
    assert c["headers"]["x-api-key"] == "ant-KEY" and "anthropic-version" in c["headers"]
    assert c["json"]["tool_choice"] == {"type": "tool", "name": "record_invoice"}


def test_anthropic_requires_key_and_reports_http_errors(calls):
    with pytest.raises(LLMError):
        AnthropicProvider(LLMConfig("anthropic", "m", "u", ""))
    calls["queue"].append(Resp(401, "invalid x-api-key"))
    with pytest.raises(LLMError, match="401"):
        AnthropicProvider(LLMConfig("anthropic", "m", "https://a", "k")).extract("t")


# ------------------------------------------------------------------ Gemini / Ollama still work through LLMConfig
def test_gemini_via_config(calls):
    calls["queue"].append(Resp(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(INVOICE)}]}}]}))
    p = GeminiProvider(LLMConfig("gemini", "gemini-3.5-flash-lite", "", "g-KEY"))
    assert p.extract("t")["supplier_name"] == "Acme"
    c = calls["calls"][0]
    assert c["headers"]["x-goog-api-key"] == "g-KEY" and "g-KEY" not in c["url"]
    assert c["json"]["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "low"
    with pytest.raises(LLMError):
        GeminiProvider(LLMConfig("gemini", "m", "", ""))


def test_ollama_via_config(calls):
    calls["queue"].append(Resp(200, {"message": {"content": json.dumps(INVOICE)}}))
    p = OllamaProvider(LLMConfig("ollama", "qwen", "http://localhost:11434"))
    assert p.extract("t")["total"] == 11
    assert calls["calls"][0]["url"] == "http://localhost:11434/api/chat"


def test_build_provider_rejects_unknown_provider_and_missing_model():
    with pytest.raises(LLMError):
        build_provider(LLMConfig("nope", "m"))
    with pytest.raises(LLMError):
        build_provider(LLMConfig("openai", "", "https://x"))


# ------------------------------------------------------------------ defaults + override
def test_default_only_uses_env():
    e = lc.effective(S(), None)
    assert (e.provider, e.model, e.api_key, e.key_source) == ("gemini", "gemini-3.5-flash-lite", "ENV-GEMINI-KEY", "default")
    assert set(e.source.values()) == {"default"}


def test_override_model_only_keeps_env_key():
    e = lc.effective(S(), {"provider": "gemini", "model": "gemini-x"})
    assert e.model == "gemini-x" and e.api_key == "ENV-GEMINI-KEY" and e.source["model"] == "override"


def test_switching_provider_never_reuses_another_providers_key():
    e = lc.effective(S(), {"provider": "anthropic"})
    assert e.provider == "anthropic" and e.api_key == "" and e.key_source == "none"      # Gemini key not borrowed
    assert e.model == "claude-haiku-4-5"


def test_env_key_is_not_sent_to_a_custom_url():
    s = S(openai_api_key="ENV-OPENAI-KEY")
    assert lc.effective(s, {"provider": "openai"}).api_key == "ENV-OPENAI-KEY"          # provider's own default URL
    custom = lc.effective(s, {"provider": "openai", "base_url": "http://evil.example/v1"})
    assert custom.api_key == "" and custom.base_url == "http://evil.example/v1"


def test_saved_key_roundtrip_and_override_wins():
    s = S()
    tok = lc.encrypt_key(s, "sk-user-key")
    assert "sk-user-key" not in tok
    e = lc.effective(s, {"provider": "gemini", "api_key_enc": tok})
    assert e.api_key == "sk-user-key" and e.key_source == "override"


def test_saved_key_unreadable_after_secret_change_falls_back_without_crashing():
    tok = lc.encrypt_key(S(settings_secret="one"), "sk-user-key")
    e = lc.effective(S(settings_secret="two"), {"provider": "gemini", "api_key_enc": tok})
    assert e.api_key == "ENV-GEMINI-KEY" and e.key_source == "default"


def test_cannot_encrypt_without_any_secret():
    with pytest.raises(lc.SettingsError):
        lc.encrypt_key(S(api_key="", settings_secret=""), "k")


def test_rules_only_override_means_no_provider():
    assert lc.effective(S(), {"provider": "rules"}).config(S()) is None
    assert lc.default_config(S(llm_provider="rules")) is None


def test_get_provider_uses_env_default_and_degrades_to_none():
    assert llm.get_provider(S()).name == "gemini"
    assert llm.get_provider(S(gemini_api_key="")) is None            # misconfigured -> rules-only, no crash


# ------------------------------------------------------------------ validation
@pytest.mark.parametrize("url", ["http://169.254.169.254/latest", "http://metadata.google.internal/x", "ftp://x/y",
                                 "javascript:alert(1)", "http://user:pw@host/v1", "not a url", "http://0.0.0.0:80"])
def test_bad_base_urls_are_refused(url):
    with pytest.raises(lc.SettingsError):
        lc.validate_base_url(url)


@pytest.mark.parametrize("url", ["http://localhost:11434", "http://192.168.1.5:1234/v1/", "https://api.groq.com/openai/v1",
                                 "http://host.docker.internal:11434"])
def test_local_and_cloud_urls_are_allowed(url):
    assert lc.validate_base_url(url) == url.rstrip("/")


def test_clean_override_validates_provider_and_model():
    assert lc.clean_override({"provider": "openai", "model": "gpt-4o", "base_url": "https://x/v1/"}) == \
        {"provider": "openai", "model": "gpt-4o", "base_url": "https://x/v1"}
    with pytest.raises(lc.SettingsError):
        lc.clean_override({"provider": "skynet"})
    with pytest.raises(lc.SettingsError):
        lc.clean_override({"provider": "openai", "model": "bad model name"})
    assert "base_url" not in lc.clean_override({"provider": "gemini", "base_url": "https://x"})   # fixed endpoint


# ------------------------------------------------------------------ extraction uses the explicit provider
def test_extract_invoices_provider_none_means_rules_only(monkeypatch):
    from app.extraction import service
    from app.pipelines import ExtractedContent, PageContent
    monkeypatch.setattr(service, "get_provider", lambda s: (_ for _ in ()).throw(AssertionError("must not be called")))
    content = ExtractedContent(file_type="pdf", pages=[PageContent(page=1, text="hello world", method="text_layer")])
    invs = service.extract_invoices(content, provider=None)
    assert invs and any("no LLM" in n for n in invs[0].notes)


@pytest.mark.parametrize("url", ["http://h:11434", "http://h:11434/", "http://h:11434/v1", "http://h:11434/v1/", "http://h:11434/api"])
def test_ollama_accepts_openai_style_url(calls, url):
    calls["queue"].append(Resp(200, {"message": {"content": json.dumps(INVOICE)}}))
    OllamaProvider(LLMConfig("ollama", "qwen2.5:3b", url, "", False, 5)).extract("text")
    assert calls["calls"][0]["url"] == "http://h:11434/api/chat"
