"""LLM katmanı: ajanın "beyni".

Ajan (agent.py) LLM'le sadece aşağıdaki ortak arayüz üzerinden konuşur (LLMProvider).
Böylece model değiştirmek tek bir ayar meselesi (.env içinde LLM_PROVIDER=gemini|claude).

Her sağlayıcı konuşma geçmişini kendi formatında tutar:
  - Gemini: list[types.Content]  (function_call / function_response parçaları)
  - Claude: list[dict]            (tool_use / tool_result blokları)
Ajanın bu farkları bilmesine gerek yoktur: ToolCall, LLMTurn, ToolResult tipleri ortaktır.

Önemli: LLM tool'u KENDİSİ çalıştırmaz. Sadece "şu tool'u şu argümanlarla çağır" der.
Çağrıyı ajan, MCP client üzerinden yapar ve sonucu add_tool_results() ile LLM'e geri verir.
(Gemini'nin otomatik fonksiyon çağırma özelliği bu yüzden kapalı.)
"""

from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from .mcp_client import ToolInfo
from .schema_utils import clean_schema


# ============================================================ ortak tipler

@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]
    provider_id: str | None = None  # sağlayıcının verdiği orijinal id (Gemini bazen vermez)


@dataclass
class LLMTurn:
    """LLM'in bir adımdaki cevabı."""
    text: str                                   # kullanıcıya yönelik metin (tool çağrısı yoksa final cevap)
    notes: list[str] = field(default_factory=list)       # tool çağrıları arasındaki kısa açıklamalar / düşünce özetleri
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = ""


@dataclass
class ToolResult:
    call: ToolCall
    content: str
    is_error: bool


class LLMError(Exception):
    """LLM API çağrısı başarısız oldu (ağ, kota, geçersiz anahtar vb.)."""


class LLMProvider(ABC):
    name: str = "base"
    model: str = ""

    def __init__(self) -> None:
        self.system_prompt = ""

    @abstractmethod
    def configure(self, system_prompt: str, tools: list[ToolInfo]) -> None:
        """Sistem talimatını ve MCP'den KEŞFEDİLEN tool listesini ayarlar."""

    @abstractmethod
    def reset(self) -> None:
        """Yeni konuşma: geçmişi temizler."""

    @abstractmethod
    def add_user_message(self, text: str) -> None: ...

    @abstractmethod
    def step(self, allow_tools: bool = True) -> LLMTurn:
        """Geçmişi modele gönderir, cevabı geçmişe ekler ve ortak formatta döner."""

    @abstractmethod
    def add_tool_results(self, results: list[ToolResult], extra_text: str | None = None) -> None:
        """Tool sonuçlarını (gözlemleri) geçmişe ekler. extra_text: ajanın modele ek notu."""

    @abstractmethod
    def complete(self, system: str, prompt: str) -> str:
        """Geçmişten bağımsız, tool'suz tek seferlik çağrı (planlama modülü bunu kullanır)."""

    def begin_request(self) -> None:
        """Yeni bir kullanıcı isteği başlıyor (varsayılan: hiçbir şey yapma)."""

    def drain_notices(self) -> list[str]:
        """Sağlayıcının kullanıcıya bildirmek istediği olaylar (ör. yedek modele geçiş). Okununca temizlenir."""
        notices, self._notices = getattr(self, "_notices", []), []
        return notices


# ============================================================ GEMINI

def _retry_seconds(message: str) -> float | None:
    """429 mesajındaki 'Please retry in 12.5s' önerisini okur."""
    import re
    m = re.search(r"retry in ([0-9.]+)s", message)
    return float(m.group(1)) if m else None


class GeminiProvider(LLMProvider):
    """Gemini sağlayıcısı + YEDEK MODEL ZİNCİRİ.

    Ücretsiz katmanda her modelin ayrı bir günlük istek kotası var (ör. 20 istek/gün).
    Bir model günlük kotasını doldurursa, kaldırılmışsa (404) veya sürekli "aşırı yoğun" (503) dönerse
    zincirdeki sıradaki modele geçilir ve aynı istek tekrar gönderilir. Konuşma geçmişi korunur:
    farklı bir Gemini modeli önceki modelin başlattığı tool döngüsüne devam edebiliyor (test edildi).
    Planlama adımı ayrı (hafif) bir modelde çalışabilir, böylece ana modelin kotası korunur.
    """

    name = "gemini"

    def __init__(self, model: str, api_key: str, fallback_models: list[str] | None = None,
                 planner_model: str | None = None, max_retries: int = 2) -> None:
        super().__init__()
        from google import genai
        from google.genai import types

        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set. Create a free key at https://aistudio.google.com/apikey "
                           "and put it in the .env file.")
        self._types = types
        # 60 sn zaman aşımı + SDK'nın kendi tekrar denemesi kapalı (tekrar ve model geçişini biz yönetiyoruz).
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            timeout=60_000, retry_options=types.HttpRetryOptions(attempts=1)))
        self.models = [model] + [m for m in (fallback_models or []) if m and m != model]
        self._model_index = 0
        self.planner_model = planner_model or None
        self.max_retries = max_retries
        self._tools: list[Any] = []
        self.history: list[Any] = []
        self._notices: list[str] = []
        self._exhausted: set[str] = set()  # günlük kotası bugün dolan modeller (bir daha denenmez)

    @property
    def model(self) -> str:  # şu an kullanılan model
        return self.models[self._model_index]

    @property
    def model_chain(self) -> str:
        return " → ".join(self.models)

    def begin_request(self) -> None:
        """Yeni istek: geçici bir hata yüzünden alt modele inildiyse, kotası dolmamış ilk (en güçlü) modele dön."""
        for i, m in enumerate(self.models):
            if m not in self._exhausted:
                self._model_index = i
                return

    def configure(self, system_prompt: str, tools: list[ToolInfo]) -> None:
        t = self._types
        self.system_prompt = system_prompt
        decls = [
            t.FunctionDeclaration(name=tool.name, description=tool.description,
                                  parameters_json_schema=clean_schema(tool.input_schema))
            for tool in tools
        ]
        self._tools = [t.Tool(function_declarations=decls)] if decls else []

    def reset(self) -> None:
        self.history = []

    def add_user_message(self, text: str) -> None:
        t = self._types
        self.history.append(t.Content(role="user", parts=[t.Part(text=text)]))

    def _config(self, system: str, allow_tools: bool, with_tools: bool = True) -> Any:
        t = self._types
        kwargs: dict[str, Any] = {
            "system_instruction": system,
            # Tool'ları biz (MCP üzerinden) çalıştıracağız: SDK'nın otomatik çağırması kapalı.
            "automatic_function_calling": t.AutomaticFunctionCallingConfig(disable=True),
        }
        if with_tools and self._tools:
            kwargs["tools"] = self._tools
            if not allow_tools:
                kwargs["tool_config"] = t.ToolConfig(
                    function_calling_config=t.FunctionCallingConfig(mode="NONE"))
        return t.GenerateContentConfig(**kwargs)

    def _generate(self, contents: Any, config: Any) -> Any:
        """API çağrısı + geçici hatalarda (429 kota, 5xx) üstel bekleme ile tekrar deneme."""
        """API çağrısı + hata yönetimi:
        - günlük kota dolu (429 'per day') / model yok (404)  -> beklemeden sıradaki modele geç
        - dakikalık kota (429) / sunucu yoğun (5xx)           -> kısa bekleyip tekrar dene, olmazsa sıradaki model
        - zincirdeki tüm modeller tükendiyse                   -> LLMError (ajan kullanıcıya düzgün mesaj verir)
        """
        from google.genai import errors

        attempt, delay = 0, 3.0
        while True:
            model = self.model
            try:
                return self.client.models.generate_content(model=model, contents=contents, config=config)
            except errors.APIError as e:
                msg = e.message or str(e)
                daily_quota = e.code == 429 and ("per day" in msg.lower() or "PerDay" in str(e))
                gone = e.code == 404
                transient = e.code in (429, 500, 502, 503, 504) and not daily_quota
                if transient and attempt < self.max_retries:
                    attempt += 1
                    # Dakikalık kota: API "retry in Xs" diyorsa (en fazla 30 sn) o kadar bekle
                    suggested = _retry_seconds(msg) if e.code == 429 else None
                    time.sleep(min(suggested, 30.0) if suggested else delay)
                    delay *= 2
                    continue
                if (daily_quota or gone or transient) and self._switch_model(e.code, daily_quota):
                    attempt, delay = 0, 3.0
                    continue
                hint = ""
                if daily_quota:
                    hint = (" All models in GEMINI_FALLBACK_MODELS have used their free daily quota "
                            "(resets at midnight Pacific time).")
                raise LLMError(f"Gemini API error {e.code} on {model}: {msg[:300]}{hint}") from e
            except Exception as e:  # ağ hatası, zaman aşımı vb.
                if attempt < self.max_retries:
                    attempt += 1
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise LLMError(f"Gemini request failed: {type(e).__name__}: {e}") from e

    def _switch_model(self, code: int | None, daily_quota: bool) -> bool:
        old = self.model
        if daily_quota:
            self._exhausted.add(old)
        for i in range(self._model_index + 1, len(self.models)):
            if self.models[i] not in self._exhausted:
                self._model_index = i
                reason = "daily free quota used up" if daily_quota else f"error {code}"
                self._notices.append(f"Model fallback: {old} → {self.model} ({reason}).")
                return True
        return False

    def step(self, allow_tools: bool = True) -> LLMTurn:
        resp = self._generate(self.history, self._config(self.system_prompt, allow_tools))
        cand = resp.candidates[0] if resp.candidates else None
        if cand is None or cand.content is None or not cand.content.parts:
            reason = getattr(cand, "finish_reason", None) if cand else getattr(resp, "prompt_feedback", None)
            return LLMTurn(text="", stop_reason=f"empty:{reason}")

        # Modelin cevabı geçmişe OLDUĞU GİBİ eklenir (Gemini'nin düşünce imzaları korunmalı).
        self.history.append(cand.content)

        texts, calls = [], []
        for part in cand.content.parts:
            if part.function_call:
                fc = part.function_call
                calls.append(ToolCall(id=fc.id or f"call_{uuid.uuid4().hex[:8]}", name=fc.name,
                                      args=dict(fc.args or {}), provider_id=fc.id))
            elif part.text and not getattr(part, "thought", False):
                texts.append(part.text.strip())

        text = "\n".join(x for x in texts if x)
        reason = str(getattr(cand.finish_reason, "name", cand.finish_reason) or "")
        if calls:  # tool çağrısı varsa yanındaki metin "not"tur (neden bu tool'u seçtiği)
            return LLMTurn(text="", notes=[text] if text else [], tool_calls=calls, stop_reason=reason)
        return LLMTurn(text=text, stop_reason=reason)

    def add_tool_results(self, results: list[ToolResult], extra_text: str | None = None) -> None:
        t = self._types
        parts = [
            t.Part.from_function_response(
                name=r.call.name,
                response={"error": r.content} if r.is_error else {"result": r.content},
                id=r.call.provider_id,
            )
            for r in results
        ]
        if extra_text:
            parts.append(t.Part(text=extra_text))
        self.history.append(t.Content(role="user", parts=parts))

    def complete(self, system: str, prompt: str) -> str:
        """Planlama çağrısı. Ayrı bir planlama modeli tanımlıysa önce onu dener (ana modelin kotasını korur);
        o model hata verirse ana model zincirine düşer."""
        from google.genai import errors

        t = self._types
        contents = [t.Content(role="user", parts=[t.Part(text=prompt)])]
        config = self._config(system, allow_tools=False, with_tools=False)
        resp = None
        if self.planner_model and self.planner_model not in self._exhausted:
            try:
                resp = self.client.models.generate_content(model=self.planner_model, contents=contents, config=config)
            except errors.APIError as e:
                if e.code == 429 and "per day" in (e.message or "").lower():
                    self._exhausted.add(self.planner_model)
                self._notices.append(f"Planner model {self.planner_model} unavailable (error {e.code}), "
                                     "planning with the main model chain.")
        if resp is None:
            resp = self._generate(contents, config)
        cand = resp.candidates[0] if resp.candidates else None
        if not cand or not cand.content or not cand.content.parts:
            return ""
        return "\n".join(p.text for p in cand.content.parts if p.text and not getattr(p, "thought", False)).strip()


# ============================================================ CLAUDE (opsiyonel, ücretli API)

class ClaudeProvider(LLMProvider):
    """Claude Messages API ile manuel tool döngüsü.

    - thinking display "updates": Opus 5.5 tool çağrıları arasındaki kısa notlarını "thinking" blokları olarak
      döndürür; bunları ekranda not olarak gösteriyoruz.
    - fallbacks "default": güvenlik sınıflandırıcısı bir isteği yanlışlıkla reddederse API aynı isteği
      önerilen yedek modelle tekrar dener.
    """

    name = "claude"
    BETAS = ["server-side-fallback-2026-07-01", "thinking-display-updates-2026-08-18"]

    def __init__(self, model: str = "claude-opus-5-5") -> None:
        super().__init__()
        import anthropic

        self._anthropic = anthropic
        # Anahtarı ANTHROPIC_API_KEY ortam değişkeninden (veya `ant auth login` profilinden) okur.
        self.client = anthropic.Anthropic()
        self.model = model
        self.tools: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []

    def configure(self, system_prompt: str, tools: list[ToolInfo]) -> None:
        self.system_prompt = system_prompt
        self.tools = [{"name": t.name, "description": t.description, "input_schema": clean_schema(t.input_schema)}
                      for t in tools]

    def reset(self) -> None:
        self.messages = []

    def add_user_message(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def _create(self, **kwargs: Any) -> Any:
        a = self._anthropic
        try:
            return self.client.beta.messages.create(
                model=self.model, max_tokens=16000, betas=self.BETAS, fallbacks="default",
                thinking={"type": "adaptive", "display": "updates"},
                output_config={"effort": "medium"}, **kwargs)
        except a.AuthenticationError as e:
            raise LLMError("Claude API authentication failed: set ANTHROPIC_API_KEY in .env.") from e
        except a.RateLimitError as e:
            raise LLMError("Claude API rate limit reached, try again shortly.") from e
        except a.APIStatusError as e:
            raise LLMError(f"Claude API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError(f"Could not reach the Claude API: {e}") from e

    def step(self, allow_tools: bool = True) -> LLMTurn:
        kwargs: dict[str, Any] = {"system": self.system_prompt, "messages": self.messages}
        if self.tools:
            kwargs["tools"] = self.tools
            if not allow_tools:
                kwargs["tool_choice"] = {"type": "none"}
        resp = self._create(**kwargs)

        # Cevap bloklarıyla birlikte, değiştirilmeden geçmişe eklenir.
        content = resp.content or [{"type": "text", "text": "(no content)"}]
        self.messages.append({"role": "assistant", "content": content})

        if resp.stop_reason == "refusal":
            return LLMTurn(text="The model declined this request.", stop_reason="refusal")

        texts = [b.text for b in resp.content if b.type == "text" and b.text.strip()]
        notes = [b.thinking.strip() for b in resp.content if b.type == "thinking" and (b.thinking or "").strip()]
        calls = [ToolCall(id=b.id, name=b.name, args=dict(b.input or {}), provider_id=b.id)
                 for b in resp.content if b.type == "tool_use"]
        text = "\n".join(texts).strip()
        if calls:
            return LLMTurn(text="", notes=notes + ([text] if text else []), tool_calls=calls,
                           stop_reason=resp.stop_reason or "")
        return LLMTurn(text=text, notes=notes, stop_reason=resp.stop_reason or "")

    def add_tool_results(self, results: list[ToolResult], extra_text: str | None = None) -> None:
        blocks: list[dict[str, Any]] = [
            {"type": "tool_result", "tool_use_id": r.call.id, "content": r.content, "is_error": r.is_error}
            for r in results
        ]
        if extra_text:
            blocks.append({"type": "text", "text": extra_text})
        self.messages.append({"role": "user", "content": blocks})

    def complete(self, system: str, prompt: str) -> str:
        resp = self._create(system=system, messages=[{"role": "user", "content": prompt}])
        if resp.stop_reason == "refusal":
            return ""
        return "\n".join(b.text for b in resp.content if b.type == "text").strip()
