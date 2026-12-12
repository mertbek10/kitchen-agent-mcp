"""Kitchen Agent: terminal uygulaması.

Kullanım:
    python main.py                    # sohbet modu
    python main.py "Dolapta ne var?"  # tek istek çalıştır ve çık

Akış:
  1. .env'den ayarları oku
  2. MCP server'ı başlat ve bağlan (MCP client)
  3. Tool discovery: list_tools() -> keşfedilen tool'ları göster
  4. LLM sağlayıcısını oluştur, ajanı kur
  5. Kullanıcı isteklerini ajana ver
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from agent.agent import KitchenAgent
from agent.config import load_settings, make_provider
from agent.llm_providers import LLMError
from agent.mcp_client import KitchenMCPClient, server_env_from_os
from agent.ui import RichUI, console

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "server"))


def reset_kitchen_data() -> None:
    """Demo verisini başlangıç haline döndürür (yönetici komutu, ajanın tool'u değil)."""
    import data_store
    data_store.reset_data()


async def main() -> int:
    settings = load_settings()
    ui = RichUI()
    one_shot = " ".join(sys.argv[1:]).strip()

    try:
        llm = make_provider(settings)
    except LLMError as e:
        console.print(f"[bold red]{e}[/bold red]")
        return 1

    async with KitchenMCPClient(env=server_env_from_os(), tool_timeout_s=settings.tool_timeout_s) as mcp:
        tools = await mcp.discover_tools()  # TOOL DISCOVERY
        ui.show_banner(llm.name, getattr(llm, "model_chain", llm.model), mcp.server_name)
        ui.show_tools(tools)

        agent = KitchenAgent(llm, mcp, tools, observer=ui, max_steps=settings.max_steps,
                             log_dir=PROJECT_ROOT / "logs")

        if one_shot:
            run = await agent.run(one_shot)
            return 0 if run.status == "completed" else 2

        while True:
            try:
                text = (await asyncio.to_thread(console.input, "\n[bold]You ›[/bold] ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not text:
                continue
            cmd = text.lower()
            if cmd in ("/quit", "/exit", "/q"):
                break
            if cmd == "/tools":
                tools = await mcp.discover_tools()
                ui.show_tools(tools)
                continue
            if cmd == "/last":
                ui.show_run_table(agent.last_run)
                continue
            if cmd == "/new":
                agent.new_conversation()
                console.print("[dim]New conversation started.[/dim]")
                continue
            if cmd == "/reset":
                reset_kitchen_data()
                agent.new_conversation()
                console.print("[dim]Kitchen data reset to the initial state, new conversation started.[/dim]")
                continue
            if cmd == "/quiet":
                ui.verbose = not ui.verbose
                console.print(f"[dim]Verbose output: {ui.verbose}[/dim]")
                continue
            await agent.run(text)

    console.print("[dim]Bye![/dim]")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
