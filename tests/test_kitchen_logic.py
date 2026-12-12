"""Tool iş mantığının unit testleri (MCP ve LLM yok, API anahtarı gerekmez).
Çalıştırma: python -m pytest tests -v
"""

import datetime as dt

import pytest

import data_store
import kitchen_logic as logic

TODAY = dt.date(2026, 12, 12)


@pytest.fixture(autouse=True)
def fresh_data(tmp_path, monkeypatch):
    monkeypatch.setenv("KITCHEN_DATA_DIR", str(tmp_path))
    data_store.reset_data(today=TODAY)


def test_check_pantry_lists_expiry_status():
    r = logic.check_pantry(today=TODAY)
    assert r["total_items"] == 23
    assert "zucchini" in r["expired"]
    assert {"milk", "chicken breast", "tomato", "parsley"} <= set(r["expiring_soon"])


def test_check_pantry_single_item_and_missing_item():
    assert logic.check_pantry("chicken", today=TODAY)["found"] is True       # kısmi eşleşme
    assert logic.check_pantry("eggs", today=TODAY)["items"][0]["name"] == "egg"  # çoğul -> tekil
    assert logic.check_pantry("mushroom", today=TODAY)["found"] is False
    assert logic.check_pantry("salt", today=TODAY)["always_available"] is True


def test_search_sorts_by_missing_then_expiring():
    r = logic.search_recipes(tag="breakfast", servings=2, today=TODAY)
    assert r["recipes"][0]["name"] == "Veggie Omelette"  # 0 eksik, SKT'si yaklaşan ürün kullanıyor, en kısa süre
    assert all(x["can_cook_now"] for x in r["recipes"][:3])


def test_search_reports_missing_ingredients_scaled():
    r = logic.search_recipes(query="crepes", servings=2, today=TODAY)
    crepe = r["recipes"][0]
    assert crepe["can_cook_now"] is False
    assert crepe["missing_ingredients"] == [{"name": "milk", "missing_quantity": 50, "unit": "ml"}]


def test_expired_items_are_not_usable():
    r = logic.search_recipes(query="mucver", servings=1, today=TODAY)
    missing = r["recipes"][0]["missing_ingredients"]
    assert missing[0]["name"] == "zucchini" and "EXPIRED" in missing[0]["note"]


def test_search_no_result_is_not_an_error():
    r = logic.search_recipes(tag="dessert", max_time_min=10, today=TODAY)
    assert r["result_count"] == 0 and "suggestion" in r


def test_search_invalid_inputs_raise():
    with pytest.raises(logic.KitchenError, match="Unknown tag"):
        logic.search_recipes(tag="keto", today=TODAY)
    with pytest.raises(logic.KitchenError, match="servings"):
        logic.search_recipes(servings=0, today=TODAY)


def test_substitute_checks_pantry():
    r = logic.suggest_substitute("milk", 50, today=TODAY)
    assert r["usable_now"] is True
    assert r["options"][0]["components"][0] == {"name": "yogurt", "quantity": 25, "unit": "g",
                                                "in_pantry": True, "available_quantity": 500}
    assert logic.suggest_substitute("mushroom", today=TODAY)["has_substitute"] is False


def test_nutrition_limit():
    r = logic.calculate_nutrition(2, servings=2, max_calories_per_serving=300)
    assert r["within_limit"] is False and r["difference_kcal"] == 10 and r["total"]["calories"] == 620
    assert logic.calculate_nutrition(1, 2, 300)["within_limit"] is True
    with pytest.raises(logic.KitchenError, match="does not exist"):
        logic.calculate_nutrition(99)


def test_shopping_list_merges_and_validates():
    logic.add_to_shopping_list([{"name": "Mushroom", "quantity": 100, "unit": "g"}])
    r = logic.add_to_shopping_list([{"name": "mushrooms", "quantity": 50, "unit": "g"}])
    assert r["total_items"] == 1 and r["shopping_list"][0]["quantity"] == 150
    with pytest.raises(logic.KitchenError):
        logic.add_to_shopping_list([{"name": "x", "quantity": 0, "unit": "g"}])


def test_cook_recipe_updates_stock_and_fails_safely():
    r = logic.cook_recipe(1, 2, today=TODAY)  # menemen x2: 4 yumurta
    assert next(i for i in r["remaining_of_used_items"] if i["name"] == "egg")["quantity"] == 2
    with pytest.raises(logic.KitchenError, match="not enough stock"):
        logic.cook_recipe(1, 2, today=TODAY)  # artık 2 yumurta kaldı -> yetmez
    eggs = logic.check_pantry("egg", today=TODAY)["items"][0]["quantity"]
    assert eggs == 2  # başarısız işlem hiçbir şeyi değiştirmedi
