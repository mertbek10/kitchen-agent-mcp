"""MCP tool şemalarını LLM sağlayıcılarına uygun hale getirir.

MCP server, tool parametrelerini Pydantic'in ürettiği JSON Schema ile tanımlar.
Bu şemada LLM API'lerinin her zaman sevmediği yapılar olabiliyor:
  - "$defs" + "$ref" (iç içe modeller, ör. ShoppingItem)
  - "anyOf": [{...}, {"type": "null"}]  (Optional parametreler)
  - "title" alanları (gereksiz gürültü)
clean_schema() bunları sadeleştirir. Anlam değişmez: opsiyonel alanlar zaten "required" listesinde değildir.
"""

from __future__ import annotations

import copy
from typing import Any


def clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    schema = copy.deepcopy(schema)
    defs = schema.pop("$defs", {}) or schema.pop("definitions", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, list):
            return [resolve(n) for n in node]
        if not isinstance(node, dict):
            return node

        if "$ref" in node:  # "#/$defs/ShoppingItem" -> tanımın kendisi
            name = node["$ref"].split("/")[-1]
            merged = {**defs.get(name, {}), **{k: v for k, v in node.items() if k != "$ref"}}
            return resolve(merged)

        if "anyOf" in node:  # Optional[X] -> X
            non_null = [s for s in node["anyOf"] if s.get("type") != "null"]
            if len(non_null) == 1:
                rest = {k: v for k, v in node.items() if k != "anyOf"}
                return resolve({**non_null[0], **rest})

        out = {}
        for k, v in node.items():
            if k == "title":
                continue
            if k == "default" and v is None:  # "default": null gereksiz
                continue
            if k == "properties" and isinstance(v, dict):
                # properties içindeki anahtarlar parametre adı: "title" adlı bir parametre olsa bile silinmemeli
                out[k] = {pname: resolve(pschema) for pname, pschema in v.items()}
            else:
                out[k] = resolve(v)
        return out

    cleaned = resolve(schema)
    cleaned.setdefault("type", "object")
    cleaned.setdefault("properties", {})
    return cleaned
