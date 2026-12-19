import json
import unittest
from pathlib import Path

from core.intents import intents_for, load_intents, resolve_intent

SKILL = Path(__file__).resolve().parents[4]
CONFIG = SKILL / "resources" / "config"
RULES_DIR = SKILL / "references" / "prep" / "field-rules"
INTENTS = json.loads((CONFIG / "intents.json").read_text(encoding="utf-8"))
KLASS = json.loads((CONFIG / "klass-map.json").read_text(encoding="utf-8"))
INDEX = json.loads((CONFIG / "categories_index.json").read_text(encoding="utf-8"))
# 意图按 cid 配置：只覆盖女装三个类目；同名叶子的男装/童装 cid 只套 "*" 通用意图。
CIDS = {"卫衣": "1000003351", "半身裙": "1000003347", "针织衫": "1000008296"}
SAME_LEAF_OTHER_CIDS = ("1000003410", "1000003309", "1000003308", "1000008133",
                        "1000008166", "1000003312")
# 2026-12-01 会议：这些候选平台现有选项里没有，需在正常入口新建（A 段先标待确认）
NEEDS_CREATE = {
    ("卫衣", "服装版型", "常规"), ("针织衫", "服装版型", "常规"),
    ("卫衣", "袖型", "常规"),
}


def load_specs(cid):
    data = json.loads((RULES_DIR / f"{cid}.json").read_text(encoding="utf-8"))
    return {f["key"]: f for f in data["fields"]}


def resolve(cat, key):
    spec = load_specs(CIDS[cat])[key]
    return resolve_intent(spec, INTENTS[CIDS[cat]].get(key))


class IntentsTest(unittest.TestCase):
    def test_candidate_found_filled(self):
        cell = resolve("卫衣", "适用人群")
        self.assertEqual(cell["value"], "女")
        self.assertEqual(cell["source"], "默认值")

    def test_candidate_missing_is_pending_with_new_option_hint(self):
        cell = resolve("卫衣", "服装版型")
        self.assertTrue(cell["pending"])
        self.assertIsNone(cell["value"])
        self.assertEqual(cell["candidate"], "常规")

    def test_no_candidate_in_options_is_pending(self):
        spec = {"key": "厚度", "type": "select", "options": ["厚款"], "allow_custom": True}
        cell = resolve_intent(spec, {"intent": "常规", "candidates": ["常规款"]})
        self.assertTrue(cell["pending"])
        self.assertEqual(cell["candidate"], "常规款")
        self.assertIsNone(cell["value"])

    def test_first_existing_candidate_wins(self):
        spec = {"key": "x", "options": ["b", "c"]}
        cell = resolve_intent(spec, {"intent": "i", "candidates": ["a", "b", "c"]})
        self.assertEqual(cell["value"], "b")

    def test_direct_flag_fills_value_even_when_option_absent(self):
        spec = {"key": "适用年龄", "type": "single", "options": ["18-24"]}
        cell = resolve_intent(spec, {"intent": "18岁以上", "candidates": ["18岁以上"], "direct": True})
        self.assertEqual(cell["value"], "18岁以上")
        self.assertFalse(cell.get("pending"))
        self.assertTrue(cell["needs_create"])

    def test_age_18_plus_is_filled_directly(self):
        for cat in CIDS:
            cell = resolve(cat, "适用年龄")
            self.assertEqual(cell["value"], "18岁以上", cat)
            self.assertFalse(cell.get("pending"), cat)

    def test_brand_ange_quyang_is_filled_directly(self):
        for cat in CIDS:
            cell = resolve(cat, "品牌")
            self.assertEqual(cell["value"], "ANGE QUYANG", cat)
            self.assertFalse(cell.get("pending"), cat)

    def test_season_autumn_winter_is_filled_directly(self):
        for cat in CIDS:
            cell = resolve(cat, "适用季节")
            self.assertEqual(cell["value"], "秋冬", cat)
            self.assertFalse(cell.get("pending"), cat)

    def test_thickness_defaults_to_regular_without_confirmation(self):
        for cat in CIDS:
            cell = resolve(cat, "厚度")
            self.assertEqual(cell["value"], "常规款", cat)
            self.assertFalse(cell.get("pending"), cat)

    def test_sleeve_defaults_to_regular(self):
        self.assertEqual(resolve("针织衫", "袖型")["value"], "常规")
        cell = resolve("卫衣", "袖型")  # 卫衣现有选项无「常规」，需新建
        self.assertTrue(cell["pending"])
        self.assertEqual(cell["candidate"], "常规")

    def test_style_stays_casual(self):
        for cat in CIDS:
            self.assertEqual(resolve(cat, "风格")["value"], "休闲风")

    def test_common_intents_apply_to_categories_without_specific_rules(self):
        self.assertEqual(intents_for("1000003338")["品牌"]["candidates"], ["ANGE QUYANG"])
        self.assertTrue(intents_for("1000003338")["品牌"].get("direct"))
        self.assertEqual(intents_for(None)["品牌"]["candidates"], ["ANGE QUYANG"])

    def test_category_intents_override_common_intents(self):
        merged = intents_for("1000003351")
        self.assertEqual(merged["品牌"]["candidates"], ["ANGE QUYANG"])
        self.assertIn("适用年龄", merged)

    def test_same_leaf_other_categories_get_only_common_intents(self):
        # 同名叶子跨性别/年龄：男装卫衣、童装卫衣、童装半身裙等不能套用女装专属意图
        for cid in SAME_LEAF_OTHER_CIDS:
            self.assertIn(cid, {str(e["category_id"]) for e in INDEX}, cid)
            merged = intents_for(cid)
            self.assertEqual(set(merged), {"品牌"}, cid)
            for key in ("适用年龄", "适用季节", "适用人群", "厚度", "风格"):
                self.assertNotIn(key, merged, (cid, key))

    def test_intent_keys_are_known_category_ids(self):
        known = {str(e["category_id"]) for e in INDEX}
        for key in load_intents():
            if key == "*":
                continue
            self.assertIn(key, known, key)
            self.assertNotIn(key, ("卫衣", "半身裙", "针织衫"), "专属意图必须按 cid 配置，不能按叶子名")

    def test_every_specific_intent_field_exists_in_that_cid_rule(self):
        for cid in (c for c in load_intents() if c != "*"):
            specs = load_specs(cid)
            for key in load_intents()[cid]:
                self.assertIn(key, specs, (cid, key))

    def test_load_intents(self):
        self.assertEqual(load_intents()["1000003351"]["适用年龄"]["candidates"], ["18岁以上"])

    def test_plus_size_intent_removed(self):
        for cid in (CIDS["卫衣"], CIDS["针织衫"]):
            self.assertNotIn("是否加大码", INTENTS[cid])

    def test_all_candidates_are_options_need_create_or_direct(self):
        for cat, cid in CIDS.items():
            specs = load_specs(cid)
            for key, rule in INTENTS[cid].items():
                self.assertIn(key, specs, (cat, key))
                for cand in rule["candidates"]:
                    if cand in specs[key]["options"] or rule.get("direct"):
                        continue
                    self.assertIn((cat, key, cand), NEEDS_CREATE, (cat, key, cand))

    def test_klass_map_covers_required_fields(self):
        for cat, cid in CIDS.items():
            for f in load_specs(cid).values():
                if f["required"]:
                    self.assertIn(f["key"], KLASS, (cat, f["key"]))
        self.assertEqual(KLASS["填充物种类"], 4)
        self.assertEqual(KLASS["弹力"], 4)  # 按面料成分推算，不是默认值也不看图

    def test_vision_fields(self):
        for k in ("服装版型", "袖型", "款式", "图案", "组合件数", "服装口袋样式", "厚度"):
            self.assertEqual(KLASS[k], 3, k)
            for cat, cid in CIDS.items():
                spec = load_specs(cid).get(k)
                if spec:
                    self.assertEqual(spec["klass"], 3, (cat, k))

    def test_no_duplicate_options_in_intent_fields(self):
        for cid in (c for c in load_intents() if c != "*"):
            specs = load_specs(cid)
            for key in load_intents()[cid]:
                options = specs[key].get("options") or []
                self.assertEqual(len(options), len(set(options)), (cid, key))

    def test_accessory_material_is_not_looked_at(self):
        for cat, cid in CIDS.items():
            self.assertNotEqual(load_specs(cid)["辅料材质"]["klass"], 3, cat)
            self.assertNotIn("vision_options", load_specs(cid)["辅料材质"], cat)


if __name__ == "__main__":
    unittest.main()
