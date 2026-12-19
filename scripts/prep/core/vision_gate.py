"""看图结果门禁：仅放行 klass==3 字段；低置信度、选项非法、看到了没有对应选项的部件，一律待确认。"""
from __future__ import annotations

# 与 references/prep/vision-prompt.md 对齐：这些字段即使规则里标成 klass==3 也不让看图模型写。
NEVER_VISION_FIELDS = frozenset({"流行元素", "下摆设计", "是否含填充物", "辅料材质"})


def in_options(spec: dict, value) -> bool:
    if spec.get("type") != "select":
        return True
    options = spec.get("vision_options") or spec.get("options") or []
    values = value if isinstance(value, list) else [value]
    if isinstance(value, list) and not spec.get("multi"):
        return False
    return bool(values) and all(v in options for v in values)


def gate_vision(vision: dict, specs: list[dict], threshold: float,
                always_confirm: list[str] | tuple = ()) -> dict[str, dict]:
    if not isinstance(vision, dict):
        raise ValueError("看图回复不是 JSON 对象")
    items = vision.get("items")
    if not isinstance(items, list):
        raise ValueError("看图回复缺少 items 数组")  # 空对象/items 为 null 是格式错误，不能当「什么都没看到」
    by_key = {s["key"]: s for s in specs if s.get("klass") == 3 and s["key"] not in NEVER_VISION_FIELDS}
    result: dict[str, dict] = {}
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("看图回复 items 里有非对象元素")
        spec = by_key.get(it.get("key"))
        if spec is None:
            continue
        value, conf, evidence = it.get("value"), it.get("confidence"), it.get("evidence", "")
        unmatched = it.get("unmatched")
        if unmatched:
            result[spec["key"]] = {"value": None, "source": None, "confidence": conf, "evidence": evidence,
                                   "pending": True, "candidate": value, "unmatched": unmatched}
        elif conf is not None and conf >= threshold and value not in (None, "") and in_options(spec, value):
            if spec["key"] in always_confirm:  # 看得再准也要运营点头：只给候选，不写值
                result[spec["key"]] = {"value": None, "source": None, "confidence": conf, "evidence": evidence,
                                       "pending": True, "candidate": value, "confirm_required": True}
            else:
                result[spec["key"]] = {"value": value, "source": "看图", "confidence": conf, "evidence": evidence}
        else:
            result[spec["key"]] = {"value": None, "source": None, "confidence": conf,
                                   "evidence": evidence, "pending": True, "candidate": value}
    return result
