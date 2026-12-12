"""Gemini yedek model zinciri testleri (sahte API hatalarıyla, gerçek istek atılmaz)."""

import pytest
from google.genai import errors, types

from agent.llm_providers import GeminiProvider, LLMError


def _ok(text="hi"):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text=text)]))])


def _err(code, message):
    return errors.ClientError(code, {"error": {"code": code, "message": message, "status": "X"}})


def _provider(behaviour, monkeypatch):
    p = GeminiProvider("model-a", "dummy-key", fallback_models=["model-b", "model-c"])
    calls = []

    def fake_generate_content(model, contents, config):
        calls.append(model)
        result = behaviour(model)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(p.client.models, "generate_content", fake_generate_content)
    monkeypatch.setattr("time.sleep", lambda s: None)
    p.configure("system", [])
    p.add_user_message("hello")
    return p, calls


def test_daily_quota_switches_to_next_model_without_retrying(monkeypatch):
    daily = _err(429, "Generate content requests per day limit exceeded on Free Tier.")
    p, calls = _provider(lambda m: daily if m == "model-a" else _ok("from b"), monkeypatch)
    turn = p.step()
    assert turn.text == "from b"
    assert calls == ["model-a", "model-b"]          # günlük kotada beklemeden geçiş
    assert p.model == "model-b"                       # sonraki istekler de model-b ile
    assert "model-a → model-b" in p.drain_notices()[0]


def test_transient_error_is_retried_then_falls_back(monkeypatch):
    busy = _err(503, "This model is currently experiencing high demand.")
    p, calls = _provider(lambda m: busy if m in ("model-a", "model-b") else _ok("from c"), monkeypatch)
    assert p.step().text == "from c"
    assert calls == ["model-a"] * 3 + ["model-b"] * 3 + ["model-c"]  # 2 tekrar + geçiş


def test_all_models_exhausted_raises_llm_error(monkeypatch):
    daily = _err(429, "requests per day limit exceeded")
    p, _ = _provider(lambda m: daily, monkeypatch)
    with pytest.raises(LLMError, match="free daily quota"):
        p.step()


def test_new_request_returns_to_primary_unless_daily_quota(monkeypatch):
    busy = _err(503, "high demand")
    state = {"busy": True}
    p, calls = _provider(lambda m: busy if (m == "model-a" and state["busy"]) else _ok(m), monkeypatch)
    assert p.step().text == "model-b"          # geçici hata -> model-b
    state["busy"] = False
    p.begin_request()                           # yeni istek
    assert p.model == "model-a"                 # tekrar en güçlü modelden başlar

    daily = _err(429, "requests per day limit exceeded")
    p2, _ = _provider(lambda m: daily if m == "model-a" else _ok(m), monkeypatch)
    p2.step()
    p2.begin_request()
    assert p2.model == "model-b"                # günlük kotası dolan model atlanır
