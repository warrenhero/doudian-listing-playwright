# doudian-listing 变更记录

当前版本：**1.3.0**（2026-12-21）
更早历史见 `changelog-1.2.1.md`、`changelog-1.2.0.md`、`changelog-1.1.1.md`、`changelog-0.3.11.md`、`changelog-0.3.12.md`。

---

## 1.3.0 — 原图自动分类与保真适配（03_成图 全空兜底）

**触发条件**
- 款目录 `03_成图/` 九个用途目录（按 `00_说明/整理规则.json` 的 `targets[].final_dir` 解析）都没有图片时自动介入；只要成图有任何一张图即走原流程，不介入。
- 已有覆盖当前全部 `01_原始资料/` 原图的可用识别清单时直接复用，不重复调用视觉模型；旧的 `items` 格式识别清单只对单色款可复用。

**原图分类**
- 新增 `scripts/prep/cli/prepare_raw_classify.py --folder F [--batch B]`：判断 `03_成图` 是否全空、识别清单是否可用；需要分类时为每张原图生成长边 768 JPEG 缩略图（`02_图片处理/04_加工中间/缩略图/`），输出图片列表、缩略图路径、ERP 颜色列表与提示词路径 `references/prep/classify-raw-prompt.md`。
- 宿主多模态模型逐张 Read 缩略图，按提示词输出 `{"images":[{"file","purpose"[,"color"]}]}`，用途枚举 `main/white_bg/detail/wash_label/model_size/spec/unknown`（对应目录 `主图/白底图/细节图/水洗标/模特尺码图/规格图/未识别`），必须至少 1 张 `main`。
- 新增 `scripts/prep/cli/apply_raw_classify.py --folder F --reply <文件> [--batch B]`：校验文件名（忽略大小写与唯一 stem 对齐）、覆盖全部原图、无重复/多余文件、用途合法、至少一张主图、`spec` 颜色在 ERP 颜色列表内（单色可省略并自动补色）；失败非 0 退出且不写任何文件。通过后写 `02_图片处理/01_识别/识别清单_<批次>.json`（`purposes` 格式 + `spec_colors` + `unknown` + `classified`），并把原图复制到 `02_图片处理/02_已分类/<中文用途>/`（sha256 相同记 `kept`）。
- 新增 `scripts/prep/core/raw_classify.py`：识别清单解析（同时兼容图片处理 skill 的 `purposes` 英文 id 与旧 `items` 格式，`spec_colors` 可从 `selection.colors[].images` 推导）与分类回复校验。

**保真适配**
- 新增 `scripts/prep/core/raw_adapt.py` 与 `scripts/prep/cli/adapt_raw_images.py --product R --folder F [--base-token T]`：A 段第 7.5 步（`normalize_colors.py` 之后、`plan_media.py` 之前）运行；`03_成图` 有图时自动跳过；识别清单缺失或不完整非 0 退出。
- 适配产物只写 `02_图片处理/04_加工中间/适配/<用途>/`（附 `适配清单.json`），不修改/移动 `01_原始资料/`、不写 `03_成图/`；按源文件 sha256、操作、输出 sha256 幂等（重复运行 `kept`），清理计划外旧文件。
- 规则：主图居中裁切 1:1（1200×1200 JPEG）；白底图同主图（取自然序第一张）；细节图与模特尺码图等比缩进 620–1290 的正方形白底画布（不裁切、居中留白，确保同时过 B 段主图 1:1 与商详宽度校验）；规格图按 `spec_colors` 对应到 Base 归一颜色后居中裁切 1:1，文件名为颜色名（`/`、`／`、`\` 换成 `-`，双色拼接可被 `plan_media` 匹配）；水洗标/材质图不走适配，继续从原图取。
- 规格图兜底：单色款识别不到规格图时，用适配后的主图副本顶替（manifest `operation=main_fallback`）并告警；多色款缺某色不顶替，告警「规格图缺 <颜色>」，B 段 `check_images.py` 照常拦下。
- 派生用途 `主图3x4`、`细节图3x4`、`模特尺码图3x4` 不从原图造；缺图跳过并告警。

**识别清单兼容修复**
- `scripts/prep/ingest/folder.py`：`_load_identify` 改用 `parse_identify`，修复读不懂图片处理 skill `{"purposes": {...}}` 格式、导致全部原图被归入主图的缺口；`unknown` 原图明确跳过、不进主图并告警；新增适配层取图（成图 → 适配层 → 原图回退）与 `latest_identify_path` / `read_identify` / `raw_image_purposes` / `list_raw_images` / `erp_styles` / `has_final_images`。

**文档与版本**
- 更新 `SKILL.md`、`README.md`；新增用户手册 `抖店智能上新技能使用说明_v1.3.0.md`（保留 v1.2.1）；新增 `references/prep/classify-raw-prompt.md`。
- 测试：新增 `tests/core/test_raw_classify.py`、`tests/core/test_raw_adapt.py`、`tests/cli/test_raw_fallback.py`（含 prepare/apply/adapt CLI 与端到端 `validate_folder → plan_media → fill_plan.assemble_images → check_images.check` 返回 `ok=true`），扩展 `tests/ingest/test_folder.py`。
