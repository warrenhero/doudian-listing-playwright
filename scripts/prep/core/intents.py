"""② 类默认值：意图 → 到类目选项里找对应项；标了 direct 的字段无对应项也直接填值（抖店填写时再新建/手动输入）。"""
from __future__ import annotations

import json
from pathlib import Path

INTENTS_PATH = Path(__file__).resolve().parents[3] / "resources" / "config" / "intents.json"


def load_intents(path: Path = INTENTS_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def intents_for(cid: str | int | None, path: Path = INTENTS_PATH) -> dict:
    """`"*"` 通用意图 + 按类目 cid 配置的专属意图。

    专属意图只按 cid 匹配，不按叶子名：同名叶子（童装/男装/女装的「卫衣」「半身裙」）选项不同，
    按名字套用会把女装默认值写进别的类目。
    """
    data = load_intents(path)
    specific = data.get(str(cid)) if cid not in (None, "") else None
    return {**(data.get("*") or {}), **(specific or {})}


def resolve_intent(spec: dict, rule: dict | None) -> dict:
    candidates = (rule or {}).get("candidates") or []
    options = spec.get("options") or []
    for cand in candidates:
        if cand in options:
            return {"value": cand, "source": "默认值"}
    if candidates and (rule or {}).get("direct"):
        return {"value": candidates[0], "source": "默认值", "needs_create": True}
    return {"value": None, "pending": True, "candidate": candidates[0] if candidates else None}
