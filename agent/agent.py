"""Kitchen Agent: ajan döngüsü (agent loop).

PDF'teki Figure 1'in koda dökülmüş hali:

    kullanıcı isteği
        -> [PLANLAMA]  LLM, keşfedilen tool listesine bakarak kısa bir plan çıkarır
        -> [DÖNGÜ]     her adımda:
              LLM karar verir: tool çağır  veya  final cevap ver
              tool çağrısı -> MCP client -> MCP server -> sonuç (GÖZLEM)
              gözlem LLM'e geri verilir -> LLM sonucu değerlendirip sıradaki adıma karar verir
        -> [SONLANDIRMA] LLM tool çağırmayı bırakıp cevap verirse görev tamamdır.
                         Güvenlik: en fazla max_steps adım; aynı hatalı çağrı tekrarlanmaz.

Hangi tool'un hangi sırayla çağrılacağı KODDA YAZILI DEĞİLDİR. Bunu her seferinde LLM,
isteğe ve önceki tool sonuçlarına göre seçer. Kod sadece döngüyü, durumu ve güvenlik kurallarını yönetir.

Durum (state) takibi: AgentRun nesnesi (plan, her adım, her tool çağrısı, sonuç, süre, durum)
her çalıştırmada logs/ klasörüne JSON olarak kaydedilir.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .llm_providers import LLMError, LLMProvider, LLMTurn, ToolCall, ToolResult
from .mcp_client import KitchenMCPClient, ToolInfo

MAX_RESULT_CHARS = 6000  # çok uzun tool sonuçları LLM'e kırpılarak verilir

SYSTEM_PROMPT = """You are Kitchen Agent, a cooking assistant that works with the user's REAL kitchen data through tools.
Today's date: {today}.

How to work:
- LANGUAGE: write every sentence (notes and final answer) in the language of the user's request.
  An English request gets English text; a Turkish request gets Turkish text. Never switch languages.
  Tool arguments (ingredient names, tags) are always in English, because the kitchen database is in English.
- Facts about the user's pantry, recipes, recipe ids, nutrition values and shopping list MUST come from tools.
  Never invent stock amounts, recipe ids or calorie numbers.
- General cooking knowledge (techniques, tips, definitions) can be answered directly, without tools.
- If a request has nothing to do with cooking or the kitchen, politely say you can only help with
  kitchen tasks and do not call any tool.
- Before each tool call, write ONE short sentence saying why you are calling it.
- After every tool result, evaluate it: did it succeed, and does it satisfy ALL of the user's constraints
  (time, calories, servings, diet, available ingredients)? If not, choose a different next action:
  another recipe, a substitute, relaxing a filter, or explaining the limitation.
- IMPORTANT: whenever a tool result makes you do something different from what you were going to do
  (e.g. a recipe is over the calorie limit so you check another one, an ingredient is missing so you look for
  a substitute, a search returned nothing so you relax a filter, a tool failed so you try another way),
  the sentence before your next tool call MUST start with "PLAN CHANGE:" followed by the reason,
  e.g. "PLAN CHANGE: Veggie Omelette has 310 kcal (> 300), checking Menemen instead."
- If a tool returns an error, read the message. Fix the arguments and retry once if that makes sense;
  otherwise explain the problem to the user. Never repeat exactly the same failing call.
- Prefer using ingredients that expire soon. Never use expired ingredients.
- Only change saved data (add_to_shopping_list, cook_recipe) when the user asked for it
  or it clearly follows from their request.
- Use only as many tool calls as the task needs. When the task is complete, stop calling tools and give
  a clear final answer: the result, the key decisions you made (and why), and any data you changed."""

PLANNER_SYSTEM = """You are the planning module of a kitchen assistant agent.
You do not call tools and you do not solve the task. You only write a short plan.

Tools available on the MCP server (discovered at runtime):
{catalog}

Write a numbered plan of at most 5 short steps for handling the user's new request. For each step, name
the tool to use. Explicitly mention decision points that depend on tool results, e.g.
"if the calories exceed the limit, try the next recipe" or "if an ingredient is missing, check substitutes first".
If no tool is needed, write exactly one step: "Answer directly, no tools needed."
If the request is not about cooking or the kitchen, write exactly one step: "Out of scope: politely decline."
Write the plan in the same language as the user's request. Output only the plan."""


# ============================================================ durum (state) kayıtları

@dataclass
class ToolCallRecord:
    step: int
    tool: str
    args: dict[str, Any]
    ok: bool
    result_preview: str
    duration_ms: int
    error_kind: str | None = None
    skipped: bool = False  # ajanın güvenlik kuralı nedeniyle çalıştırılmadıysa True


@dataclass
class AgentRun:
    request: str
    started_at: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))
    plan: str = ""
    steps: int = 0
    notes: list[str] = field(default_factory=list)
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    plan_changes: int = 0
    warnings: list[str] = field(default_factory=list)  # ör. yedek modele geçiş, planlama hatası
    models_used: list[str] = field(default_factory=list)
    status: str = "running"  # completed | step_limit | llm_error | refused
    final_answer: str = ""
    finished_at: str = ""
    duration_s: float = 0.0

    @property
    def tools_used(self) -> list[str]:
        return [c.tool for c in self.tool_calls if not c.skipped]

    @property
    def failed_calls(self) -> list[ToolCallRecord]:
        return [c for c in self.tool_calls if not c.ok]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tools_used"] = self.tools_used
        return d


class AgentObserver(Protocol):
    """Ajan olaylarını dinleyen arayüz (terminal UI bunu uygular, testlerde sessiz olan kullanılır)."""
    def on_start(self, request: str) -> None: ...
    def on_plan(self, plan: str) -> None: ...
    def on_step(self, step: int) -> None: ...
    def on_note(self, note: str) -> None: ...
    def on_tool_call(self, step: int, call: ToolCall) -> None: ...
    def on_tool_result(self, step: int, call: ToolCall, record: ToolCallRecord, full_text: str) -> None: ...
    def on_warning(self, message: str) -> None: ...
    def on_final(self, run: AgentRun) -> None: ...


class SilentObserver:
    def __getattr__(self, name: str) -> Any:
        return lambda *a, **k: None


# ============================================================ ajan

class KitchenAgent:
    def __init__(self, llm: LLMProvider, mcp: KitchenMCPClient, tools: list[ToolInfo],
                 observer: AgentObserver | None = None, max_steps: int = 8,
                 log_dir: Path | None = None, use_planner: bool = True):
        self.llm = llm
        self.mcp = mcp
        self.tools = tools
        self.tool_names = {t.name for t in tools}
        self.observer = observer or SilentObserver()
        self.max_steps = max_steps
        self.log_dir = log_dir
        self.use_planner = use_planner
        self.history: list[tuple[str, str]] = []  # (istek, final cevap): planlayıcıya bağlam
        self.last_run: AgentRun | None = None
        self.llm.configure(SYSTEM_PROMPT.format(today=dt.date.today().isoformat()), tools)

    def new_conversation(self) -> None:
        self.llm.reset()
        self.history.clear()

    # ------------------------------------------------------------ planlama

    def _tool_catalog(self) -> str:
        lines = []
        for t in self.tools:
            first_sentence = t.description.split(". ")[0].strip()
            lines.append(f"- {t.name}({', '.join(t.parameter_names)}): {first_sentence}")
        return "\n".join(lines)

    async def _make_plan(self, run: AgentRun, request: str) -> str:
        context = ""
        if self.history:
            recent = self.history[-3:]
            context = "Earlier in this conversation:\n" + "\n".join(
                f"- User: {q}\n  Assistant: {a[:300]}" for q, a in recent) + "\n\n"
        prompt = f"{context}New user request: {request}"
        system = PLANNER_SYSTEM.format(catalog=self._tool_catalog())
        return (await self._llm(run, self.llm.complete, system, prompt)).strip()

    # ------------------------------------------------------------ ana döngü

    async def run(self, request: str) -> AgentRun:
        run = AgentRun(request=request)
        self.last_run = run
        self.llm.begin_request()  # ör. Gemini: günlük kotası dolmamış en güçlü modele dön
        t0 = time.perf_counter()
        self.observer.on_start(request)
        try:
            # 1) PLANLAMA
            if self.use_planner:
                try:
                    run.plan = await self._make_plan(run, request)
                except LLMError as e:
                    run.warnings.append(f"planning failed: {e}")
                    self.observer.on_warning(f"Planning step failed, continuing without a plan: {e}")
                if run.plan:
                    self.observer.on_plan(run.plan)

            user_msg = request
            if run.plan:
                user_msg += ("\n\n[Initial plan from the planning step. Follow it, but adapt it whenever "
                             f"tool results require a different action]\n{run.plan}")
            self.llm.add_user_message(user_msg)

            # 2) AJAN DÖNGÜSÜ
            failed_signatures: set[str] = set()
            for step in range(1, self.max_steps + 1):
                run.steps = step
                self.observer.on_step(step)
                turn: LLMTurn = await self._llm(run, self.llm.step, True)

                for note in turn.notes:
                    run.notes.append(note)
                    if "PLAN CHANGE" in note.upper() or "PLAN DEĞİŞİKLİĞİ" in note.upper():
                        run.plan_changes += 1
                    self.observer.on_note(note)

                if turn.stop_reason == "refusal":
                    run.status, run.final_answer = "refused", turn.text
                    break

                # 3) SONLANDIRMA KONTROLÜ: tool çağrısı yoksa LLM görevin bittiğine karar vermiştir
                if not turn.tool_calls:
                    if not turn.text:  # boş cevap: bir kez daha dürt
                        self.llm.add_user_message("Please give your final answer to the user now.")
                        turn = await self._llm(run, self.llm.step, False)
                    run.status, run.final_answer = "completed", turn.text or "(no answer)"
                    break

                # 4) TOOL ÇAĞRILARI (MCP üzerinden) + GÖZLEM
                results: list[ToolResult] = []
                for call in turn.tool_calls:
                    record, text = await self._execute(step, call, failed_signatures)
                    run.tool_calls.append(record)
                    results.append(ToolResult(call=call, content=text, is_error=not record.ok))

                # 5) Gözlemleri LLM'e geri ver. Adım limiti dolduysa son bir cevap iste.
                last_step = step == self.max_steps
                extra = None
                if last_step:
                    extra = ("Step limit reached. Do not call more tools. Give the user your best final answer "
                             "with the information you have, and say what could not be completed.")
                self.llm.add_tool_results(results, extra_text=extra)

                if last_step:
                    self.observer.on_warning(f"Step limit ({self.max_steps}) reached, asking for a final answer.")
                    final = await self._llm(run, self.llm.step, False)
                    run.status, run.final_answer = "step_limit", final.text or "(no answer)"
                    break

        except LLMError as e:
            run.status = "llm_error"
            run.final_answer = f"Sorry, the language model could not be reached: {e}"

        run.finished_at = dt.datetime.now().isoformat(timespec="seconds")
        run.duration_s = round(time.perf_counter() - t0, 2)
        self.history.append((request, run.final_answer))
        self._save_log(run)
        self.observer.on_final(run)
        return run

    async def _llm(self, run: AgentRun, fn: Any, *args: Any) -> Any:
        """LLM çağrısını ayrı thread'de yapar (MCP bağlantısının event loop'u bloklanmasın),
        sağlayıcının bildirimlerini (ör. yedek modele geçiş) kullanıcıya iletir ve kullanılan modeli kaydeder."""
        try:
            return await asyncio.to_thread(fn, *args)
        finally:
            for notice in self.llm.drain_notices():
                run.warnings.append(notice)
                self.observer.on_warning(notice)
            model = getattr(self.llm, "model", "")
            if model and (not run.models_used or run.models_used[-1] != model):
                run.models_used.append(model)

    async def _execute(self, step: int, call: ToolCall, failed_signatures: set[str]) -> tuple[ToolCallRecord, str]:
        """Tek bir tool çağrısını güvenlik kurallarıyla birlikte MCP üzerinden çalıştırır."""
        self.observer.on_tool_call(step, call)
        signature = f"{call.name}:{json.dumps(call.args, sort_keys=True, ensure_ascii=False)}"

        if call.name not in self.tool_names:  # LLM olmayan bir tool uydurduysa
            text = f"Unknown tool '{call.name}'. Available tools: {', '.join(sorted(self.tool_names))}."
            record = ToolCallRecord(step, call.name, call.args, False, text, 0, "unknown_tool", skipped=True)
        elif signature in failed_signatures:  # aynı hatalı çağrının tekrarı: çalıştırma
            text = ("Skipped: this exact call already failed earlier. Change the arguments, "
                    "use a different tool, or explain the problem to the user.")
            record = ToolCallRecord(step, call.name, call.args, False, text, 0, "repeated_failure", skipped=True)
        else:
            outcome = await self.mcp.call_tool(call.name, call.args)
            text = _compact(outcome.text)
            if not outcome.ok:
                failed_signatures.add(signature)
            record = ToolCallRecord(step, call.name, call.args, outcome.ok, text[:400],
                                    outcome.duration_ms, outcome.error_kind)

        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n...[truncated]"
        self.observer.on_tool_result(step, call, record, text)
        return record, text

    def _save_log(self, run: AgentRun) -> None:
        if not self.log_dir:
            return
        self.log_dir.mkdir(parents=True, exist_ok=True)
        name = dt.datetime.now().strftime("run_%Y%m%d_%H%M%S_%f.json")
        (self.log_dir / name).write_text(json.dumps(run.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def _compact(text: str) -> str:
    """JSON sonuçları LLM'e boşluksuz verilir (daha az token). JSON değilse olduğu gibi."""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, separators=(",", ":"))
    except (ValueError, TypeError):
        return text
