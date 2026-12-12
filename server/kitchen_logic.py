"""Tool'ların saf iş mantığı (MCP'den bağımsız).

Neden ayrı dosya?
- kitchen_server.py sadece "MCP kabuğu": bu fonksiyonları MCP tool'u olarak yayınlar.
- Mantık burada olduğu için MCP veya LLM olmadan unit test yazabiliyoruz (tests/test_kitchen_logic.py).

Hata kuralı: Geçersiz girdi veya yapılamayan bir işlem KitchenError fırlatır.
Server bu hatayı MCP ToolError'a çevirir, client tarafına is_error=True olarak ulaşır.
"Sonuç bulunamadı" ise HATA DEĞİLDİR: normal bir sonuç olarak döner (ör. result_count=0).
Bu ayrım önemli: ajan ikisine farklı tepki vermeli.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import data_store as store

# Her mutfakta olduğu varsayılan temel malzemeler: stok kontrolüne girmezler.
BASIC_STAPLES = {"salt", "black pepper", "water", "red pepper flakes", "cumin", "dried mint", "sugar"}
EXPIRING_SOON_DAYS = 2  # SKT'sine bu kadar veya daha az gün kalan ürün "expiring_soon" sayılır
MAX_SERVINGS = 12


class KitchenError(Exception):
    """Tool'un yapamadığı / reddettiği işlem. Mesajı LLM okuyacağı için açıklayıcı olmalı."""


# ---------------------------------------------------------------- yardımcılar

def _norm(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _singular(word: str) -> str:
    """Çok basit tekilleştirme: 'tomatoes' -> 'tomato', 'eggs' -> 'egg'."""
    if word.endswith("oes"):
        return word[:-2]
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _key(name: str) -> str:
    """Karşılaştırma anahtarı: küçük harf + tekil."""
    return " ".join(_singular(w) for w in _norm(name).split())


def _token_match(query: str, name: str) -> bool:
    """Sorgunun tüm kelimeleri isimde geçiyor mu? 'chicken' -> 'chicken breast' (evet), 'egg' -> 'eggplant' (hayır)."""
    q_tokens = _key(query).split()
    n_tokens = _key(name).split()
    return bool(q_tokens) and all(t in n_tokens for t in q_tokens)


def _num(x: float) -> float | int:
    """Gösterim için sayıyı yuvarlar: 2.0 -> 2, 0.333333 -> 0.33."""
    x = round(float(x), 2)
    return int(x) if x.is_integer() else x


def _is_basic(name: str) -> bool:
    return _key(name) in {_key(s) for s in BASIC_STAPLES}


def _status(expires: str, today: dt.date) -> tuple[str, int]:
    days_left = (dt.date.fromisoformat(expires) - today).days
    if days_left < 0:
        return "expired", days_left
    if days_left <= EXPIRING_SOON_DAYS:
        return "expiring_soon", days_left
    return "fresh", days_left


def _available(pantry: list[dict], name: str, unit: str, today: dt.date) -> float:
    """Tarif hesaplarında kullanılabilir miktar: aynı isim + aynı birim + süresi GEÇMEMİŞ ürünler."""
    total = 0.0
    for item in pantry:
        if _key(item["name"]) == _key(name) and item["unit"] == unit:
            if _status(item["expires"], today)[0] != "expired":
                total += item["quantity"]
    return total


def _has_only_expired(pantry: list[dict], name: str, today: dt.date) -> bool:
    same = [i for i in pantry if _key(i["name"]) == _key(name)]
    return bool(same) and all(_status(i["expires"], today)[0] == "expired" for i in same)


def _validate_servings(servings: int) -> None:
    if not isinstance(servings, int) or servings < 1 or servings > MAX_SERVINGS:
        raise KitchenError(f"servings must be an integer between 1 and {MAX_SERVINGS}, got {servings!r}.")


def _get_recipe(recipe_id: int) -> dict:
    recipes = store.load_recipes()
    for r in recipes:
        if r["id"] == recipe_id:
            return r
    raise KitchenError(
        f"Recipe id {recipe_id} does not exist. Valid ids are 1-{max(r['id'] for r in recipes)}. "
        "Use search_recipes to find the right id."
    )


def valid_tags() -> list[str]:
    return sorted({t for r in store.load_recipes() for t in r["tags"]})


def _recipe_status(recipe: dict, servings: int, pantry: list[dict], today: dt.date) -> dict:
    """Bir tarifin verilen porsiyon için stokla karşılaştırması: eksikler, SKT'si yaklaşan kullanılan ürünler."""
    status_by_key = {}
    for item in pantry:
        st, _ = _status(item["expires"], today)
        status_by_key.setdefault(_key(item["name"]), set()).add(st)

    missing, uses_expiring, scaled = [], [], []
    for ing in recipe["ingredients"]:
        need = ing["quantity"] * servings
        scaled.append({"name": ing["name"], "quantity": _num(need), "unit": ing["unit"]})
        if _is_basic(ing["name"]):
            continue
        have = _available(pantry, ing["name"], ing["unit"], today)
        if have + 1e-9 < need:
            entry = {"name": ing["name"], "missing_quantity": _num(need - have), "unit": ing["unit"]}
            if _has_only_expired(pantry, ing["name"], today):
                entry["note"] = "in pantry but EXPIRED, cannot be used"
            missing.append(entry)
        if "expiring_soon" in status_by_key.get(_key(ing["name"]), set()):
            uses_expiring.append(ing["name"])
    return {"missing": missing, "uses_expiring": uses_expiring, "scaled": scaled}


# ---------------------------------------------------------------- TOOL 1

def check_pantry(ingredient: str | None = None, today: dt.date | None = None) -> dict[str, Any]:
    today = today or dt.date.today()
    pantry = store.load_pantry()
    items = []
    for it in pantry:
        st, days_left = _status(it["expires"], today)
        items.append({"name": it["name"], "quantity": _num(it["quantity"]), "unit": it["unit"],
                      "expires": it["expires"], "days_left": days_left, "status": st})

    if ingredient:
        if not ingredient.strip():
            raise KitchenError("ingredient must not be empty. Omit it to list the whole pantry.")
        if _is_basic(ingredient):
            return {"ingredient": ingredient, "found": True, "always_available": True,
                    "message": f"'{ingredient}' is a basic staple and is always assumed to be available."}
        found = [i for i in items if _token_match(ingredient, i["name"])]
        if not found:
            return {"ingredient": ingredient, "found": False,
                    "message": f"'{ingredient}' is not in the pantry.",
                    "pantry_item_names": sorted(i["name"] for i in items)}
        return {"ingredient": ingredient, "found": True, "items": found}

    return {
        "date": today.isoformat(),
        "total_items": len(items),
        "items": items,
        "expiring_soon": [i["name"] for i in items if i["status"] == "expiring_soon"],
        "expired": [i["name"] for i in items if i["status"] == "expired"],
        "always_available_staples": sorted(BASIC_STAPLES),
        "note": "Expired items cannot be used in recipes.",
    }


# ---------------------------------------------------------------- TOOL 2

def search_recipes(query: str | None = None, must_include: list[str] | None = None,
                   max_time_min: int | None = None, tag: str | None = None,
                   servings: int = 2, limit: int = 5, today: dt.date | None = None) -> dict[str, Any]:
    today = today or dt.date.today()
    _validate_servings(servings)
    if not isinstance(limit, int) or not 1 <= limit <= 10:
        raise KitchenError(f"limit must be between 1 and 10, got {limit!r}.")
    if max_time_min is not None and max_time_min <= 0:
        raise KitchenError(f"max_time_min must be a positive number of minutes, got {max_time_min!r}.")
    tags = valid_tags()
    if tag is not None and _norm(tag) not in tags:
        raise KitchenError(f"Unknown tag '{tag}'. Valid tags: {', '.join(tags)}.")

    pantry = store.load_pantry()
    results = []
    for r in store.load_recipes():
        if query and _norm(query) not in _norm(r["name"]) and not _token_match(query, r["name"]):
            continue
        if max_time_min is not None and r["time_min"] > max_time_min:
            continue
        if tag is not None and _norm(tag) not in r["tags"]:
            continue
        if must_include and not all(any(_token_match(m, ing["name"]) for ing in r["ingredients"]) for m in must_include):
            continue
        st = _recipe_status(r, servings, pantry, today)
        results.append((r, st))

    # Sıralama: önce eksik malzemesi az olan, sonra SKT'si yaklaşan ürünleri daha çok kullanan, sonra daha kısa süren
    results.sort(key=lambda x: (len(x[1]["missing"]), -len(x[1]["uses_expiring"]), x[0]["time_min"], x[0]["id"]))

    recipes_out = [
        {
            "id": r["id"], "name": r["name"], "time_min": r["time_min"], "difficulty": r["difficulty"],
            "tags": r["tags"],
            "can_cook_now": not st["missing"],
            "missing_ingredients": st["missing"],
            "uses_expiring_soon": st["uses_expiring"],
            "ingredients_for_servings": st["scaled"],
        }
        for r, st in results[:limit]
    ]
    out: dict[str, Any] = {
        "servings": servings,
        "filters": {"query": query, "must_include": must_include, "max_time_min": max_time_min, "tag": tag},
        "result_count": len(results),
        "returned": len(recipes_out),
        "recipes": recipes_out,
    }
    if not results:
        out["suggestion"] = ("No recipe matched all filters. Try relaxing or removing a filter "
                             "(tag, max_time_min, must_include or query).")
    return out


# ---------------------------------------------------------------- TOOL 3

def suggest_substitute(ingredient: str, quantity: float | None = None, today: dt.date | None = None) -> dict[str, Any]:
    today = today or dt.date.today()
    if not ingredient or not ingredient.strip():
        raise KitchenError("ingredient must not be empty.")
    if quantity is not None and quantity <= 0:
        raise KitchenError(f"quantity must be positive, got {quantity!r}.")

    table = store.load_substitutes()
    match = next((k for k in table if _key(k) == _key(ingredient)), None)
    if match is None:
        return {"ingredient": ingredient, "has_substitute": False,
                "message": f"No known substitute for '{ingredient}'. Consider adding it to the shopping list."}

    pantry = store.load_pantry()
    q = quantity if quantity is not None else 1
    options = []
    for opt in table[match]:
        comps = []
        for c in opt["components"]:
            need = c["ratio"] * q
            if _is_basic(c["name"]):
                comps.append({"name": c["name"], "quantity": _num(need), "unit": c["unit"],
                              "in_pantry": True, "note": "basic staple"})
            else:
                have = _available(pantry, c["name"], c["unit"], today)
                comps.append({"name": c["name"], "quantity": _num(need), "unit": c["unit"],
                              "in_pantry": have + 1e-9 >= need, "available_quantity": _num(have)})
        options.append({"components": comps, "all_in_pantry": all(c["in_pantry"] for c in comps), "note": opt["note"]})

    return {"ingredient": match, "quantity_to_replace": _num(q), "has_substitute": True,
            "usable_now": any(o["all_in_pantry"] for o in options), "options": options}


# ---------------------------------------------------------------- TOOL 4

def calculate_nutrition(recipe_id: int, servings: int = 1,
                        max_calories_per_serving: int | None = None) -> dict[str, Any]:
    recipe = _get_recipe(recipe_id)
    _validate_servings(servings)
    if max_calories_per_serving is not None and max_calories_per_serving <= 0:
        raise KitchenError(f"max_calories_per_serving must be positive, got {max_calories_per_serving!r}.")

    per = recipe["nutrition"]
    out: dict[str, Any] = {
        "recipe_id": recipe["id"], "name": recipe["name"], "servings": servings,
        "per_serving": per,
        "total": {k: _num(v * servings) for k, v in per.items()},
    }
    if max_calories_per_serving is not None:
        out["max_calories_per_serving"] = max_calories_per_serving
        out["within_limit"] = per["calories"] <= max_calories_per_serving
        out["difference_kcal"] = per["calories"] - max_calories_per_serving
    return out


# ---------------------------------------------------------------- TOOL 5

def add_to_shopping_list(items: list[dict]) -> dict[str, Any]:
    if not items:
        raise KitchenError("items must contain at least one item.")
    clean = []
    for it in items:
        name = (it.get("name") or "").strip()
        qty = it.get("quantity")
        unit = (it.get("unit") or "").strip()
        if not name:
            raise KitchenError(f"Every item needs a name, got {it!r}.")
        if not isinstance(qty, (int, float)) or qty <= 0:
            raise KitchenError(f"Quantity for '{name}' must be a positive number, got {qty!r}.")
        if not unit:
            raise KitchenError(f"Unit for '{name}' must not be empty (e.g. g, ml, piece).")
        clean.append({"name": _norm(name), "quantity": float(qty), "unit": unit})

    current = store.load_shopping_list()
    for new in clean:
        existing = next((c for c in current if _key(c["name"]) == _key(new["name"]) and c["unit"] == new["unit"]), None)
        if existing:
            existing["quantity"] = round(existing["quantity"] + new["quantity"], 3)
        else:
            current.append(new)
    store.save_shopping_list(current)
    return {
        "added": [{**c, "quantity": _num(c["quantity"])} for c in clean],
        "shopping_list": [{**c, "quantity": _num(c["quantity"])} for c in current],
        "total_items": len(current),
    }


# ---------------------------------------------------------------- TOOL 6

def cook_recipe(recipe_id: int, servings: int, today: dt.date | None = None) -> dict[str, Any]:
    today = today or dt.date.today()
    recipe = _get_recipe(recipe_id)
    _validate_servings(servings)
    pantry = store.load_pantry()
    st = _recipe_status(recipe, servings, pantry, today)
    if st["missing"]:
        missing_txt = ", ".join(f"{m['name']} ({m['missing_quantity']} {m['unit']})" for m in st["missing"])
        raise KitchenError(
            f"Cannot cook '{recipe['name']}' for {servings} servings, not enough stock: missing {missing_txt}. "
            "Nothing was changed. Consider suggest_substitute or add_to_shopping_list."
        )

    used = []
    for ing in recipe["ingredients"]:
        if _is_basic(ing["name"]):
            continue
        need = ing["quantity"] * servings
        used.append({"name": ing["name"], "quantity": _num(need), "unit": ing["unit"]})
        # FEFO: önce son kullanma tarihi en yakın olanı tüket
        candidates = sorted(
            (i for i in pantry if _key(i["name"]) == _key(ing["name"]) and i["unit"] == ing["unit"]
             and _status(i["expires"], today)[0] != "expired"),
            key=lambda i: i["expires"],
        )
        for item in candidates:
            take = min(item["quantity"], need)
            item["quantity"] = round(item["quantity"] - take, 3)
            need -= take
            if need <= 1e-9:
                break

    pantry = [i for i in pantry if i["quantity"] > 1e-9]
    store.save_pantry(pantry)
    used_keys = {_key(u["name"]) for u in used}
    remaining = [{"name": i["name"], "quantity": _num(i["quantity"]), "unit": i["unit"]}
                 for i in pantry if _key(i["name"]) in used_keys]
    return {"cooked": recipe["name"], "servings": servings, "used": used,
            "remaining_of_used_items": remaining, "message": "Pantry updated."}
