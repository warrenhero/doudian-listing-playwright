"""水洗标 OCR 入 Base：python scripts/prep/cli/apply_ocr.py --base-token T --product <rid> --washlabel <回复.json>

--washlabel 是豆包技能"图片OCR验证"对一张水洗标的原始回复（存成文件，允许带解释/代码块）。
adapt_ocr → validate_parts；任一件合计不为 100 或回复无法解析 → 不写任何材质行。
ERP 的「面料成分/里料成分」有值：以 ERP 为准，OCR 只做交叉核对；不一致时把 ERP 行标「待确认」，
证据里列出两边，不覆盖 ERP 值。ERP 没有可用成分时才写 面料材质 / 里料材质 / 里料材质成分含量。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cli._common import (MATERIAL_KEYS, MATERIAL_SOURCES, SOURCES, erp_fabric_text, erp_parts,  # noqa: E402
                         load_config, make_store, material_rows, parts_signature, rules_for, run)
from core.fields import build_field_rows  # noqa: E402
from core.intents import intents_for, resolve_intent  # noqa: E402
from core.materials import ROLES, validate_parts  # noqa: E402
from core.ocr_adapter import adapt_ocr  # noqa: E402


def mismatches(erp_parts_: list[dict], ocr_parts: list[dict]) -> list[dict]:
    erp, got = parts_signature(erp_parts_), parts_signature(ocr_parts)
    return [{"part": ROLES.get(i, f"部件{i}"), "erp": erp.get(i), "ocr": got.get(i)}
            for i in sorted(set(erp) | set(got)) if erp.get(i) != got.get(i)]


def _summary(parts: list[dict]) -> str:
    blocks = []
    for part in parts:
        role = ROLES.get(part["index"], f"部件{part['index']}")
        blocks.append(f"{role}: " + " ".join(f"{c['percent']:g}%{c['name']}" for c in part["components"]))
    return "；".join(blocks)


def apply_origin(store, rid: str, adapted: dict) -> None:
    """产地：已验证且原文就是平台选项才采用 OCR；待确认不用原文，改写类目默认值并在证据里说明。"""
    status, raw = adapted.get("origin_status"), adapted.get("origin_raw")
    origin = adapted.get("origin")
    if origin is None and not raw:
        return
    _, rules = rules_for(store, rid)
    if not rules:
        return
    spec = next((f for f in rules["fields"] if f["key"] == "产地"), None)
    if not spec:
        return
    if status == "待确认":
        rule = intents_for(rules.get("category_id")).get("产地")
        if not rule:
            return
        cell = resolve_intent(spec, rule)
        value = cell.get("value")
        if value in (None, ""):
            return
        evidence = (f"水洗标 OCR 产地待确认（原文：{raw or '未识别'}），不采用 OCR 产地，"
                    f"改用默认值「{value}」（意图「{rule.get('intent')}」）")
        cells = {"产地": {"value": value, "source": "默认值", "evidence": evidence}}
    elif origin in (spec.get("options") or []):
        cells = {"产地": {"value": origin, "source": "水洗标OCR", "evidence": f"水洗标 OCR 产地已验证：{origin}"}}
    else:
        return
    store.write_field_rows(rid, build_field_rows([spec], cells), SOURCES)


def apply(args, exec) -> dict:
    raw = Path(args.washlabel).read_text(encoding="utf-8")
    out = {"written": [], "pending": [], "material_errors": [], "ocr_error": None, "ocr_erp_mismatch": [],
           "unmapped_sections": [], "origin": None}
    try:
        adapted = adapt_ocr(raw, load_config("section-map.json"))
        checked = validate_parts(adapted)
    except (ValueError, AttributeError, TypeError, KeyError) as exc:
        out["ocr_error"] = f"OCR 回复无法使用（按 OCR 失败处理，材质进缺项）: {exc}"
        return out
    out.update(unmapped_sections=adapted["unmapped"], origin=adapted["origin"],
               warnings=adapted.get("warnings", []))
    if not checked["ok"]:
        out["material_errors"] = checked["errors"]
        return out

    store = make_store(args.base_token, exec)
    apply_origin(store, args.product, adapted)
    erp_text = erp_fabric_text(json.loads(store.get_product(args.product).get("源事实JSON") or "{}").get("ERP") or {})
    erp = erp_parts(erp_text) if erp_text else {"parts": []}
    erp_usable = bool(erp["parts"]) and validate_parts(erp)["ok"]
    out["ocr_erp_mismatch"] = mismatches(erp["parts"], checked["parts"]) if erp_usable else []
    if erp_usable:
        if out["ocr_erp_mismatch"]:
            evidence = (f"ERP 与 OCR 不一致，以 ERP 为准，待运营确认。ERP: {_summary(erp['parts'])}；"
                        f"OCR: {_summary(checked['parts'])}")
            out["pending"] = store.mark_pending(args.product, MATERIAL_KEYS, evidence)
        return out  # ERP 有可用值时不覆盖
    rows = material_rows(checked["parts"], "水洗标OCR", f"水洗标 OCR: {Path(args.washlabel).name}")
    store.write_field_rows(args.product, rows, MATERIAL_SOURCES)
    out["written"] = [r["字段键"] for r in rows]
    return out


def main(argv: list[str] | None = None, exec=None) -> int:
    p = argparse.ArgumentParser(description="水洗标 OCR 结果入 Base")
    p.add_argument("--base-token", help="可省：默认用 bootstrap 记下的 Base")
    p.add_argument("--product", required=True, help="商品 record_id")
    p.add_argument("--washlabel", required=True, help="图片OCR验证 原始回复文件")
    args = p.parse_args(argv)
    return run(lambda: apply(args, exec))


if __name__ == "__main__":
    sys.exit(main())
