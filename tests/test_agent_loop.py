"""Ajan döngüsü testleri: "senaryolu" sahte bir LLM ile (API anahtarı gerekmez).

Sahte LLM önceden yazılmış kararları sırayla döndürür. Tool çağrıları ise GERÇEK MCP server'a gider.
Böylece döngünün kendisi test edilir: tool çalıştırma, gözlemi LLM'e geri verme, hata yönetimi,
tekrarlanan hatalı çağrıyı engelleme, bilinmeyen tool, adım limiti ve sonlandırma.
"""

import asyncio

from agent.agent import KitchenAgent
from agent.llm_providers import LLMProvider, LLMTurn, ToolCall
from agent.mcp_client import KitchenMCPClient


class ScriptedLLM(LLMProvider):
    name, model = "scripted", "test"

    def __init__(self, turns, final_text="final answer"):
        super().__init__()
        self.turns = list(turns)
        self.final_text = final_text
        self.received_results = []  # LLM'e geri verilen gözlemler
        self.user_messages = []

    def configure(self, system_prompt, tools):
        self.tools = tools

    def reset(self):
        pass

    def add_user_message(self, text):
        self.user_messages.append(text)

    def step(self, allow_tools=True):
        if not allow_tools or not self.turns:
            return LLMTurn(text=self.final_text)
        return self.turns.pop(0)

    def add_tool_results(self, results, extra_text=None):
        self.received_results.append((results, extra_text))

    def complete(self, system, prompt):
        assert "search_recipes" in system  # planlayıcıya keşfedilen tool kataloğu verilmiş olmalı
        return "1. Use search_recipes."


def call(name, **args):
    return LLMTurn(text="", tool_calls=[ToolCall(id=f"id_{name}", name=name, args=args)])


def run_agent(tmp_path, llm, max_steps=8):
    async def go():
        async with KitchenMCPClient(env={"KITCHEN_DATA_DIR": str(tmp_path)}) as mcp:
            tools = await mcp.discover_tools()
            agent = KitchenAgent(llm, mcp, tools, max_steps=max_steps)
            return await agent.run("test request")
    return asyncio.run(go())


def test_dynamic_decision_flow(tmp_path):
    """Omlet kalori limitini aşıyor -> ajan menemene geçiyor (sonuca göre yeni karar)."""
    llm = ScriptedLLM([
        call("search_recipes", tag="breakfast", servings=2),
        call("calculate_nutrition", recipe_id=2, servings=2, max_calories_per_serving=300),
        LLMTurn(text="", notes=["PLAN CHANGE: omelette is over the limit, checking menemen."],
                tool_calls=[ToolCall("id_n2", "calculate_nutrition", {"recipe_id": 1, "servings": 2, "max_calories_per_serving": 300})]),
        LLMTurn(text="Make menemen."),
    ])
    run = run_agent(tmp_path, llm)
    assert run.status == "completed" and run.final_answer == "Make menemen."
    assert run.tools_used == ["search_recipes", "calculate_nutrition", "calculate_nutrition"]
    assert run.plan == "1. Use search_recipes." and "Initial plan" in llm.user_messages[0]
    assert run.plan_changes == 1
    # gözlemler LLM'e geri verildi mi?
    second, third = llm.received_results[1][0][0], llm.received_results[2][0][0]
    assert '"within_limit":false' in second.content and '"within_limit":true' in third.content


def test_tool_error_then_repeated_call_is_skipped(tmp_path):
    llm = ScriptedLLM([
        call("calculate_nutrition", recipe_id=99),
        call("calculate_nutrition", recipe_id=99),  # aynı hatalı çağrı
        LLMTurn(text="That recipe does not exist."),
    ])
    run = run_agent(tmp_path, llm)
    first, second = run.tool_calls
    assert not first.ok and first.error_kind == "tool_error" and not first.skipped
    assert not second.ok and second.skipped and second.error_kind == "repeated_failure"
    assert llm.received_results[0][0][0].is_error  # hata LLM'e is_error olarak iletildi
    assert run.status == "completed"


def test_unknown_tool(tmp_path):
    run = run_agent(tmp_path, ScriptedLLM([call("book_flight", to="Ankara"), LLMTurn(text="Cannot do that.")]))
    assert run.tool_calls[0].error_kind == "unknown_tool"
    assert run.status == "completed"


def test_no_tool_request(tmp_path):
    run = run_agent(tmp_path, ScriptedLLM([LLMTurn(text="Use plenty of salted water.")]))
    assert run.tools_used == [] and run.status == "completed"


def test_step_limit(tmp_path):
    llm = ScriptedLLM([call("check_pantry")] * 10, final_text="Partial answer.")
    run = run_agent(tmp_path, llm, max_steps=3)
    assert run.status == "step_limit" and run.steps == 3 and len(run.tool_calls) == 3
    assert "Step limit reached" in llm.received_results[-1][1]
    assert run.final_answer == "Partial answer."


def test_cook_error_is_observed(tmp_path):
    run = run_agent(tmp_path, ScriptedLLM([call("cook_recipe", recipe_id=3, servings=2),
                                           LLMTurn(text="You are missing mushroom and cream.")]))
    rec = run.tool_calls[0]
    assert not rec.ok and "mushroom" in rec.result_preview
