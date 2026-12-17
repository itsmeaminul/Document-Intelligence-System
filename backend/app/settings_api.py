"""REST endpoints for the LLM settings page (all behind the same API-key dependency as the rest of the API)."""
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import get_settings
from app.db import session
from app.extraction.llm import LLMError, build_provider
from app.llm_config import (PROVIDERS, SettingsError, clean_override, delete_override, effective, encryption_source,
                            encrypt_key, load_override, provider_defaults, save_override, default_provider_name)

router = APIRouter(prefix="/settings/llm", tags=["settings"])
SAMPLE = ("INVOICE\nInvoice No: TEST-001\nDate: 2025-01-15\nFrom: Acme Supplies Ltd\nBill To: Globex Corp\n"
          "1 x Widget @ 10.00 = 10.00\nSubtotal 10.00\nTax 2.50\nTotal 12.50 USD")


class LLMSettingsIn(BaseModel):
    provider: str
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None          # None / "" = keep the saved key (if still valid for this provider + URL)
    clear_api_key: bool = False


def _public(s, override):
    eff = effective(s, override)
    default_p = default_provider_name(s)
    d = provider_defaults(s, default_p)
    hint = None
    if override and override.get("api_key_enc") and eff.key_source == "override":
        hint = "…" + eff.api_key[-4:] if len(eff.api_key) >= 8 else "set"
    catalog = []
    for pid, meta in PROVIDERS.items():
        pd = provider_defaults(s, pid)
        catalog.append({"id": pid, **meta, "default_model": pd["model"], "default_url": pd["base_url"],
                        "default_has_key": bool(pd["api_key"])})
    return {
        "default": {"provider": default_p, "model": d["model"], "base_url": d["base_url"], "has_key": bool(d["api_key"])},
        "override": None if not override else {
            "provider": override.get("provider"), "model": override.get("model"), "base_url": override.get("base_url"),
            "has_key": bool(override.get("api_key_enc")), "updated_at": override.get("updated_at")},
        "effective": {"provider": eff.provider, "model": eff.model, "base_url": eff.base_url,
                      "has_key": bool(eff.api_key), "key_source": eff.key_source, "key_hint": hint,
                      "source": eff.source, "uses_override": bool(override)},
        "providers": catalog,
        "encryption": encryption_source(s),
    }


@router.get("")
def get_llm_settings():
    s = get_settings()
    with session() as db:
        return _public(s, load_override(db))


@router.put("")
def put_llm_settings(body: LLMSettingsIn):
    s = get_settings()
    try:
        new = clean_override(body.model_dump())
    except SettingsError as e:
        raise HTTPException(422, str(e))
    with session() as db:
        old = load_override(db) or {}
        if PROVIDERS[new["provider"]]["needs_key"] or body.api_key or new["provider"] == "openai":
            if body.api_key and body.api_key.strip():
                try:
                    new["api_key_enc"] = encrypt_key(s, body.api_key.strip())
                except SettingsError as e:
                    raise HTTPException(422, str(e))
            elif (not body.clear_api_key and old.get("api_key_enc") and old.get("provider") == new["provider"]
                  and old.get("base_url") == new.get("base_url")):
                new["api_key_enc"] = old["api_key_enc"]      # same provider + URL: keep the saved key
        save_override(db, new)
        return _public(s, load_override(db))


@router.delete("")
def reset_llm_settings():
    s = get_settings()
    with session() as db:
        delete_override(db)
        return _public(s, None)


@router.post("/test")
def test_llm_settings():
    """Runs one tiny extraction with the effective configuration (what the worker would use now)."""
    s = get_settings()
    with session() as db:
        eff = effective(s, load_override(db))
    cfg = eff.config(s)
    if cfg is None:
        return {"ok": True, "provider": "rules", "message": "Rules only: no LLM is called."}
    t0 = time.time()
    try:
        provider = build_provider(cfg)
        provider.tries = 1                      # a test should fail fast, not back off for 15 s
        out = provider.extract(SAMPLE)
    except LLMError as e:
        return {"ok": False, "provider": cfg.provider, "model": cfg.model, "ms": round((time.time() - t0) * 1000),
                "error": str(e)[:300]}
    got = {k: out.get(k) for k in ("invoice_number", "supplier_name", "total", "currency")}
    return {"ok": True, "provider": cfg.provider, "model": cfg.model, "ms": round((time.time() - t0) * 1000),
            "sample_result": got, "looks_right": got.get("invoice_number") == "TEST-001"}
