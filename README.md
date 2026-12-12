# Kitchen Agent: an MCP-Based Agentic AI System

**CSE452 Natural Language Processing, Term Project**
Team: Ayça Dilnaz Aktekin · Sidar Adıgüzel · Muhammed Mert Bek

Kitchen Agent is a cooking assistant that works with the user's **real kitchen data**. It understands
requests in natural language (English or Turkish), plans the steps, discovers the tools of our own
**MCP server**, calls them through the **MCP protocol**, evaluates each result and decides what to do next,
for example switching to another recipe when the first one exceeds a calorie limit, or checking a
substitute when an ingredient is missing.

> "What can I cook for 2 people right now, under 300 calories each?"
> → search_recipes → calculate_nutrition (omelette: 310 kcal ✗) → **PLAN CHANGE** → calculate_nutrition (menemen: 260 kcal ✓) → answer

---

## Architecture

```
User request
     │
     ▼
┌──────────────────────────── agent/ ─────────────────────────────┐
│  Planning step     LLM writes a short plan using the discovered   │
│                    tool catalog                                   │
│  Agent loop        LLM decides: call a tool OR give final answer  │
│   ├─ tool call ──► MCP Client ──(MCP / JSON-RPC over stdio)──┐    │
│   ◄─ observation ◄───────────────────────────────────────────┤    │
│  State             AgentRun: plan, steps, tool calls, status  │    │
│  Termination       no more tool calls → done; step limit;     │    │
│                    repeated failing call blocked               │    │
└───────────────────────────────────────────────────────────────┼────┘
                                                                │
┌──────────────────────── server/ (our MCP server) ─────────────▼────┐
│ check_pantry · search_recipes · suggest_substitute ·                │
│ calculate_nutrition · add_to_shopping_list · cook_recipe            │
│                 data: pantry, recipes, substitutes, shopping list   │
└─────────────────────────────────────────────────────────────────────┘
```

| File | Role |
|---|---|
| `server/kitchen_server.py` | MCP server (`MCPServer` from the official `mcp` SDK), publishes 6 tools over stdio |
| `server/kitchen_logic.py` | Pure tool logic and input validation (unit-testable without MCP) |
| `server/data_store.py` | JSON data layer (seed data + runtime data) |
| `agent/mcp_client.py` | MCP client: starts the server, `initialize`, **tool discovery** (`list_tools`), `call_tool`, error handling |
| `agent/llm_providers.py` | LLM layer with one interface, two providers: Gemini (default, free tier) and Claude |
| `agent/agent.py` | **Agent loop**: planning, dynamic tool selection, observation, state, termination, error handling |
| `agent/ui.py` | Terminal UI: every plan, tool call, argument and result is visible |
| `main.py` | Terminal application |
| `tests/` | Unit, MCP integration and agent-loop tests (no API key needed) + LLM evaluation scenarios |

## MCP tools

| Tool | What it does | Changes data? |
|---|---|---|
| `check_pantry(ingredient?)` | Stock, quantities, expiry status (fresh / expiring_soon / expired) | no |
| `search_recipes(query?, must_include?, max_time_min?, tag?, servings, limit)` | Searches recipes and compares them with current stock: `can_cook_now`, exact missing amounts, expiring items used | no |
| `suggest_substitute(ingredient, quantity?)` | Substitutes for a missing ingredient and whether they are in stock (`usable_now`) | no |
| `calculate_nutrition(recipe_id, servings, max_calories_per_serving?)` | Calories and macros, `within_limit` check | no |
| `add_to_shopping_list(items)` | Adds or merges items in the shopping list | **yes** |
| `cook_recipe(recipe_id, servings)` | Subtracts used ingredients from the pantry; fails safely (changes nothing) if stock is insufficient | **yes** |

Errors are explicit: invalid input raises a tool error (`is_error=true` over MCP) with a message the
LLM can act on. "No results" is **not** an error but a normal result (`result_count: 0`), so the agent
has to decide what to do (relax filters, explain, etc.).

## How the requirements are met

| Requirement | Implementation |
|---|---|
| LLM integration | `agent/llm_providers.py` (Gemini `gemini-4-hydrogen` with an automatic fallback chain by default, Claude `claude-opus-5-5` optional) |
| MCP server with ≥3 tools | `server/kitchen_server.py`, 6 tools |
| MCP client | `agent/mcp_client.py` (official `mcp` SDK `ClientSession` + `stdio_client`) |
| Tool discovery | `list_tools()` at startup; no tool name is hard-coded in the agent. Tools disabled on the server (`DISABLED_TOOLS`) disappear from the agent automatically |
| Dynamic tool selection | The LLM chooses tools and arguments every step from the request and earlier results |
| Planning | Separate planning step (LLM + discovered tool catalog), shown to the user and given to the loop |
| State management | `AgentRun` (plan, steps, every tool call with args/result/duration, status), saved to `logs/*.json` |
| Agent loop | `KitchenAgent.run()`: think → act (MCP) → observe → decide, repeated |
| Termination | Finishes when the LLM stops calling tools; step limit (`MAX_STEPS`) with a forced final answer |
| Error handling | Tool errors, validation errors, unknown tools, timeouts, lost connection, repeated failing calls, LLM API errors / rate limits (retry with backoff) |

## Installation

Requirements: Python 3.10+ (tested with 3.14), internet access for the LLM API.

```bash
git clone <repo-url> kitchen-agent && cd kitchen-agent
python -m venv .venv
# Windows:            .venv\Scripts\activate
# macOS / Linux:      source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env
```

Get a **free Gemini API key** at <https://aistudio.google.com/apikey> and put it in `.env`:

```
LLM_PROVIDER=gemini
GEMINI_API_KEY=your-key-here
```

(To use Claude instead: `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY=...` from a paid Anthropic API account.)

## Running

```bash
python main.py                                  # interactive chat
python main.py "What's in my pantry?"           # single request
python scripts/reset_data.py                    # reset pantry and shopping list before a demo
```

Chat commands: `/tools` (re-discover tools), `/last` (tool-call table of the last run), `/new` (new
conversation), `/reset` (reset kitchen data), `/quiet` (shorter output), `/quit`.

Tool discovery demo: start the app with a tool disabled on the server side, and the agent adapts without any code change:

```bash
# Windows PowerShell:  $env:DISABLED_TOOLS="suggest_substitute"; python main.py
DISABLED_TOOLS=suggest_substitute python main.py
```

## Tests

```bash
python -m pytest tests -v            # 23 tests, no API key needed (tool logic, MCP integration, agent loop with a scripted LLM)
python tests/run_scenarios.py        # 10 evaluation scenarios with the real LLM → tests/results/results.md
```

The scenarios cover single-tool tasks, multi-tool tasks, decisions based on tool results, requests that
need no tool, failed tool calls and out-of-scope requests.

## Notes

- API keys live only in `.env`, which is git-ignored. `.env.example` contains no secrets.
- Runtime data (`data/`) and logs (`logs/`) are generated automatically and git-ignored.
- **Free-tier quota:** each Gemini model allows about 20 requests per day per project (resets at midnight
  Pacific time). One agent request uses roughly 3-6 LLM calls. When a model's daily quota runs out the agent
  switches to the next model in `GEMINI_FALLBACK_MODELS` automatically and prints a notice. The chain can be
  changed in `.env` (see `.env.example`).
- On the Gemini free tier, Google may use prompts to improve its products. The kitchen data is fictional.
