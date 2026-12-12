"""Terminal arayüzü (rich). AgentObserver arayüzünü uygular.

PDF şartı: "Ajanın çağırdığı MCP tool'ları ve dönen sonuçlar gözlemlenebilir olmalı."
Bu yüzden her adımda plan, not, tool çağrısı (argümanlarıyla) ve sonuç ayrı renkte gösteriliyor.
"""

from __future__ import annotations

import json

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from .agent import AgentRun, ToolCallRecord
from .llm_providers import ToolCall
from .mcp_client import ToolInfo

console = Console()


def _short(text: str, limit: int = 700) -> str:
    try:  # JSON ise okunur biçimde göster
        text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
    except (ValueError, TypeError):
        pass
    return text if len(text) <= limit else text[:limit] + "\n… (truncated for display)"


class RichUI:
    def __init__(self, verbose: bool = True):
        self.verbose = verbose

    # ---------------- başlangıç ekranları

    def show_banner(self, provider: str, model: str, server_name: str) -> None:
        console.print(Panel.fit(
            f"[bold]Kitchen Agent[/bold], an MCP-based agentic AI system\n"
            f"LLM: [cyan]{provider}[/cyan] / [cyan]{model}[/cyan]   MCP server: [green]{server_name}[/green]\n"
            f"Commands: [yellow]/tools[/yellow] [yellow]/last[/yellow] [yellow]/new[/yellow] "
            f"[yellow]/reset[/yellow] [yellow]/quiet[/yellow] [yellow]/quit[/yellow]",
            border_style="blue"))

    def show_tools(self, tools: list[ToolInfo]) -> None:
        table = Table(title=f"Tools discovered via MCP list_tools() ({len(tools)})", show_lines=False)
        table.add_column("Tool", style="green", no_wrap=True)
        table.add_column("Parameters", style="cyan")
        table.add_column("Description")
        for t in tools:
            table.add_row(t.name, ", ".join(t.parameter_names), t.description.split(". ")[0])
        console.print(table)

    # ---------------- AgentObserver

    def on_start(self, request: str) -> None:
        console.rule("[bold blue]New request")

    def on_plan(self, plan: str) -> None:
        console.print(Panel(plan, title="📋 Plan (planning step)", border_style="yellow"))

    def on_step(self, step: int) -> None:
        if self.verbose:
            console.print(f"[dim]── step {step} ──[/dim]")

    def on_note(self, note: str) -> None:
        if "PLAN CHANGE" in note.upper() or "PLAN DEĞİŞİKLİĞİ" in note.upper():
            console.print(f"[bold magenta]🔁 {note}[/bold magenta]")
        else:
            console.print(f"[italic]🧠 {note}[/italic]")

    def on_tool_call(self, step: int, call: ToolCall) -> None:
        args = json.dumps(call.args, ensure_ascii=False)
        console.print(f"[bold cyan]🔧 {call.name}[/bold cyan]([cyan]{args}[/cyan])")

    def on_tool_result(self, step: int, call: ToolCall, record: ToolCallRecord, full_text: str) -> None:
        if record.ok:
            body = _short(full_text) if self.verbose else _short(full_text, 200)
            console.print(Panel(body, title=f"📥 {call.name} → OK ({record.duration_ms} ms)",
                                border_style="green", expand=False))
        else:
            label = {"tool_error": "TOOL ERROR", "timeout": "TIMEOUT", "connection": "CONNECTION ERROR",
                     "unknown_tool": "UNKNOWN TOOL", "repeated_failure": "SKIPPED"}.get(record.error_kind or "", "ERROR")
            console.print(Panel(full_text, title=f"❌ {call.name} → {label}", border_style="red", expand=False))

    def on_warning(self, message: str) -> None:
        console.print(f"[bold yellow]⚠ {message}[/bold yellow]")

    def on_final(self, run: AgentRun) -> None:
        style = {"completed": "green", "step_limit": "yellow"}.get(run.status, "red")
        console.print(Panel(Markdown(run.final_answer or "(empty)"), title="✅ Final answer", border_style=style))
        tools = " → ".join(run.tools_used) if run.tools_used else "none"
        console.print(f"[dim]status={run.status} | steps={run.steps} | tool calls={len(run.tool_calls)} "
                      f"(failed {len(run.failed_calls)}) | plan changes={run.plan_changes} | "
                      f"{run.duration_s}s | tools: {tools}[/dim]")

    # ---------------- /last

    def show_run_table(self, run: AgentRun | None) -> None:
        if not run:
            console.print("[dim]No run yet.[/dim]")
            return
        table = Table(title=f"Last run: {run.request[:60]}")
        for col in ("Step", "Tool", "Arguments", "Result", "ms"):
            table.add_column(col)
        for c in run.tool_calls:
            table.add_row(str(c.step), c.tool, json.dumps(c.args, ensure_ascii=False)[:60],
                          "[green]OK[/green]" if c.ok else f"[red]{c.error_kind}[/red]", str(c.duration_ms))
        console.print(table)
        console.print(f"status={run.status}, steps={run.steps}, plan changes={run.plan_changes}")
