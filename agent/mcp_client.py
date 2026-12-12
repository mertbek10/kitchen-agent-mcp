"""MCP Client: ajan ile MCP server arasındaki köprü.

Görevleri:
1. Server'ı alt process olarak başlatmak ve stdio üzerinden MCP bağlantısı kurmak (initialize el sıkışması).
2. TOOL DISCOVERY: list_tools() ile server'daki tool'ları (isim, açıklama, parametre şeması) keşfetmek.
   Ajan kodunda hiçbir tool adı sabit yazılı değil: server'a yeni bir tool eklenirse ajan onu otomatik görür.
3. call_tool() ile tool çalıştırmak ve sonucu tek tip bir ToolOutcome'a çevirmek.
   Hata türleri (tool hatası, zaman aşımı, bağlantı kopması) burada yakalanır ve ajanı çökertmez.

Önemli kural (PDF): Tool'lar doğrudan fonksiyon çağrısıyla değil, MCP protokolü üzerinden çağrılmalı.
Bu dosya kitchen_logic'i hiç import etmiyor: tek iletişim yolu MCP.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from mcp import ClientSession, StdioServerParameters, stdio_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SERVER = PROJECT_ROOT / "server" / "kitchen_server.py"


@dataclass
class ToolInfo:
    """Keşfedilen bir tool'un bilgileri (MCP Tool nesnesinden)."""
    name: str
    description: str
    input_schema: dict[str, Any]

    @property
    def parameter_names(self) -> list[str]:
        return list(self.input_schema.get("properties", {}).keys())


@dataclass
class ToolOutcome:
    """Bir tool çağrısının sonucu: başarılı mı, metin içerik, süre."""
    ok: bool
    text: str
    duration_ms: int
    error_kind: str | None = None  # "tool_error" | "timeout" | "connection" | None
    structured: Any = field(default=None, repr=False)


class KitchenMCPClient:
    def __init__(self, server_script: Path = DEFAULT_SERVER, env: dict[str, str] | None = None,
                 tool_timeout_s: float = 30.0, server_log: Path | None = None):
        self.server_script = Path(server_script)
        self.env = env or {}
        self.tool_timeout_s = tool_timeout_s
        self.server_log = server_log or (PROJECT_ROOT / "logs" / "server.log")
        self.session: ClientSession | None = None
        self.server_name: str = "?"
        self.server_instructions: str | None = None
        self._stack: AsyncExitStack | None = None
        self._errlog: TextIO | None = None

    # ------------------------------------------------------------ bağlantı

    async def connect(self) -> None:
        self._stack = AsyncExitStack()
        # Server'ın stderr çıktısı (log'lar) terminali kirletmesin diye dosyaya gidiyor.
        self.server_log.parent.mkdir(parents=True, exist_ok=True)
        self._errlog = open(self.server_log, "a", encoding="utf-8")

        params = StdioServerParameters(
            command=sys.executable,               # aynı Python yorumlayıcısı (venv) ile başlat
            args=[str(self.server_script)],
            env={"PYTHONIOENCODING": "utf-8", **self.env},
            cwd=str(PROJECT_ROOT),
        )
        read, write = await self._stack.enter_async_context(stdio_client(params, errlog=self._errlog))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        init = await self.session.initialize()  # MCP el sıkışması: sürüm + yetenekler
        self.server_name = init.server_info.name
        self.server_instructions = init.instructions

    async def close(self) -> None:
        if self._stack:
            try:
                await self._stack.aclose()
            finally:
                self._stack = None
                self.session = None
        if self._errlog:
            self._errlog.close()
            self._errlog = None

    async def __aenter__(self) -> "KitchenMCPClient":
        await self.connect()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    # ------------------------------------------------------------ discovery

    async def discover_tools(self) -> list[ToolInfo]:
        """tools/list isteği. Sayfalı (cursor) sonuçları da toplar."""
        assert self.session, "not connected"
        tools: list[ToolInfo] = []
        cursor = None
        while True:
            if cursor is None:
                result = await self.session.list_tools()
            else:
                from mcp.types import PaginatedRequestParams
                result = await self.session.list_tools(params=PaginatedRequestParams(cursor=cursor))
            for t in result.tools:
                tools.append(ToolInfo(name=t.name, description=(t.description or "").strip(),
                                      input_schema=t.input_schema or {"type": "object", "properties": {}}))
            cursor = result.next_cursor
            if not cursor:
                return tools

    # ------------------------------------------------------------ çağrı

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        """tools/call isteği. Hiçbir durumda exception fırlatmaz, her zaman ToolOutcome döner."""
        start = time.perf_counter()

        def elapsed() -> int:
            return int((time.perf_counter() - start) * 1000)

        if not self.session:
            return ToolOutcome(False, "MCP session is not connected.", 0, "connection")
        try:
            result = await asyncio.wait_for(
                self.session.call_tool(name, arguments), timeout=self.tool_timeout_s
            )
        except asyncio.TimeoutError:
            return ToolOutcome(False, f"Tool '{name}' timed out after {self.tool_timeout_s:.0f}s.", elapsed(), "timeout")
        except Exception as e:  # bağlantı koptu, protokol hatası vb.
            return ToolOutcome(False, f"MCP call failed: {type(e).__name__}: {e}", elapsed(), "connection")

        text = "\n".join(c.text for c in result.content if getattr(c, "type", None) == "text").strip()
        if not text and result.structured_content is not None:
            import json
            text = json.dumps(result.structured_content, ensure_ascii=False)
        if result.is_error:
            return ToolOutcome(False, text or "Tool returned an error without a message.", elapsed(),
                               "tool_error", result.structured_content)
        return ToolOutcome(True, text, elapsed(), None, result.structured_content)


def server_env_from_os() -> dict[str, str]:
    """Server'a aktarılacak ilgili ortam değişkenleri."""
    keys = ("KITCHEN_DATA_DIR", "DISABLED_TOOLS")
    return {k: os.environ[k] for k in keys if k in os.environ}
