"""Veri katmanı: JSON dosyalarını okur/yazar.

- Sabit veriler (tarifler, ikame tablosu) server/seed/ altında durur ve hiç değişmez.
- Değişen veriler (kiler/stok, alışveriş listesi) data/ altında durur.
  Bu klasörün yeri KITCHEN_DATA_DIR ortam değişkeniyle değiştirilebilir
  (testler kendi geçici klasörlerini kullanır, demo verisi bozulmaz).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = PROJECT_ROOT / "server" / "seed"


def data_dir() -> Path:
    """Değişken verinin klasörü (her çağrıda ortam değişkenine bakar)."""
    return Path(os.environ.get("KITCHEN_DATA_DIR", PROJECT_ROOT / "data"))


def _read_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json_atomic(path: Path, data: Any) -> None:
    """Önce geçici dosyaya yazıp sonra yer değiştirir.
    Yazma yarıda kesilirse eski dosya bozulmaz."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------- Sabit veriler ----------

def load_recipes() -> list[dict]:
    return _read_json(SEED_DIR / "recipes.json")["recipes"]


def load_substitutes() -> dict[str, list[dict]]:
    return _read_json(SEED_DIR / "substitutes.json")["substitutes"]


# ---------- Değişken veriler ----------

def reset_data(today: dt.date | None = None) -> None:
    """Kileri ve alışveriş listesini başlangıç haline döndürür.
    Son kullanma tarihleri 'bugün + N gün' olarak hesaplanır, böylece demo hangi gün yapılırsa yapılsın aynı davranır."""
    today = today or dt.date.today()
    seed = _read_json(SEED_DIR / "pantry_seed.json")["items"]
    pantry = [
        {
            "name": item["name"],
            "quantity": item["quantity"],
            "unit": item["unit"],
            "expires": (today + dt.timedelta(days=item["expires_in_days"])).isoformat(),
        }
        for item in seed
    ]
    _write_json_atomic(data_dir() / "pantry.json", {"items": pantry})
    _write_json_atomic(data_dir() / "shopping_list.json", {"items": []})


def ensure_data() -> None:
    """Veri dosyaları yoksa (ilk çalıştırma) oluşturur."""
    if not (data_dir() / "pantry.json").exists() or not (data_dir() / "shopping_list.json").exists():
        reset_data()


def load_pantry() -> list[dict]:
    ensure_data()
    return _read_json(data_dir() / "pantry.json")["items"]


def save_pantry(items: list[dict]) -> None:
    _write_json_atomic(data_dir() / "pantry.json", {"items": items})


def load_shopping_list() -> list[dict]:
    ensure_data()
    return _read_json(data_dir() / "shopping_list.json")["items"]


def save_shopping_list(items: list[dict]) -> None:
    _write_json_atomic(data_dir() / "shopping_list.json", {"items": items})
