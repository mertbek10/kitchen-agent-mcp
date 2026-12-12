"""Değerlendirme senaryolarını GERÇEK LLM ile çalıştırır ve rapordaki test tablosunu üretir.

Kullanım:
    python tests/run_scenarios.py                 # tüm senaryolar
    python tests/run_scenarios.py --only 4,8      # sadece bazıları
    python tests/run_scenarios.py --delay 15      # senaryolar arası bekleme (ücretsiz kota için)
    python tests/run_scenarios.py --quiet         # daha kısa çıktı

Çıktılar:
    tests/results/results.md    -> rapora konacak tablo (Test | Request | Invoked Tools | Result)
    tests/results/results.json  -> her senaryonun tam kaydı (plan, adımlar, tool çağrıları, final cevap)

Her senaryo temiz veriyle (geçici bir klasörde) ve yeni bir konuşmayla başlar, demo verisine dokunmaz.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from agent.agent import AgentRun, KitchenAgent  # noqa: E402
from agent.config import load_settings, make_provider  # noqa: E402
from agent.mcp_client import KitchenMCPClient  # noqa: E402
from agent.ui import RichUI, console  # noqa: E402

import data_store  # noqa: E402

RESULTS_DIR = ROOT / "tests" / "results"


def evaluate(scn: dict, run: AgentRun) -> tuple[bool, list[str]]:
    """Otomatik kontroller. Dönüş: (başarılı mı, başarısız kontrollerin açıklaması)."""
    problems = []
    used = run.tools_used
    if run.status != scn.get("expect_status", "completed"):
        problems.append(f"status={run.status}")
    for t in scn.get("expect_tools", []):
        if t not in used:
            problems.append(f"{t} not called")
    if scn.get("expect_any_of") and not any(t in used for t in scn["expect_any_of"]):
        problems.append(f"none of {scn['expect_any_of']} called")
    if scn.get("expect_no_tools") and run.tool_calls:
        problems.append(f"unexpected tool calls: {used}")
    if scn.get("expect_failed_call") and not run.failed_calls:
        problems.append("expected a failed tool call")
    counts = Counter(used)
    for t, n in scn.get("expect_min_calls", {}).items():
        if counts[t] < n:
            problems.append(f"{t} called {counts[t]}x (< {n})")
    return not problems, problems


def tools_cell(run: AgentRun) -> str:
    if not run.tool_calls:
        return "none"
    parts = []
    for c in run.tool_calls:
        parts.append(c.tool if c.ok else f"{c.tool} (error)")
    return ", ".join(parts)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma separated scenario ids")
    ap.add_argument("--delay", type=float, default=5.0, help="seconds to wait between scenarios")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    scenarios = json.loads((ROOT / "tests" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    if args.only:
        wanted = {int(x) for x in args.only.split(",")}
        scenarios = [s for s in scenarios if s["id"] in wanted]

    settings = load_settings()
    llm = make_provider(settings)
    ui = RichUI(verbose=not args.quiet)

    data_dir = Path(tempfile.mkdtemp(prefix="kitchen_test_"))
    os.environ["KITCHEN_DATA_DIR"] = str(data_dir)  # hem bu process (reset) hem server aynı klasörü kullanır

    rows, full = [], []
    async with KitchenMCPClient(env={"KITCHEN_DATA_DIR": str(data_dir)},
                                tool_timeout_s=settings.tool_timeout_s) as mcp:
        tools = await mcp.discover_tools()
        agent = KitchenAgent(llm, mcp, tools, observer=ui, max_steps=settings.max_steps,
                             log_dir=ROOT / "logs" / "scenarios")
        for i, scn in enumerate(scenarios):
            if i:
                await asyncio.sleep(args.delay)
            data_store.reset_data()
            agent.new_conversation()
            console.rule(f"[bold]Scenario {scn['id']}: {scn['category']}")
            console.print(f"[bold]Request:[/bold] {scn['request']}")
            run = await agent.run(scn["request"])
            ok, problems = evaluate(scn, run)
            console.print(f"[bold {'green' if ok else 'red'}]{'SUCCESSFUL' if ok else 'UNSUCCESSFUL'}[/] "
                          f"{'; '.join(problems)}")
            rows.append((scn, run, ok, problems))
            full.append({"scenario": scn, "successful": ok, "problems": problems, "run": run.to_dict()})

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "results.json").write_text(json.dumps(full, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# Test results ({dt.datetime.now():%Y-%m-%d %H:%M}, LLM: {llm.name} / {llm.model})", "",
        "| Test | Category | User Request | Invoked Tools | Steps | Result |",
        "|---|---|---|---|---|---|",
    ]
    for scn, run, ok, problems in rows:
        result = "Successful" if ok else f"Unsuccessful ({'; '.join(problems)})"
        req = scn["request"].replace("|", "/")
        lines.append(f"| {scn['id']} | {scn['category']} | {req} | {tools_cell(run)} | {run.steps} | {result} |")
    passed = sum(1 for r in rows if r[2])
    lines += ["", f"**{passed}/{len(rows)} scenarios successful.**", "", "## Final answers", ""]
    for scn, run, ok, _ in rows:
        lines += [f"### Test {scn['id']}: {scn['request']}", f"- Expected: {scn['expected_behavior']}",
                  f"- Plan changes: {run.plan_changes}, status: {run.status}", "", run.final_answer, ""]
    (RESULTS_DIR / "results.md").write_text("\n".join(lines), encoding="utf-8")

    console.rule("[bold]Summary")
    console.print(f"{passed}/{len(rows)} successful. Table written to {RESULTS_DIR / 'results.md'}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
