"""Kitchen Assistant MCP Server.

Bu dosya kitchen_logic.py içindeki fonksiyonları MCP tool'u olarak yayınlar.
Client (agent/mcp_client.py) bu programı alt process olarak başlatır ve
stdin/stdout üzerinden JSON-RPC mesajlarıyla konuşur (stdio transport).

ÖNEMLİ: stdout protokol kanalıdır. Buraya print() ile bir şey yazmak protokolü bozar.
Log'lar her zaman stderr'e gider.

Tool açıklamaları (docstring'ler) çok önemli: LLM hangi tool'u ne zaman kullanacağına
bu açıklamalara bakarak karar veriyor. Client bunları list_tools() ile keşfediyor.

Elle çalıştırma (test için):  python server/kitchen_server.py
Bir tool'u kapatmak (demo için): DISABLED_TOOLS=suggest_substitute python server/kitchen_server.py
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Annotated, Any, Callable

from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

import kitchen_logic as logic

logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="[server] %(levelname)s %(message)s")
log = logging.getLogger("kitchen-server")

mcp = MCPServer(
    name="kitchen-assistant",
    instructions="Tools for a home kitchen: pantry stock, recipe search, substitutes, nutrition, "
                 "shopping list and cooking (stock update).",
)

DISABLED_TOOLS = {t.strip() for t in os.environ.get("DISABLED_TOOLS", "").split(",") if t.strip()}


def kitchen_tool(fn: Callable) -> Callable:
    """@mcp.tool() sarmalayıcısı. İki işi var:
    1) DISABLED_TOOLS içindeki tool'ları hiç kaydetmez (tool discovery demosu için).
    2) KitchenError'u MCP ToolError'a çevirir, beklenmeyen hataları loglar.
       Böylece client tarafına is_error=True ve okunabilir bir mesaj gider."""
    if fn.__name__ in DISABLED_TOOLS:
        log.info("tool disabled: %s", fn.__name__)
        return fn

    import functools

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        log.info("call %s %s", fn.__name__, kwargs)
        try:
            return fn(*args, **kwargs)
        except logic.KitchenError as e:
            log.info("tool error %s: %s", fn.__name__, e)
            raise ToolError(str(e)) from e
        except Exception as e:  # beklenmeyen hata: logla, kontrollü mesaj dön
            log.exception("unexpected error in %s", fn.__name__)
            raise ToolError(f"Internal error in {fn.__name__}: {type(e).__name__}: {e}") from e

    mcp.tool()(wrapper)
    return wrapper


# ============================================================ TOOLS

@kitchen_tool
def check_pantry(
    ingredient: Annotated[str | None, Field(description="Optional ingredient name in English (e.g. 'milk'). Omit to list the whole pantry.")] = None,
) -> dict:
    """Check what is in the user's pantry. Returns quantities, units, expiry dates and status
    (fresh / expiring_soon / expired). Without an ingredient it lists everything and highlights
    items that expire soon. Expired items cannot be used for cooking."""
    return logic.check_pantry(ingredient)


@kitchen_tool
def search_recipes(
    query: Annotated[str | None, Field(description="Words from the recipe name, e.g. 'pasta', 'soup', 'menemen'.")] = None,
    must_include: Annotated[list[str] | None, Field(description="Ingredient names (English) that the recipe must contain, e.g. ['chicken breast'].")] = None,
    max_time_min: Annotated[int | None, Field(description="Maximum preparation time in minutes.")] = None,
    tag: Annotated[str | None, Field(description="One tag: vegan, vegetarian, gluten-free, high-protein, breakfast, soup, salad, dessert.")] = None,
    servings: Annotated[int, Field(description="Number of servings (1-12). Missing-ingredient amounts are calculated for this.")] = 2,
    limit: Annotated[int, Field(description="Maximum number of recipes to return (1-10).")] = 5,
) -> dict:
    """Search the recipe database and compare each recipe with the CURRENT pantry stock.
    For every recipe it returns can_cook_now, the exact missing ingredients (scaled to the servings),
    and which expiring-soon pantry items it uses. Results are sorted: fewest missing ingredients first,
    then recipes that use expiring items, then shortest time. result_count=0 means nothing matched the filters."""
    return logic.search_recipes(query, must_include, max_time_min, tag, servings, limit)


@kitchen_tool
def suggest_substitute(
    ingredient: Annotated[str, Field(description="The missing ingredient in English, e.g. 'milk'.")],
    quantity: Annotated[float | None, Field(description="How much of it is missing, in the recipe's unit. Used to scale the substitute amounts.")] = None,
) -> dict:
    """Suggest substitutes for a missing ingredient and check whether the substitute components are
    available in the pantry right now (usable_now). Use it before adding something to the shopping list."""
    return logic.suggest_substitute(ingredient, quantity)


@kitchen_tool
def calculate_nutrition(
    recipe_id: Annotated[int, Field(description="Recipe id from search_recipes.")],
    servings: Annotated[int, Field(description="Number of servings (1-12).")] = 1,
    max_calories_per_serving: Annotated[int | None, Field(description="Optional calorie limit per serving. If given, the result says whether the recipe is within the limit.")] = None,
) -> dict:
    """Calculate calories, protein, carbs and fat for a recipe (per serving and total).
    If max_calories_per_serving is given, returns within_limit (true/false) and the difference in kcal."""
    return logic.calculate_nutrition(recipe_id, servings, max_calories_per_serving)


class ShoppingItem(BaseModel):
    name: str = Field(description="Item name in English.")
    quantity: float = Field(description="Positive amount.")
    unit: str = Field(description="Unit such as g, ml, piece, bunch.")


@kitchen_tool
def add_to_shopping_list(
    items: Annotated[list[ShoppingItem], Field(description="Items to add. Same name and unit are merged.")],
) -> dict:
    """Add items to the user's shopping list (this changes saved data). Returns the full updated list."""
    return logic.add_to_shopping_list([i.model_dump() for i in items])


@kitchen_tool
def cook_recipe(
    recipe_id: Annotated[int, Field(description="Recipe id from search_recipes.")],
    servings: Annotated[int, Field(description="Number of servings cooked (1-12).")],
) -> dict:
    """Record that the user cooked a recipe: subtracts the used ingredients from the pantry
    (this changes saved data). Fails with an error, changing nothing, if any ingredient is missing."""
    return logic.cook_recipe(recipe_id, servings)


if __name__ == "__main__":
    logic.store.ensure_data()
    log.info("starting kitchen-assistant MCP server (stdio)")
    mcp.run("stdio")
