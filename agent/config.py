"""Ayarlar: .env dosyasından okunur. API anahtarları ASLA koda yazılmaz."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from .llm_providers import ClaudeProvider, GeminiProvider, LLMError, LLMProvider

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Varsayılanlar: her model ücretsiz katmanda AYRI günlük kotaya sahip (test edildi, Aralık 2026).
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_GEMINI_FALLBACKS = "gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite"
DEFAULT_GEMINI_PLANNER = "gemini-3.5-flash-lite"


@dataclass
class Settings:
    provider: str
    gemini_model: str
    claude_model: str
    max_steps: int
    tool_timeout_s: float
    gemini_fallbacks: list[str] = field(default_factory=list)
    gemini_planner: str | None = None


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def load_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env")  # her zaman proje kökündeki .env (komut hangi klasörden çalışırsa çalışsın)
    return Settings(
        provider=os.getenv("LLM_PROVIDER", "gemini").strip().lower(),
        gemini_model=os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip(),
        gemini_fallbacks=_csv(os.getenv("GEMINI_FALLBACK_MODELS", DEFAULT_GEMINI_FALLBACKS)),
        gemini_planner=os.getenv("GEMINI_PLANNER_MODEL", DEFAULT_GEMINI_PLANNER).strip() or None,
        claude_model=os.getenv("CLAUDE_MODEL", "claude-opus-5-5").strip(),
        max_steps=int(os.getenv("MAX_STEPS", "8")),
        tool_timeout_s=float(os.getenv("TOOL_TIMEOUT", "30")),
    )


def make_provider(s: Settings) -> LLMProvider:
    if s.provider == "gemini":
        return GeminiProvider(model=s.gemini_model, api_key=os.getenv("GEMINI_API_KEY", "").strip(),
                              fallback_models=s.gemini_fallbacks, planner_model=s.gemini_planner)
    if s.provider == "claude":
        return ClaudeProvider(model=s.claude_model)
    raise LLMError(f"Unknown LLM_PROVIDER '{s.provider}'. Use 'gemini' or 'claude'.")
