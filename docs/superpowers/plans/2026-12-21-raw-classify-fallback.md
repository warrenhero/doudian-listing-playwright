# 原图自动分类与保真适配 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 当款目录 `03_成图` 九个用途目录都没有图片时，自动识别 `01_原始资料` 原图用途、写识别清单并生成平台合规的保真适配副本，让 A 段→B 段流程照常建出抖店草稿。

**Architecture:** 分类走本技能既有模式「准备缩略图 → 宿主多模态 Read → apply 脚本校验落盘」；适配走 Pillow 保真裁切/缩放，产物写 `02_图片处理/04_加工中间/适配/`，由 `ingest/folder.py` 在成图之后、原始资料之前作为第二层取图来源；不改 `01_原始资料`、不写 `03_成图`。

**Tech Stack:** Python 3.12、Pillow、openpyxl、unittest/pytest。

**Spec:** `docs/superpowers/specs/2026-12-21-raw-classify-fallback-design.md`

## Global Constraints

- 不自动 `git commit` / `git push`（用户明确要求）；全部任务完成后展示变更摘要。
- 不改动、移动、删除 `01_原始资料/` 文件；不写 `03_成图/`；适配产物只写 `02_图片处理/04_加工中间/适配/`。
- 分类 purpose 枚举固定为 `main/white_bg/detail/wash_label/model_size/spec/unknown`（与 `doudian-product-images` 识别清单一致），中文目录名 `主图/白底图/细节图/水洗标/模特尺码图/规格图/未识别`。
- 适配固定值：主图/白底图/规格图居中裁切 1:1 → 1200×1200 JPEG q90；细节图/模特尺码图等比缩放，宽 620–1290、高 ≤2000、<5MB；规格图文件名把 `/`、`／`、`\` 换成 `-`。
- 脚本都在技能根目录下运行；单行 JSON 输出到 stdout，错误走 `CliError`/`run()` 非 0 退出。
- 所有新代码先写失败测试再实现；测试命令在技能根目录用 `python -m pytest <路径> -q`。

## Review Focus

1. 识别清单是图片处理 skill 的 `{"purposes": {file: "英文id"}}` 且含 `unknown`：`unknown` 原图必须跳过，绝不能回退进「主图」。
2. 混合原图（手写尺码表 `2d690...jpg`、相机原片 `.JPG`、水洗标）分类结果：尺码表 → `model_size`、水洗标 → `wash_label`，且模型回复文件名大小写/扩展名不一致（`.JPG` vs `.jpg`）仍能对齐。
3. 多色款 ERP 颜色别名（`米白`→`米白色`）：适配规格图文件名必须与 `plan_media` 从 Base 读到的归一颜色一致。
4. 后续图片处理 skill 产出真实成图后：`03_成图` 必须优先于适配层；重复运行适配脚本幂等且清理计划外旧文件。
5. 适配后全套图片走 `fill_plan.assemble_images` + `check_images.check` 必须 `ok=true`，含单色无规格图走 `main_fallback`。

---

### Task 1: `core/raw_classify.py` 识别清单解析与分类回复校验

**Files:**
- Create: `scripts/prep/core/raw_classify.py`
- Test: `scripts/prep/tests/core/test_raw_classify.py`

**Interfaces:**
- Consumes: 无（纯标准库）
- Produces:
  - `PURPOSE_USES: dict[str, str]`（`main→主图`…`unknown→""`）
  - `PURPOSE_NAMES: dict[str, str]`（`unknown→未识别`，其余同 `PURPOSE_USES`）
  - `UNKNOWN_DIR = "未识别"`
  - `parse_identify(data: Any) -> dict` 返回 `{"purposes": dict[str,str], "spec_colors": dict[str,str], "errors": list[str]}`；`purposes` 值为中文用途或 `""`（明确未识别）
  - `normalize_reply(reply: Any, raw_names: list[str], colors: list[str]) -> dict` 返回 `{"purposes": {raw_name: purpose_id}, "spec_colors": {raw_name: raw_color}}`；校验失败 `raise ValueError(中文原因)`

- [ ] **Step 1: 写失败测试** `scripts/prep/tests/core/test_raw_classify.py`

```python
import unittest

from core.raw_classify import normalize_reply, parse_identify


class ParseIdentifyTest(unittest.TestCase):
    def test_purposes_format_maps_english_ids_and_unknown(self):
        data = {
            "purposes": {"a.JPG": "main", "b.jpg": "detail", "c.jpg": "wash_label",
                         "d.jpg": "model_size", "e.jpg": "spec", "f.jpg": "unknown"},
            "spec_colors": {"e.jpg": "蓝色"},
        }
        out = parse_identify(data)
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["purposes"], {"a.JPG": "主图", "b.jpg": "细节图", "c.jpg": "水洗标",
                                           "d.jpg": "模特尺码图", "e.jpg": "规格图", "f.jpg": ""})
        self.assertEqual(out["spec_colors"], {"e.jpg": "蓝色"})

    def test_spec_colors_derived_from_image_skill_selection_groups(self):
        data = {
            "purposes": {"black.jpg": "spec", "white.jpg": "spec", "main.jpg": "main"},
            "selection": {"colors": [{"name": "黑色", "images": ["black.jpg", "main.jpg"]},
                                     {"name": "白色", "images": ["white.jpg"]}]},
        }
        out = parse_identify(data)
        self.assertEqual(out["spec_colors"], {"black.jpg": "黑色", "white.jpg": "白色"})

    def test_legacy_items_format_still_parsed(self):
        data = {"items": [{"file": "a.jpg", "usage": "白底图"},
                          {"file": "b.jpg", "usage": "未识别"},
                          {"file": "c.jpg", "usage": "主图3x4"}]}
        out = parse_identify(data)
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["purposes"], {"a.jpg": "白底图", "b.jpg": ""})

    def test_invalid_purpose_recorded_as_error(self):
        out = parse_identify({"purposes": {"a.jpg": "banner"}})
        self.assertTrue(any("未知用途" in e for e in out["errors"]))

    def test_missing_sections_is_error(self):
        out = parse_identify({"foo": 1})
        self.assertTrue(out["errors"])


class NormalizeReplyTest(unittest.TestCase):
    def test_case_insensitive_and_stem_canonicalization(self):
        out = normalize_reply(
            {"images": [{"file": "_dsc0189.jpg", "purpose": "main"},
                        {"file": "DETAIL", "purpose": "detail"}]},
            ["_DSC0189.JPG", "detail.JPG"], ["蓝色"])
        self.assertEqual(out, {"purposes": {"_DSC0189.JPG": "main", "detail.JPG": "detail"},
                               "spec_colors": {}})

    def test_missing_extra_duplicate_unknown_purpose_and_no_main_rejected(self):
        raw = ["a.jpg", "b.jpg"]
        cases = [
            ({"images": [{"file": "a.jpg", "purpose": "main"}]}, "未分类"),
            ({"images": [{"file": "a.jpg", "purpose": "main"}, {"file": "b.jpg", "purpose": "detail"},
                         {"file": "x.jpg", "purpose": "detail"}]}, "不存在"),
            ({"images": [{"file": "a.jpg", "purpose": "main"}, {"file": "a.jpg", "purpose": "detail"}]}, "重复"),
            ({"images": [{"file": "a.jpg", "purpose": "main"}, {"file": "b.jpg", "purpose": "banner"}]}, "未知用途"),
            ({"images": [{"file": "a.jpg", "purpose": "detail"}, {"file": "b.jpg", "purpose": "detail"}]}, "主图"),
        ]
        for reply, message in cases:
            with self.assertRaises(ValueError) as ctx:
                normalize_reply(reply, raw, ["蓝色"])
            self.assertIn(message, str(ctx.exception))

    def test_spec_color_rules(self):
        reply = {"images": [{"file": "a.jpg", "purpose": "main"},
                            {"file": "s.jpg", "purpose": "spec"}]}
        self.assertEqual(normalize_reply(reply, ["a.jpg", "s.jpg"], ["蓝色"])["spec_colors"],
                         {"s.jpg": "蓝色"})
        with self.assertRaises(ValueError):
            normalize_reply(reply, ["a.jpg", "s.jpg"], ["蓝色", "黑色"])
        with self.assertRaises(ValueError):
            normalize_reply({"images": [{"file": "a.jpg", "purpose": "main"},
                                        {"file": "s.jpg", "purpose": "spec", "color": "绿色"}]},
                            ["a.jpg", "s.jpg"], ["蓝色"])

    def test_chinese_purpose_names_accepted(self):
        out = normalize_reply({"images": [{"file": "a.jpg", "purpose": "主图"},
                                          {"file": "b.jpg", "purpose": "未识别"}]},
                              ["a.jpg", "b.jpg"], [])
        self.assertEqual(out["purposes"], {"a.jpg": "main", "b.jpg": "unknown"})


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest scripts/prep/tests/core/test_raw_classify.py -q`
Expected: FAIL（`ModuleNotFoundError: core.raw_classify`）

- [ ] **Step 3: 实现 `scripts/prep/core/raw_classify.py`**

要点：
- 常量 `PURPOSE_USES`、`PURPOSE_NAMES`、`UNKNOWN_DIR`；中文用途名反向表 `{中文: id}`（`未识别→unknown`）。
- `parse_identify`：`purposes` 是 dict 时（即使是空字典）按新格式逐项转中文用途（`unknown`/`未识别` → `""`，非法值记入 `errors` 并跳过该项）；读 `spec_colors`（仅保留字符串键值）；再从 `selection.colors[].images` 给用途为 `规格图` 且尚无颜色的文件补色。否则 `items` 是 list 时按旧格式解析（允许 `主图/白底图/细节图/模特尺码图/规格图/水洗标/材质图`，`未识别/unknown → ""`，派生用途 `主图3x4/细节图3x4/模特尺码图3x4` 静默忽略，其它记 error）。两者都没有记 error `缺少 purposes 或 items`。
- `normalize_reply`：`isinstance(reply, dict)` 且 `images` 非空列表；文件名取 `Path(str).name`，先按小写全名匹配 `raw_names`，再按唯一 stem（忽略大小写）兜底，找不到报 `分类结果包含不存在的图片：…`；重复报 `分类结果重复：…`；用途支持英文 id 与中文用途名，非法报 `未知用途：file=value`；全部 `raw_names` 必须覆盖，缺报 `未分类的图片：…`；必须至少有 `main`，否则报 `分类结果没有主图(main)，请重看图片后重新回复`；`spec` 颜色按 Spec 5.2：有 `color` 时若 `colors` 非空必须精确命中否则报 `规格图 {name} 的颜色「{color}」不在 ERP 颜色列表：…`；无 `color` 时 `len(colors)==1` 自动补该色，`len(colors)>1` 报 `规格图 {name} 缺少 color（ERP 颜色：…）`，`colors` 为空则不记录。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest scripts/prep/tests/core/test_raw_classify.py -q`
Expected: 全部 PASS

---

### Task 2: `ingest/folder.py` 识别清单兼容、适配层与辅助函数

**Files:**
- Modify: `scripts/prep/ingest/folder.py`
- Test: `scripts/prep/tests/ingest/test_folder.py`

**Interfaces:**
- Consumes: Task 1 的 `parse_identify`
- Produces:
  - `ADAPTED_DIR = "02_图片处理/04_加工中间/适配"`
  - `latest_identify_path(root: str) -> str | None`
  - `read_identify(root: str, warnings: list[str] | None = None) -> tuple[str | None, dict]`（第二项结构同 `parse_identify`）
  - `raw_image_purposes(root: str, warnings: list[str] | None = None) -> dict[str, str]`（文件名→中文用途或 `""`；识别清单优先，无则 `_classify` 文件名回退，仍无则 `主图`）
  - `list_raw_images(root: str, warnings: list[str] | None = None) -> list[str]`（`01_原始资料` 平铺图片 basename，自然序）
  - `erp_styles(root: str, erp_parse=parse_erp_workbook, mapping: dict | None = None) -> list[dict] | None`
  - `has_final_images(root: str) -> bool`
  - `validate_folder(...)` 的 `images` 新增取图顺序：成图 → 适配层 → 识别清单/文件名回退原始资料

- [ ] **Step 1: 写失败测试**（追加到 `scripts/prep/tests/ingest/test_folder.py` 的 `NewLayoutTest` 之后新类）

```python
class RawFallbackTest(FolderCase):
    def base(self):
        self.touch("01_原始资料/商品资料.xlsx")

    def write_identify(self, data, name="识别清单_20261221-01.json"):
        rel = f"02_图片处理/01_识别/{name}"
        self.touch(rel)
        with open(os.path.join(self.root, *rel.split("/")), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

    def test_purposes_format_and_unknown_skipped(self):
        self.base()
        for n in ("MAIN.JPG", "D.JPG", "W.JPG", "BAD.JPG"):
            self.touch(f"01_原始资料/{n}")
        self.write_identify({"purposes": {"MAIN.JPG": "main", "D.JPG": "detail",
                                           "W.JPG": "wash_label", "BAD.JPG": "unknown"}})
        r = self.run_validate()
        self.assertEqual(r.images["主图"], ["01_原始资料/MAIN.JPG"])
        self.assertEqual(r.images["细节图"], ["01_原始资料/D.JPG"])
        self.assertEqual(r.images["水洗标"], ["01_原始资料/W.JPG"])
        self.assertNotIn("01_原始资料/BAD.JPG", sum(r.images.values(), []))
        self.assertTrue(any("未识别" in w for w in r.warnings))

    def test_adapted_layer_used_when_final_empty_and_final_wins(self):
        self.base()
        self.touch("01_原始资料/MAIN.JPG")
        self.touch("02_图片处理/04_加工中间/适配/主图/01_主图.jpg")
        self.write_identify({"purposes": {"MAIN.JPG": "main"}})
        r = self.run_validate()
        self.assertEqual(r.images["主图"], ["02_图片处理/04_加工中间/适配/主图/01_主图.jpg"])
        self.assertTrue(any("适配" in w for w in r.warnings))
        self.touch("03_成图/主图/01_主图.jpg")
        r2 = self.run_validate()
        self.assertEqual(r2.images["主图"], ["03_成图/主图/01_主图.jpg"])

    def test_adapted_spec_flat_files_collected(self):
        self.base()
        self.touch("02_图片处理/04_加工中间/适配/规格图/蓝色.jpg")
        self.write_identify({"purposes": {}})
        r = self.run_validate()
        self.assertEqual(r.images["规格图"], ["02_图片处理/04_加工中间/适配/规格图/蓝色.jpg"])

    def test_raw_image_purposes_and_list_raw_images(self):
        self.base()
        for n in ("A.jpg", "白底图_1.jpg", "X.jpg"):
            self.touch(f"01_原始资料/{n}")
        self.write_identify({"purposes": {"A.jpg": "main", "X.jpg": "unknown"}})
        from ingest.folder import list_raw_images, raw_image_purposes
        self.assertEqual(list_raw_images(self.root), ["A.jpg", "X.jpg", "白底图_1.jpg"])
        self.assertEqual(raw_image_purposes(self.root),
                         {"A.jpg": "主图", "X.jpg": "", "白底图_1.jpg": "白底图"})

    def test_has_final_images_and_erp_styles(self):
        from ingest.folder import erp_styles, has_final_images
        self.base()
        self.assertFalse(has_final_images(self.root))
        self.touch("03_成图/白底图/白底图.jpg")
        self.assertTrue(has_final_images(self.root))
        styles = erp_styles(self.root, lambda p, m: [style("wt7")], {})
        self.assertEqual(styles[0]["style_code"], "wt7")
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest scripts/prep/tests/ingest/test_folder.py -q`
Expected: 新测试 FAIL（ImportError 或断言失败）

- [ ] **Step 3: 修改 `scripts/prep/ingest/folder.py`**

要点：
- 顶部 `from core.raw_classify import parse_identify`；新增 `ADAPTED_DIR`。
- 抽出 `erp_styles()`；`erp_style_code()` 改为调用它并保持原测试行为。
- `latest_identify_path`：`01_识别/识别清单*.json` 自然序取最后一个。
- `read_identify`：读 JSON 失败 warning `识别清单解析失败，改用文件名回退: {exc}` 并返回 `(path, {"purposes": {}, "spec_colors": {}, "errors": [str(exc)]})`；成功调用 `parse_identify`，有 `errors` 且传了 warnings 时追加 `识别清单有无法识别的用途，已忽略: …`（最多前 3 条）。
- `_load_identify` 改为 `read_identify(root, warnings)[1]["purposes"]`。
- `list_raw_images`：`_scan_flat(root, RAW_DIR, warnings if warnings is not None else [])` 取 basename 列表。
- `raw_image_purposes`：按 `list_raw_images` 顺序；`identify = read_identify(...)[1]["purposes"]`；`name in identify` 用清单值（可为 `""`），否则 `_classify(name) or FALLBACK_USE`。
- `has_final_images`：`_final_dirs(root, [])` 扫各用途（`规格图` 允许一层子目录），任一非空返回 True。
- `_collect_new_layout`：扫完成图后对仍为空的 `FINAL_USES` 扫 `f"{ADAPTED_DIR}/{use}"`（不展开子目录），采用则加 warning `03_成图 为空，使用原图分类与适配副本: …`；`covered = {u for u in FINAL_USES if images[u]}`；遍历 `flat` 时 `name in identify` 且值为 `""` 则 `unknown_ignored += 1` 跳过，否则 `use = identify[name]`；不在清单走 `_classify`+fallback 原有逻辑；末尾 `unknown_ignored` 非 0 时 warning `有 {n} 张原图识别为未识别，已跳过`。原有未识别用途 warning 文案保持不变。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest scripts/prep/tests/ingest/test_folder.py -q`
Expected: 全部 PASS（含原有旧结构/新结构测试）

---

### Task 3: `core/raw_adapt.py` 缩略图 + `prepare_raw_classify.py` + 分类提示词

**Files:**
- Create: `scripts/prep/core/raw_adapt.py`
- Create: `scripts/prep/cli/prepare_raw_classify.py`
- Create: `references/prep/classify-raw-prompt.md`
- Test: `scripts/prep/tests/cli/test_raw_fallback.py`（新建）

**Interfaces:**
- Consumes: Task 2 的 `has_final_images`、`list_raw_images`、`read_identify`、`erp_styles`；常量 `RAW_DIR`、`IDENTIFY_DIR`、`INTERMEDIATE_DIR`、`CliError`、`run`
- Produces:
  - `core/raw_adapt.py` 的 `make_thumbnail(src: str, dst: str, edge: int = 768, quality: int = 80) -> list[int]`
  - CLI `prepare_raw_classify.py --folder F [--batch B]`，`build(args) -> dict`，`main(argv=None, exec=None)` 用 `run(lambda: build(args))`，输出：
    `{"folder", "final_empty", "need_classify", "batch", "raw_dir", "images", "thumbs": [{"file","thumb"}], "colors", "prompt": "references/prep/classify-raw-prompt.md", "reused_identify", "warnings"}`

- [ ] **Step 1: 写失败测试** 新建 `scripts/prep/tests/cli/test_raw_fallback.py`

```python
import contextlib
import importlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import openpyxl
from PIL import Image


def cli(name, args, **kw):
    mod = importlib.import_module(f"cli.{name}")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = mod.main(args, **kw)
    text = out.getvalue().strip()
    return code, (json.loads(text) if text else None), err.getvalue()


def make_xlsx(folder: Path, style="wt1", colors=("蓝色",)):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["款式编码", "商品编码", "颜色", "规格", "商品名称", "面料成分", "分类"])
    i = 0
    for c in colors:
        for s in ("XS", "S"):
            ws.append([style if i == 0 else None, f"0{style}{i}", c, s,
                       "卫衣" if i == 0 else None, "面料:100%棉" if i == 0 else None,
                       "卫衣" if i == 0 else None])
            i += 1
    wb.save(folder / "01_原始资料" / "商品资料.xlsx")


def make_jpg(path: Path, size=(400, 300), color=(120, 150, 200)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, "JPEG")


class RawFolderCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "wt1"
        (self.root / "01_原始资料").mkdir(parents=True)
        make_xlsx(self.root)

    def raw(self, name, **kw):
        make_jpg(self.root / "01_原始资料" / name, **kw)

    def write_identify(self, data, name="识别清单_20261220-01.json"):
        d = self.root / "02_图片处理" / "01_识别"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class PrepareRawClassifyTest(RawFolderCase):
    def test_final_not_empty_skips(self):
        self.raw("a.jpg")
        (self.root / "03_成图" / "主图").mkdir(parents=True)
        make_jpg(self.root / "03_成图" / "主图" / "01_主图.jpg", (10, 10))
        code, out, err = cli("prepare_raw_classify", ["--folder", str(self.root)])
        self.assertEqual(code, 0, err)
        self.assertFalse(out["final_empty"])
        self.assertFalse(out["need_classify"])

    def test_needs_classify_with_thumbs_colors_and_batch(self):
        self.raw("MAIN.JPG")
        self.raw("detail.jpg")
        code, out, err = cli("prepare_raw_classify", ["--folder", str(self.root),
                                                      "--batch", "20261221-01"])
        self.assertEqual(code, 0, err)
        self.assertTrue(out["final_empty"])
        self.assertTrue(out["need_classify"])
        self.assertEqual(out["batch"], "20261221-01")
        self.assertEqual(out["images"], ["MAIN.JPG", "detail.jpg"])
        self.assertEqual(out["colors"], ["蓝色"])
        self.assertEqual(out["prompt"], "references/prep/classify-raw-prompt.md")
        self.assertEqual(len(out["thumbs"]), 2)
        for item, name in zip(out["thumbs"], out["images"]):
            self.assertEqual(item["file"], name)
            self.assertTrue(Path(item["thumb"]).is_file())

    def test_reuses_covered_purposes_list(self):
        self.raw("a.jpg")
        self.raw("b.jpg")
        self.write_identify({"purposes": {"a.jpg": "main", "b.jpg": "unknown"}})
        code, out, err = cli("prepare_raw_classify", ["--folder", str(self.root)])
        self.assertEqual(code, 0, err)
        self.assertFalse(out["need_classify"])
        self.assertTrue(out["reused_identify"].endswith("识别清单_20261220-01.json"))

    def test_incomplete_or_invalid_list_needs_classify(self):
        self.raw("a.jpg")
        self.raw("b.jpg")
        self.write_identify({"purposes": {"a.jpg": "main"}})
        _, out, _ = cli("prepare_raw_classify", ["--folder", str(self.root)])
        self.assertTrue(out["need_classify"])
        self.write_identify({"purposes": {"a.jpg": "main", "b.jpg": "bad"}},
                            name="识别清单_20261220-02.json")
        _, out, _ = cli("prepare_raw_classify", ["--folder", str(self.root)])
        self.assertTrue(out["need_classify"])

    def test_reuse_ignores_stale_names_and_warns(self):
        self.raw("a.jpg")
        self.write_identify({"purposes": {"a.jpg": "main", "gone.jpg": "detail"}})
        code, out, err = cli("prepare_raw_classify", ["--folder", str(self.root)])
        self.assertEqual(code, 0, err)
        self.assertFalse(out["need_classify"])
        self.assertTrue(any("gone.jpg" in w for w in out["warnings"]))

    def test_multicolor_spec_needs_colors_to_reuse(self):
        self.root.joinpath("01_原始资料", "商品资料.xlsx").unlink()
        make_xlsx(self.root, colors=("蓝色", "黑色"))
        self.raw("main.jpg")
        self.raw("s1.jpg")
        self.write_identify({"purposes": {"main.jpg": "main", "s1.jpg": "spec"}})
        _, out, _ = cli("prepare_raw_classify", ["--folder", str(self.root)])
        self.assertTrue(out["need_classify"])
        self.write_identify({"purposes": {"main.jpg": "main", "s1.jpg": "spec"},
                             "selection": {"colors": [{"name": "蓝色", "images": ["s1.jpg"]}]}},
                            name="识别清单_20261220-02.json")
        _, out, _ = cli("prepare_raw_classify", ["--folder", str(self.root)])
        self.assertFalse(out["need_classify"])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest scripts/prep/tests/cli/test_raw_fallback.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

`scripts/prep/core/raw_adapt.py`（先只放缩略图，Task 5 继续扩展）：
- `make_thumbnail(src, dst, edge=768, quality=80)`：`from PIL import Image, ImageOps`（延迟导入，ImportError 抛给调用方）；`exif_transpose`、RGBA/LA/P 贴白底转 RGB、`thumbnail((edge, edge), LANCZOS)`、`save(dst, "JPEG", quality=quality, optimize=True)`；创建父目录；返回 `[w, h]`。

`scripts/prep/cli/prepare_raw_classify.py`：
- 参数 `--folder`（必填）、`--batch`（可选，默认 `datetime.now().strftime("%Y%m%d-%H%M%S")`）；`build(args)` + `main` 用 `run`。
- 逻辑按 Spec 5.1 判定「已有可用识别清单」5 条（判定逻辑直接写在 `prepare` 内，复用 `read_identify`/`list_raw_images`）：`path = latest_identify_path(folder)` 存在且 `parsed["errors"]` 为空；清单 `purposes` 覆盖全部当前原图（清单里多出的旧文件名只 warning `识别清单包含不存在的旧图片，已忽略: …`）；至少一个 `主图`；若存在 `规格图` 且多色款（`len(colors) > 1`）则每张规格图必须在 `spec_colors` 里且颜色属于 `colors`；旧 `items` 来源（需 `parse_identify` 返回 `format: "items"` 标记，或由 `read_identify` 根据原文件结构判断）只在 `len(colors) <= 1` 时可复用。`colors` 取 `erp_styles(folder)` 唯一款式的 SKU 颜色去重（不唯一/解析失败记 warning 并用 `[]`）。
- `need_classify=true` 时为每张原图在 `F/02_图片处理/04_加工中间/缩略图/` 生成缩略图：命名 `<stem>.jpg`，同名冲突时 `<stem>-<小写扩展名>.jpg`；`PIL` 缺失时 warning 一次并把 `thumb` 设为原图绝对路径；单张失败 warning 并同样退回原图绝对路径。
- 输出中所有路径用 `str(Path(...))` 绝对路径（`folder`、`raw_dir`、`thumbs[].thumb` 统一 `os.path.abspath`）。

`references/prep/classify-raw-prompt.md`：包含占位符 `{images}`（文件名列表，每行一个）与 `{colors}`（ERP 颜色 JSON 数组）、7 类用途定义与判定要点（水洗标/成分标即使背景是衣服面料也判 `wash_label`；手写/打印尺码表判 `model_size` 不进 `detail`；面料微距/领口/袖口/下摆/门襟/纽扣判 `detail`；纯白底商品图 `white_bg`；按颜色区分的规格展示图 `spec`，`color` 必须从 `{colors}` 原样选择；无法判断判 `unknown`）、必须至少 1 张 `main`、每张恰好一条、只输出 JSON 对象 `{"images": [{"file": "...", "purpose": "main"}]}`（`spec` 可带 `"color"`）、不要代码块。措辞参考 `references/prep/vision-prompt.md` 与 `doudian-product-images/assets/prompts/classify.md`。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest scripts/prep/tests/cli/test_raw_fallback.py -q`
Expected: 全部 PASS

---

### Task 4: `apply_raw_classify.py` 校验落盘

**Files:**
- Create: `scripts/prep/cli/apply_raw_classify.py`
- Test: `scripts/prep/tests/cli/test_raw_fallback.py`

**Interfaces:**
- Consumes: Task 1 `normalize_reply`、`PURPOSE_NAMES`/`UNKNOWN_DIR`；Task 2 `list_raw_images`、`erp_styles`；`read_json_file`、`CliError`、`run`、`IDENTIFY_DIR`、`CLASSIFIED_DIR`
- Produces: CLI `apply_raw_classify.py --folder F --reply <JSON文件> [--batch B]`，输出 `{"identify_list", "batch", "counts", "purposes", "spec_colors", "unknown", "warnings"}`；写 `02_图片处理/01_识别/识别清单_<批次>.json` 与 `02_图片处理/02_已分类/<用途>/<原文件名>`

- [ ] **Step 1: 写失败测试**（追加到 `test_raw_fallback.py`）

```python
class ApplyRawClassifyTest(RawFolderCase):
    def reply(self, obj):
        p = Path(self._tmp.name) / "reply.json"
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return str(p)

    def test_apply_writes_identify_and_copies_classified(self):
        self.raw("MAIN.JPG")
        self.raw("d.jpg")
        self.raw("bad.jpg")
        reply = self.reply({"images": [{"file": "MAIN.JPG", "purpose": "main"},
                                       {"file": "d.jpg", "purpose": "detail"},
                                       {"file": "bad.jpg", "purpose": "unknown"}]})
        code, out, err = cli("apply_raw_classify", ["--folder", str(self.root),
                                                    "--reply", reply, "--batch", "20261221-01"])
        self.assertEqual(code, 0, err)
        ident = self.root / "02_图片处理" / "01_识别" / "识别清单_20261221-01.json"
        self.assertTrue(ident.is_file())
        data = json.loads(ident.read_text(encoding="utf-8"))
        self.assertEqual(data["purposes"], {"MAIN.JPG": "main", "d.jpg": "detail", "bad.jpg": "unknown"})
        self.assertEqual(data["unknown"], ["bad.jpg"])
        self.assertEqual(out["counts"], {"主图": 1, "细节图": 1, "未识别": 1})
        self.assertTrue((self.root / "02_图片处理" / "02_已分类" / "主图" / "MAIN.JPG").is_file())
        self.assertTrue((self.root / "02_图片处理" / "02_已分类" / "未识别" / "bad.jpg").is_file())
        # 跑 validate_folder 能按清单取图
        from ingest.folder import validate_folder
        r = validate_folder(str(self.root), erp_parse=lambda p, m: [{"style_code": "wt1",
                             "fields": {"面料成分": "面料:100%棉"},
                             "skus": [{"merchant_code": "1", "color": "蓝色", "size": "S"}],
                             "image_refs": []}], mapping={})
        self.assertEqual(r.images["主图"], ["01_原始资料/MAIN.JPG"])
        self.assertEqual(r.images["细节图"], ["01_原始资料/d.jpg"])

    def test_bad_reply_writes_nothing(self):
        self.raw("a.jpg")
        reply = self.reply({"images": [{"file": "a.jpg", "purpose": "detail"}]})
        code, out, err = cli("apply_raw_classify", ["--folder", str(self.root), "--reply", reply])
        self.assertNotEqual(code, 0)
        self.assertIn("主图", err)
        self.assertFalse((self.root / "02_图片处理").exists())

    def test_idempotent_copy_kept_and_spec_warnings(self):
        self.raw("main.jpg")
        self.raw("s.jpg")
        self.raw("t.jpg")
        data = {"images": [{"file": "main.jpg", "purpose": "main"},
                           {"file": "s.jpg", "purpose": "spec", "color": "蓝色"},
                           {"file": "t.jpg", "purpose": "spec", "color": "蓝色"}]}
        reply = self.reply(data)
        code, out1, err = cli("apply_raw_classify", ["--folder", str(self.root), "--reply", reply,
                                                     "--batch", "b1"])
        self.assertEqual(code, 0, err)
        self.assertEqual(out1["spec_colors"], {"s.jpg": "蓝色", "t.jpg": "蓝色"})
        code, out2, err = cli("apply_raw_classify", ["--folder", str(self.root), "--reply", reply,
                                                     "--batch", "b2"])
        self.assertEqual(code, 0, err)
        self.assertTrue(all(c["action"] == "kept" for c in json.loads(
            (self.root / "02_图片处理" / "01_识别" / "识别清单_b2.json").read_text(encoding="utf-8"))["classified"]))
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest scripts/prep/tests/cli/test_raw_fallback.py -q`
Expected: 新测试 FAIL（无 `cli.apply_raw_classify`）

- [ ] **Step 3: 实现 `scripts/prep/cli/apply_raw_classify.py`**

要点：
- `--batch` 默认 `datetime.now().strftime("%Y%m%d-%H%M%S")`，用 `re.fullmatch(r"[0-9A-Za-z_-]+", batch)` 校验，不合法 `CliError`。
- 目录不存在 `CliError`；`reply = read_json_file(args.reply)`（`OSError`/`ValueError` 转 `CliError(f"回复文件读取失败: {exc}")`）。
- `raw_names = list_raw_images(folder)`；`colors` 来自唯一 ERP 款式 SKU 颜色去重（失败时 `[]` + warning）；`normalize_reply(reply, raw_names, colors)`。
- 复制：对每个 `raw_names` 中文件，目标 `F/02_图片处理/02_已分类/{PURPOSE_NAMES.get(purpose) or UNKNOWN_DIR}/{name}`；sha256 相同记 `kept`，否则 `shutil.copy2` 记 `copied`。
- 识别清单 payload：`batch`、`source: "raw-classify"`、`purposes`、`spec_colors`、`unknown`（purpose 为 `unknown` 的文件自然序）、`classified`；写 UTF-8 `ensure_ascii=False, indent=2`。
- warnings：`unknown` 非空 → `有 N 张原图识别为未识别，已跳过`；单色且无 `spec` 文件 → `未识别到规格图，后续适配会用主图副本顶替（单色款）`；多色缺颜色 → `规格图缺 <颜色>（多色款不顶替）`（按 ERP 颜色顺序）。
- 输出 `counts` 按 `PURPOSE_NAMES` 中文名含 `未识别` 计数。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest scripts/prep/tests/cli/test_raw_fallback.py -q`
Expected: 全部 PASS

---

### Task 5: `core/raw_adapt.py` 保真适配与 manifest

**Files:**
- Modify: `scripts/prep/core/raw_adapt.py`
- Test: `scripts/prep/tests/core/test_raw_adapt.py`

**Interfaces:**
- Consumes: Task 3 的 `make_thumbnail`（保持不动）
- Produces（均在同一文件）:
  - `square_center(src: str, dst: str, size: int = 1200, quality: int = 90) -> list[int]`
  - `detail_fit(src: str, dst: str, quality: int = 90) -> list[int]`
  - `safe_color(color: str) -> str`
  - `adapt_folder(folder: str, raw_dir: str, purposes: dict[str, str], spec_colors: dict[str, str], colors: list[str], raw_to_base: dict[str, str], out_dir: str) -> dict`
    返回 `{"items": list[dict], "files": {use: [folder_rel_path]}, "spec_by_color": {color: folder_rel_path}, "warnings": list[str], "counts": {use: int}}`；manifest 写 `out_dir/适配清单.json`（`items`/`spec_by_color`/`warnings`）

- [ ] **Step 1: 写失败测试** `scripts/prep/tests/core/test_raw_adapt.py`

```python
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from core.raw_adapt import adapt_folder, detail_fit, safe_color, square_center


def make_img(path: Path, size, painter=None, color=(100, 100, 100)):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    if painter:
        painter(im)
    im.save(path, "JPEG", quality=95)


class ImageOpsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_square_center_crops_center_to_1200(self):
        src = self.tmp / "src.jpg"

        def bands(im):
            w, h = im.size
            for x in range(w):
                color = (220, 30, 30) if x < 100 else ((30, 200, 30) if x < 300 else (30, 30, 220))
                for y in range(h):
                    im.putpixel((x, y), color)
        make_img(src, (400, 200), bands)
        dst = self.tmp / "out.jpg"
        self.assertEqual(square_center(str(src), str(dst)), [1200, 1200])
        with Image.open(dst) as out:
            self.assertEqual(out.size, (1200, 1200))
            r, g, b = out.getpixel((10, 600))
            self.assertTrue(g > 150 and r < 100 and b < 100, (r, g, b))
            r, g, b = out.getpixel((1190, 600))
            self.assertTrue(g > 150 and r < 100 and b < 100, (r, g, b))

    def test_detail_fit_scales_into_platform_window(self):
        wide = self.tmp / "wide.jpg"
        make_img(wide, (1400, 800))
        out1 = self.tmp / "w.jpg"
        self.assertEqual(detail_fit(str(wide), str(out1)), [1290, 737])
        tall = self.tmp / "tall.jpg"
        make_img(tall, (400, 300))
        out2 = self.tmp / "t.jpg"
        w, h = detail_fit(str(tall), str(out2))
        self.assertTrue(620 <= w <= 1290 and h <= 2000, (w, h))

    def test_safe_color(self):
        self.assertEqual(safe_color("黑色/杏色"), "黑色-杏色")
        self.assertEqual(safe_color("黑色／杏色"), "黑色-杏色")
        self.assertEqual(safe_color("蓝色"), "蓝色")


class AdaptFolderTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "wt1"
        self.raw = self.folder / "01_原始资料"
        self.out = self.folder / "02_图片处理" / "04_加工中间" / "适配"
        for n, size in (("main.jpg", (400, 200)), ("d1.jpg", (1400, 800)),
                        ("model.jpg", (400, 300)), ("wash.jpg", (300, 300)),
                        ("unknown.jpg", (300, 300))):
            make_img(self.raw / n, size)

    def run_adapt(self, purposes, colors=("蓝色",), spec_colors=None, raw_to_base=None):
        return adapt_folder(
            folder=str(self.folder), raw_dir=str(self.raw), purposes=purposes,
            spec_colors=spec_colors or {}, colors=list(colors),
            raw_to_base=raw_to_base or {}, out_dir=str(self.out))

    def test_single_color_plan_fallback_spec_and_manifest(self):
        res = self.run_adapt({"main.jpg": "主图", "d1.jpg": "细节图",
                              "model.jpg": "模特尺码图", "wash.jpg": "水洗标",
                              "unknown.jpg": ""})
        self.assertEqual(res["files"]["主图"], ["02_图片处理/04_加工中间/适配/主图/01_主图.jpg"])
        self.assertEqual(res["files"]["细节图"], ["02_图片处理/04_加工中间/适配/细节图/01_细节图.jpg"])
        self.assertEqual(res["files"]["模特尺码图"], ["02_图片处理/04_加工中间/适配/模特尺码图/01_模特尺码图.jpg"])
        self.assertNotIn("水洗标", res["files"])
        self.assertEqual(res["spec_by_color"],
                         {"蓝色": "02_图片处理/04_加工中间/适配/规格图/蓝色.jpg"})
        ops = {i["use"] + ":" + i["operation"] for i in res["items"]}
        self.assertIn("规格图:main_fallback", ops)
        self.assertTrue((self.out / "适配清单.json").is_file())
        self.assertFalse((self.folder / "03_成图").exists())

    def test_multi_color_spec_mapping_missing_warning_and_combo_name(self):
        make_img(self.raw / "spec_black.jpg", (500, 300))
        res = self.run_adapt(
            {"main.jpg": "主图", "spec_black.jpg": "规格图"},
            colors=("黑色", "杏色"), spec_colors={"spec_black.jpg": "黑色"},
            raw_to_base={"黑色": "黑色", "杏色": "杏色"})
        self.assertEqual(res["spec_by_color"], {"黑色": "02_图片处理/04_加工中间/适配/规格图/黑色.jpg"})
        self.assertTrue(any("规格图缺 杏色" in w for w in res["warnings"]))
        res2 = self.run_adapt(
            {"main.jpg": "主图", "spec_black.jpg": "规格图"},
            colors=("黑色/杏色",), spec_colors={"spec_black.jpg": "黑色"},
            raw_to_base={"黑色": "黑色/杏色"})
        self.assertEqual(res2["spec_by_color"],
                         {"黑色/杏色": "02_图片处理/04_加工中间/适配/规格图/黑色-杏色.jpg"})

    def test_idempotent_kept_on_rerun_and_cleanup_stale(self):
        purposes = {"main.jpg": "主图", "d1.jpg": "细节图"}
        first = self.run_adapt(purposes)
        self.assertTrue(all(i["action"] == "generated" for i in first["items"]))
        second = self.run_adapt(purposes)
        self.assertTrue(all(i["action"] == "kept" for i in second["items"]))
        stale = self.out / "主图" / "99_旧图.jpg"
        stale.write_bytes(b"old")
        self.run_adapt(purposes)
        self.assertFalse(stale.exists())
        make_img(self.raw / "main.jpg", (400, 200), color=(10, 200, 10))
        third = self.run_adapt(purposes)
        main_item = next(i for i in third["items"] if i["use"] == "主图")
        self.assertEqual(main_item["action"], "generated")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest scripts/prep/tests/core/test_raw_adapt.py -q`
Expected: FAIL（`adapt_folder` 等未定义）

- [ ] **Step 3: 实现 `scripts/prep/core/raw_adapt.py` 其余部分**

要点：
- 共用 `_open_rgb(src)`：`ImageOps.exif_transpose` → 若 `RGBA/LA/P` 贴白底转 RGB，否则 `convert("RGB")`。
- `square_center`：`ImageOps.fit(im, (size, size), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))`，保存 JPEG `quality`、`optimize=True`，建父目录，返回 `[size, size]`。
- `detail_fit(src, dst, quality=90)`：`MAX_W=1290, MIN_W=620, MAX_H=2000, MAX_BYTES=5*1024*1024`。若 `w > MAX_W or h > MAX_H` → `scale = min(MAX_W / w, MAX_H / h)`；若 `scale == 1` 且 `w < MIN_W` → `scale = MIN_W / w`（有可能按比例缩到超 MAX_H 的情形，先缩宽再若高 > MAX_H 则改按高度上限计算，保持宽高比）；尺寸 `round` 后 resize；保存 JPEG；若文件 `>= MAX_BYTES` 从 `quality - 6` 降到 70 重存直到达标；返回最终 `[w, h]`。
- `safe_color`：`str(color).replace("/", "-").replace("／", "-").replace("\\", "-").strip()`。
- `adapt_folder`：
  - 自然序用 `re.split(r"(\d+)", name)` 做 key（同 folder.py `_natural_key`，本文件自备）。
  - 只处理 `purposes` 中存在的文件且源文件存在，缺失源记 warning 跳过；打开/解码失败的损坏图片记 warning `原图无法读取，已跳过: <file>（<exc>）` 并跳过该张，不中断其它图片（Pillow 缺失时直接让 `ImportError` 抛出，由 CLI 转 `CliError`）。
  - 计划：主图 `NN_主图.jpg`（`center_crop_square`）；细节图 `NN_细节图.jpg`（`fit_detail`）；模特尺码图 `NN_模特尺码图.jpg`（`fit_detail`）；白底图取自然序第一张 `白底图/白底图.jpg`（`center_crop_square`，多余白底图 warning 忽略）；规格图按 Spec 5.4（`spec_colors[file]` → `raw_to_base.get(raw_color) or (raw_color if raw_color in colors else None)`，无且 `len(colors)==1` → 唯一色；同色取自然序第一张其余 warning；颜色无 spec 时单色且有主图 → 用第一张主图做 `main_fallback` 并 warning `规格图未识别，单色款用主图副本顶替`，无主图则 warning；多色缺色 warning `规格图缺 <color>`；无法配色的 spec 文件 warning 忽略）。
  - 输出路径：`rel_out = f"{use}/{name}"`；`folder_rel = os.path.relpath(out_abs, folder).replace(os.sep, "/")`。
  - sha256 工具 `_sha256(path)`；读旧 manifest `out_dir/适配清单.json` 建 `old_by_output`；item 保留条件：旧项 `source_sha256`/`operation` 相同、输出存在且 `_sha256(output) == 旧 output_sha256` → `action="kept"`，否则生成并 `action="generated"`。
  - 清理 `out_dir` 下不在计划输出集合且不是 `适配清单.json` 的文件。
  - 写 manifest（UTF-8、indent=2）；返回 `files` 按用途聚合 folder-relative path；`counts` 为各用途数量。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest scripts/prep/tests/core/test_raw_adapt.py -q`
Expected: 全部 PASS

---

### Task 6: `adapt_raw_images.py` CLI

**Files:**
- Create: `scripts/prep/cli/adapt_raw_images.py`
- Test: `scripts/prep/tests/cli/test_raw_fallback.py`

**Interfaces:**
- Consumes: Task 2 `has_final_images`/`read_identify`/`list_raw_images`/`erp_styles`；Task 5 `adapt_folder`；`make_store`、`CliError`、`run`、常量 `RAW_DIR`、`ADAPTED_DIR`
- Produces: CLI `adapt_raw_images.py --product R --folder F [--base-token T]`，输出 `{"adapted": bool, "out_dir", "counts", "files", "spec_by_color", "warnings", "skipped"?}`

- [ ] **Step 1: 写失败测试**（追加到 `test_raw_fallback.py`）

```python
class AdaptRawImagesTest(RawFolderCase):
    class FakeStore:
        def __init__(self, rows):
            self.rows = rows

        def read_skus(self, rid):
            return self.rows

    def write_identify(self, data):
        d = self.root / "02_图片处理" / "01_识别"
        d.mkdir(parents=True, exist_ok=True)
        (d / "识别清单_1.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def run_adapt(self, rows, identify, extra=None):
        self.write_identify(identify)
        from unittest import mock
        with mock.patch("cli.adapt_raw_images.make_store",
                        return_value=self.FakeStore(rows)):
            return cli("adapt_raw_images", ["--product", "rec1", "--folder", str(self.root),
                                            *(extra or [])])

    def test_skips_when_final_images_exist(self):
        self.raw("main.jpg")
        (self.root / "03_成图" / "主图").mkdir(parents=True)
        make_jpg(self.root / "03_成图" / "主图" / "01_主图.jpg", (10, 10))
        code, out, err = self.run_adapt([], {"purposes": {"main.jpg": "main"}})
        self.assertEqual(code, 0, err)
        self.assertFalse(out["adapted"])

    def test_requires_covered_identify_list(self):
        self.raw("main.jpg")
        (self.root / "02_图片处理").mkdir(parents=True)
        code, out, err = cli("adapt_raw_images", ["--product", "rec1", "--folder", str(self.root)])
        self.assertNotEqual(code, 0)
        self.assertIn("识别清单", err)

    def test_generates_adapted_layer_with_normalized_color_mapping(self):
        self.root.joinpath("01_原始资料", "商品资料.xlsx").unlink()
        make_xlsx(self.root, colors=("米白",))
        self.raw("main.jpg", (400, 200))
        self.raw("d.jpg", (1400, 800))
        self.raw("model.jpg", (400, 300))
        self.raw("wash.jpg", (100, 100))
        self.raw("spec.jpg", (500, 300))
        rows = [{"商品编码": "0wt10", "颜色": "米白色"}]
        code, out, err = self.run_adapt(
            rows, {"purposes": {"main.jpg": "main", "d.jpg": "detail",
                                "model.jpg": "model_size", "wash.jpg": "wash_label",
                                "spec.jpg": "spec"}, "spec_colors": {"spec.jpg": "米白"}})
        self.assertEqual(code, 0, err)
        self.assertTrue(out["adapted"])
        self.assertEqual(out["spec_by_color"],
                         {"米白色": "02_图片处理/04_加工中间/适配/规格图/米白色.jpg"})
        from ingest.folder import validate_folder
        r = validate_folder(str(self.root), erp_parse=lambda p, m: [{
            "style_code": "wt1", "fields": {"面料成分": "面料:100%棉"},
            "skus": [{"merchant_code": "0wt10", "color": "米白", "size": "S"}],
            "image_refs": []}], mapping={})
        self.assertEqual(r.images["主图"], ["02_图片处理/04_加工中间/适配/主图/01_主图.jpg"])
        self.assertEqual(r.images["细节图"], ["02_图片处理/04_加工中间/适配/细节图/01_细节图.jpg"])
        self.assertEqual(r.images["规格图"], ["02_图片处理/04_加工中间/适配/规格图/米白色.jpg"])
        self.assertEqual(r.images["模特尺码图"], ["02_图片处理/04_加工中间/适配/模特尺码图/01_模特尺码图.jpg"])
        self.assertEqual(r.images["水洗标"], ["01_原始资料/wash.jpg"])
```

> 注：`make_xlsx` 生成的商品编码是 `0{style}{i}`，上面 `rows` 用 `0wt10` 对应第一行；测试时按实际生成编码对齐（`make_xlsx` 的 `i` 从 0 开始，`style="wt1"` → `0wt10`）。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest scripts/prep/tests/cli/test_raw_fallback.py -q`
Expected: 新测试 FAIL

- [ ] **Step 3: 实现 `scripts/prep/cli/adapt_raw_images.py`**

要点：
- 参数 `--product`、`--folder` 必填，`--base-token` 可选。
- `folder` 非目录 `CliError`；`has_final_images(folder)` → 返回 `{"adapted": False, "skipped": "03_成图 已有成品图，不做原图适配", "warnings": []}`。
- `path, parsed = read_identify(folder)`；`path is None` 或 `parsed["errors"]` 或 `parsed["purposes"]` 未覆盖 `list_raw_images(folder)` 全部文件 → `CliError("缺少覆盖全部原图的识别清单，先完成原图分类（prepare_raw_classify.py → apply_raw_classify.py）")`。
- `store = make_store(args.base_token, exec, folder=args.folder)`；`sku_rows = store.read_skus(args.product)`；`_one` 辅助同 `plan_media.py`；`colors` 去重保序；`raw_to_base`：`erp_styles(folder)` 唯一款式的 `skus[].merchant_code→color` 与 `sku_rows` 的 `商品编码→颜色`（`_one` 归一）按编码配对；未配对的 ERP 原始颜色用 `resources/config/color-alias.json` 逐段（`re.split(r"\s*[/／]\s*", raw)`）映射兜底。
- 调 `adapt_folder(...)`（参数按 Task 5 接口），合并 warnings，返回输出 JSON；`ImportError` 转 `CliError("缺少 Pillow，请先安装：pip install pillow")`。
- 识别清单 `purposes` 传中文用途映射（`parse_identify` 已转换）。`build(args, exec)` 签名与 `plan_media.py` 一致，`main(argv=None, exec=None)` 用 `run(lambda: build(args, exec))`；实现顺序：目录校验 → `has_final_images` 跳过 → `read_identify` 校验（缺失/不完整在此报错，未到 `make_store`）→ `make_store`。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest scripts/prep/tests/cli/test_raw_fallback.py -q`
Expected: 全部 PASS

---

### Task 7: 端到端集成测试（分类 → 适配 → 校验）

**Files:**
- Test: `scripts/prep/tests/cli/test_raw_fallback.py`

**Interfaces:**
- Consumes: Task 3/4/6 的 CLI；`ingest.folder.validate_folder`、`core.media_plan.plan_media`、`draft` 的 `fill_plan.assemble_images`、`check_images.check`

- [ ] **Step 1: 写失败测试**（追加到 `test_raw_fallback.py`）

```python
class RawFallbackEndToEndTest(RawFolderCase):
    def test_classify_adapt_then_images_pass_check(self):
        self.raw("MAIN.JPG", (400, 200))
        self.raw("detail.jpg", (1400, 800))
        self.raw("model.jpg", (400, 300))
        self.raw("wash.jpg", (160, 120))
        # 1. prepare → reply → apply
        code, prep, err = cli("prepare_raw_classify", ["--folder", str(self.root),
                                                       "--batch", "e2e-01"])
        self.assertEqual(code, 0, err)
        self.assertTrue(prep["need_classify"])
        reply = Path(self._tmp.name) / "reply.json"
        reply.write_text(json.dumps({"images": [
            {"file": "main.jpg", "purpose": "main"},
            {"file": "DETAIL.JPG", "purpose": "detail"},
            {"file": "model.jpg", "purpose": "model_size"},
            {"file": "wash.jpg", "purpose": "wash_label"}]}), encoding="utf-8")
        code, applied, err = cli("apply_raw_classify", ["--folder", str(self.root),
                                                        "--reply", str(reply), "--batch", "e2e-01"])
        self.assertEqual(code, 0, err)
        # 2. adapt with fake store
        class FakeStore:
            def read_skus(self, rid):
                return [{"商品编码": "0wt10", "颜色": "蓝色"}]
        from unittest import mock
        with mock.patch("cli.adapt_raw_images.make_store", return_value=FakeStore()):
            code, adapted, err = cli("adapt_raw_images", ["--product", "rec1", "--folder", str(self.root)])
        self.assertEqual(code, 0, err)
        self.assertTrue(adapted["adapted"])
        self.assertIn("主图", adapted["files"])
        self.assertIn("规格图", adapted["files"])
        # 3. validate + plan_media + assemble + check_images
        from core.media_plan import plan_media
        from ingest.folder import validate_folder
        from fill_plan import assemble_images
        from check_images import check
        fake_style = lambda p, m: [{
            "style_code": "wt1", "fields": {"面料成分": "面料:100%棉"},
            "skus": [{"merchant_code": "0wt10", "color": "蓝色", "size": "XS"},
                     {"merchant_code": "0wt11", "color": "蓝色", "size": "S"}],
            "image_refs": []}]
        images = validate_folder(str(self.root), erp_parse=fake_style, mapping={}).images
        self.assertTrue(images["主图"][0].endswith("适配/主图/01_主图.jpg"))
        plan = plan_media(images, [], {}, colors=["蓝色"])
        self.assertEqual(plan["spec_by_color"]["蓝色"],
                         "02_图片处理/04_加工中间/适配/规格图/蓝色.jpg")
        after = self.root.parent / "_通用图" / "售后图"
        after.mkdir(parents=True)
        make_jpg(after / "有运费险.jpg", (800, 800))
        assembled = assemble_images(plan, str(self.root), "包邮")
        self.assertTrue(assembled["main"])
        result = check({"images": assembled, "colors": ["蓝色"]})
        self.assertTrue(result["ok"], result["issues"])
```

- [ ] **Step 2: 运行确认失败→通过**

Run: `python -m pytest scripts/prep/tests/cli/test_raw_fallback.py -q`
Expected: 若前序任务实现正确应直接 PASS；如失败按报错修正实现（不要改测试预期绕过）。

> 注意：`fill_plan.py` 里 `assemble_images` 需要 `care` 为空、`shared` 为空可跳过提示图/售前/洗护，但 `plan.detail` 中仍有 `b_stage` 售后图占位；测试已在 `_通用图/售后图/` 提前放 `有运费险.jpg`。

- [ ] **Step 3: 跑全量 A 段测试确认无回归**

Run: `python -m pytest scripts/prep/tests -q`
Expected: 全部 PASS

---

### Task 8: 文档、提示词与版本更新

**Files:**
- Modify: `SKILL.md`
- Modify: `README.md`
- Create: `references/draft/changelog-1.3.0.md`
- Create: `抖店智能上新技能使用说明_v1.3.0.md`
- （提示词 `references/prep/classify-raw-prompt.md` 已在 Task 3 创建）

**Interfaces:**
- Consumes: 前序任务实现的脚本名与参数（`prepare_raw_classify.py --folder F [--batch B]`、`apply_raw_classify.py --folder F --reply <文件> --batch <B>`、`adapt_raw_images.py --product R --folder F`）
- Produces: 文档与版本号 1.3.0

- [ ] **Step 1: 更新 `SKILL.md`**

要点：
- 第 8 行版本 `1.2.1` → `1.3.0`。
- 「断点续跑（每次启动先做）」第 1 步前新增小节「原图兜底准备（`03_成图` 全空时）」：
  - `python scripts/prep/cli/prepare_raw_classify.py --folder F`
  - 输出 `final_empty=false` → 跳过本小节按原流程。
  - `need_classify=true` → 按 `prompt` 读提示词（把 `{images}` 替换为返回的 `images` 每行一个，`{colors}` 替换为 `colors` JSON 数组），逐张 Read `thumbs[].thumb`，回复存文件后执行 `python scripts/prep/cli/apply_raw_classify.py --folder F --reply <文件> --batch <batch>`；校验失败按 stderr 修正回复重试，不要绕过，不要只看文件名猜用途。
  - `need_classify=false` → 已有可用识别清单（`reused_identify`），直接继续。
- 目录树 `04_加工中间/` 注释补 `vision/ 缩放副本、缩略图/ 分类缩略图、适配/ 原图保真适配副本`。
- 取图优先级改为：`03_成图/<用途>/` → `02_图片处理/04_加工中间/适配/<用途>/`（仅成图全空时）→ `02_图片处理/01_识别/识别清单*.json` 指定的 `01_原始资料/` → 文件名关键词兜底；识别清单兼容 `purposes`（英文 id）与旧 `items` 格式，`unknown` 原图跳过不进主图。
- 新增「原图兜底规则」小节：分类枚举与含义；主图/白底图/规格图居中裁切 1:1，细节图/模特尺码图等比缩放到商详规格窗口；单色无规格图用主图副本顶替并告警；多色缺某色不顶替、B 段停下；`主图3x4` 等派生用途不从原图造；原图只读、不写 `03_成图`；成图存在时优先成图。
- 处理步骤第 7 步与第 8 步之间插入 **7.5 原图适配**（仅原图兜底即 `final_empty=true` 时）：`python scripts/prep/cli/adapt_raw_images.py --product R --folder F`，再执行第 8 步 `plan_media.py`。

- [ ] **Step 2: 更新 `README.md`**

要点：当前版本 1.3.0；A 段步骤表新增 3 行脚本；目录表/款目录约定补 `04_加工中间/适配/`；关键规则补「原图兜底」段落（与 SKILL.md 一致）和识别清单两种格式；版本变更记录表新增 `1.3.0 | 2026-12-21 | …`；顶部用户说明指向 `抖店智能上新技能使用说明_v1.3.0.md`。

- [ ] **Step 3: 新增 `references/draft/changelog-1.3.0.md`**

格式仿 `changelog-1.2.1.md`：标题、当前版本 1.3.0、日期 2026-12-21、「原图自动分类与保真适配」小节（触发条件、分类、适配、单色规格图兜底、多色门禁、识别清单兼容修复、测试），以及「文档与版本」小节。

- [ ] **Step 4: 新增 `抖店智能上新技能使用说明_v1.3.0.md`**

由 `抖店智能上新技能使用说明_v1.2.1.md` 复制并更新：版本号/日期；「二、用之前」说明未等出图技能出成图也能跑（会自动识别原图用途并适配，主图等居中裁切 1:1、尺码图/细节图等比缩小）；常见问题补「还没出成图会怎样 / 主图3:4 为什么跳过 / 多色款缺规格图会怎样」。保留 v1.2.1 原文件不动。

- [ ] **Step 5: 检查文档与命令一致**

Run: `git diff --stat` 与人工核对 SKILL.md/README 中脚本路径和参数与代码一致。

---

### Task 9: 全量测试与临时目录实测

**Files:**
- 无代码改动（只验证）

**Interfaces:**
- Consumes: 全部任务产物
- Produces: 验证结果与变更摘要

- [ ] **Step 1: 跑全量测试**

Run（技能根目录）: `python -m pytest -q`
Expected: 全部 PASS（A 段 + B 段）

- [ ] **Step 2: 临时目录实测分类准备（不动素材库原目录）**

在系统临时目录复制 `wt26101392/01_原始资料` 的 ERP 与原图、建空 `03_成图`，运行：
`python scripts/prep/cli/prepare_raw_classify.py --folder <临时款目录> --batch test-01`
Expected: JSON `final_empty=true`、`need_classify=true`、`images` 8 张、`colors=["蓝色"]`、`thumbs` 文件可打开。
再验证复用路径：把原 `识别清单_20261220-02.json` 放进临时副本 `02_图片处理/01_识别/`，重跑 `prepare_raw_classify.py`，Expected: `need_classify=false`、`reused_identify` 指向该文件。

- [ ] **Step 3: 展示变更摘要（不提交）**

Run: `git status --short` 与 `git diff --stat`，向用户汇报改动文件、测试结果；按用户规则不自动 commit/push。
