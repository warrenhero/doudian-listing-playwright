# 原图自动分类与保真适配（03_成图 全空兜底）设计

日期：2026-12-21
适用技能：`doudian-listing`（`doudian-listing-playwright` 仓库）
状态：待确认

## 1. 背景与目标

正常流程里，前一步「图片自动处理 skill（`doudian-product-images`）》会先把原图分类、再生成成品图到 `03_成图/`，上品 skill 只读取成品图。实际使用时用户可能还没等出图完成、`03_成图` 下所有用途文件夹都是空的，只有一个 `01_原始资料/`（平铺的 ERP 表格 + 原始照片）。

现有代码有两个缺口（已用 `wt26101392` 素材在临时目录模拟验证）：

1. `ingest/folder.py` 的 `_collect_new_layout` 虽然声明「缺成图时按 `识别清单*.json` 回退原始资料」，但 `_load_identify` 只认 `{"items":[{"file","usage"}]}`，读不懂图片处理技能实际生成的 `{"purposes": {文件名: 英文用途 id}}`（`识别清单_20261220-02.json` 即是此格式）；没有可用识别清单时，全部原图会被归入「主图」（FALLBACK_USE），分类信息完全丢失。
2. 即使识别清单能读，`01_原始资料` 的相机原片是 3:2（如 6000×4000），B 段 `check_images.py` 要求主图/白底图/规格图 1:1、细节图宽 620–1290 且高 ≤2000、单张 <5MB；`主图3x4` 等派生用途只从成图取；规格图要与 ERP 颜色对应。直接回退原图会在 B 段图片校验失败，建不了草稿。

目标：当本款 `03_成图` 的用途目录里一张图片都没有时，本技能自动完成：

1. 识别 `01_原始资料` 里每张图片的用途（主图/白底图/细节图/模特尺码图/水洗标/规格图/未识别），写成图片处理 skill 兼容的 `识别清单_<批次>.json` 并复制到 `02_图片处理/02_已分类/<用途>/`；
2. 在 A 段生成平台合规的保真适配副本（不修改原图、不重绘、不 AI 抠图），放在 `02_图片处理/04_加工中间/适配/`；
3. 按现有 A 段 → 确认 → B 段流程跑通并建出草稿。

## 2. 用户已确认的决策

| 决策点 | 选择 |
|---|---|
| 03_成图 全空时的流程范围 | 分类 + 适配，跑通草稿（B 段能继续上传并建草稿） |
| 3:2 原图变 1:1（主图/白底图/规格图） | 居中裁切 1:1（保留全高，两侧裁掉） |
| 原图识别不到规格图（常见单色款） | 单色款用主图副本顶替；多色款缺某色仍停下报「规格图缺 <颜色>」 |

## 3. 非目标与边界

- 不修改、不移动、不删除 `01_原始资料/` 的任何文件；原图保留。
- 不写 `03_成图/`（保持为空，留给图片处理 skill 后续产出；它一旦有图就优先于适配层）。适配产物只写 `02_图片处理/04_加工中间/适配/`（本技能工作目录）。
- 不重绘、不生成/合成图、不 AI 抠图、不调用平台 AI 裁剪。
- 不从原图造派生用途：`主图3x4`、`细节图3x4`、`模特尺码图3x4` 仍然只从 `03_成图/` 取，缺图按现有规则跳过并告警。
- 只在 `03_成图` 所有用途目录「都没有图片」时触发分类与适配；部分缺失时沿用现有 `识别清单`/文件名回退逻辑（但识别清单格式兼容修复是全局生效的）。
- 已有可用识别清单（覆盖当前全部原图）时直接复用，不重复调用视觉模型。

## 4. 方案选择

| 方案 | 说明 | 结论 |
|---|---|---|
| A. 本技能自带分类步骤 + 适配层（选定） | 新增「缩略图 → 宿主多模态模型分类 → 校验落盘」步骤，与本技能现有「看图/类目判定」（宿主 Read 副本 + 提示词 + apply 脚本）完全同构；适配用 Pillow 保真裁切/缩放。本技能独立发布，不依赖其他 skill。 | 采用 |
| B. 调用/复用图片处理 skill 的分类代码 | 该 skill 不随本技能发布，且分类依赖 `doubao` CLI；豆包工作台/Claude Code 宿主环境不保证存在，路径也不固定。 | 排除 |
| C. 只按文件名关键词分类 | 相机原片名如 `_DSC0189.JPG`、`2d690b...jpg` 不含语义，实测无法区分主图/细节图/尺码表/水洗标。 | 排除 |

## 5. 详细设计

### 5.1 触发与数据流

```
款目录 F
  └─ prepare_raw_classify.py --folder F
       ├─ 03_成图 有图 → final_empty=false：走现有正常流程（本功能不介入）
       └─ 03_成图 全空（final_empty=true）
            ├─ 识别清单已覆盖全部原图 → need_classify=false（复用）
            └─ 否则 need_classify=true：生成缩略图 + 输出图片列表/ERP 颜色/提示词路径
                 → 宿主逐张 Read 缩略图，按 references/prep/classify-raw-prompt.md 回复
                 → apply_raw_classify.py --folder F --reply <文件> --batch <批次>
                      → 写 02_图片处理/01_识别/识别清单_<批次>.json（purposes 格式）
                      → 复制原图到 02_图片处理/02_已分类/<用途>/
            → 正常 A 段 1–7 步（validate_folder / bootstrap / ingest_erp / register_assets /
              make_vision_proxy / 类目·水洗标·看图 / apply_defaults / derive_stretch / normalize_colors）
              —— 此时 validate_folder 通过识别清单回退到 01_原始资料 原图
            → 第 7.5 步（仅 final_empty=true）：adapt_raw_images.py --product R --folder F
                 → 在 02_图片处理/04_加工中间/适配/<用途>/ 生成合规副本
            → 第 8 步 plan_media（validate_folder 取到适配层 + 原图水洗标/尺码图）→ … → B 段建草稿
```

`prepare_raw_classify.py` 的输出字段：

```json
{
  "folder": "<F>",
  "final_empty": true,
  "need_classify": true,
  "batch": "20261221-153000",
  "raw_dir": "<F>/01_原始资料",
  "images": ["_DSC0189.JPG", "..."],
  "thumbs": [{"file": "_DSC0189.JPG", "thumb": "<F>/02_图片处理/04_加工中间/缩略图/_DSC0189.jpg"}],
  "colors": ["蓝色"],
  "prompt": "references/prep/classify-raw-prompt.md",
  "reused_identify": null,
  "warnings": []
}
```

- `batch` 默认当前时间 `%Y%m%d-%H%M%S`（可用 `--batch` 指定）；`apply` 传同一 `--batch`。
- `final_empty` 判断：读 `00_说明/整理规则.json` 的 `targets[].final_dir`（缺失/坏文件回退默认九个 `03_成图/<用途>`），九个用途目录内都没有 jpg/jpeg/png 图片即视为全空；`03_成图` 不存在也算全空。
- 缩略图：长边 768px、JPEG 质量 80，写 `02_图片处理/04_加工中间/缩略图/<stem>.jpg`（同名不同扩展名加后缀区分，同图片处理 skill 约定）。缺 Pillow 时 `thumbs[].thumb` 退回原图绝对路径并写 warning。
- `colors`：从 ERP 表格（沿用 `_find_erp` 优先 `02_图片处理/00_表格/`，否则 `01_原始资料/`）解析唯一款式的 SKU 颜色原始值，按首次出现顺序去重；解析不到时为空数组并写 warning，不在此步阻塞。

**「已有可用识别清单」的判定（写死在 `prepare` 与 `folder.py` 共用的函数里）**：

1. 取 `02_图片处理/01_识别/识别清单*.json` 中自然序最新一份；
2. 解析 `purposes`（图片处理 skill / 本技能格式）或旧 `items`（`file`/`usage`）格式；出现无法识别的用途字符串 → 不可用；
3. 必须覆盖当前 `01_原始资料` 中全部平铺图片（清单里多出的、已不存在的旧文件名只记 warning 并忽略）；且至少有一张 `main`；
4. 多色款（ERP 去重颜色数 > 1）还要求每张 `spec` 原图能对应到颜色：优先读本技能清单的 `spec_colors`；图片处理 skill 清单从 `selection.colors[].images` 反查其所属颜色组（`selection.colors[].name`）；两处都没有的 `spec` 图无法配色 → 判为不可用，触发重新分类（单色款不受此限，颜色自动取唯一颜色）；
5. 旧 `items` 格式没有颜色信息，因此只在单色款可复用；多色款触发重新分类。
6. 满足以上条件才 `need_classify=false` 并返回 `reused_identify`；否则 `need_classify=true` 重新分类（不改旧清单，写新批次文件）。

### 5.2 分类回复格式与校验（`apply_raw_classify.py`）

提示词 `references/prep/classify-raw-prompt.md`（复用图片处理 skill 的分类口径，不逐字复制其选图/去重规则）：

- 逐张查看缩略图（不允许只凭文件名猜），每张恰好一条分类；
- `purpose` 枚举（与图片处理 skill 一致，便于两份识别清单互通）：

| purpose | 中文用途 | 目录 |
|---|---|---|
| `main` | 主图 | `主图` |
| `white_bg` | 白底图 | `白底图` |
| `detail` | 细节图（领口、门襟、纽扣、袖口、下摆、面料微距等） | `细节图` |
| `wash_label` | 水洗标/成分标/洗护标特写（即使背景是衣服面料） | `水洗标` |
| `model_size` | 模特尺码图/手写尺码表/打印尺码表 | `模特尺码图` |
| `spec` | 按颜色区分的规格展示图 | `规格图` |
| `unknown` | 无法判断（吊牌、包装、物流单等） | `未识别` |

- 必须至少选出 1 张 `main`（正面挂拍/平铺全貌；多色时选组合或主推色主图）；`spec` 需带 `color`，从提示词给出的 ERP 颜色列表中原样选择；单色款可省略 `color`；
- 回复只输出一个 JSON 对象：

```json
{"images": [{"file": "_DSC0189.JPG", "purpose": "main"},
            {"file": "color_blue.jpg", "purpose": "spec", "color": "蓝色"}]}
```

`apply_raw_classify.py --folder F --reply <文件> [--batch <批次>]`：

- 用 `read_json_file` 容错剥离代码块/首尾解释；文件名按忽略大小写、唯一 stem 对齐到当前原图（同图片处理 skill `canonicalize_selection`）。
- 校验失败（非 0 退出，不落半截文件）：非对象/缺 `images`；文件缺失、多余、重复；purpose 不在枚举；没有 `main`；`spec` 的 `color` 不在 ERP 颜色列表（单色且省略时自动补该唯一颜色；多色缺失或不在列表则报错并列出可选颜色）。
- 通过后写 `F/02_图片处理/01_识别/识别清单_<批次>.json`：

```json
{
  "batch": "20261221-153000",
  "source": "raw-classify",
  "purposes": {"_DSC0189.JPG": "main", "...": "detail", "...": "unknown"},
  "spec_colors": {"color_blue.jpg": "蓝色"},
  "unknown": ["吊牌.jpg"],
  "classified": [{"file": "_DSC0189.JPG", "purpose": "main",
                  "dst": "<F>/02_图片处理/02_已分类/主图/_DSC0189.JPG", "action": "copied"}]
}
```

- 同时把原图复制到 `F/02_图片处理/02_已分类/<中文用途>/<原文件名>`；目标已存在且 sha256 相同记 `action: kept`，否则 `copy2` 记 `copied`（与图片处理 skill 一致）。
- 输出 `{identify_list, batch, counts, purposes, spec_colors, unknown, warnings}`；warning 示例：单色无规格图提示后续会用主图顶替；多色缺某色规格图；`unknown` 数量。
- 不覆盖/不删除旧的识别清单文件（新批次文件名），`_load_identify` 取自然序最新一份。

### 5.3 `ingest/folder.py`：识别清单兼容与适配层取图

- `PURPOSE_USES = {"main": "主图", "white_bg": "白底图", "detail": "细节图", "wash_label": "水洗标", "model_size": "模特尺码图", "spec": "规格图", "unknown": ""}`（`unknown` 映射为空串表示「明确忽略」）。
- `_load_identify`：
  1. 优先读 `purposes` 字典（图片处理 skill 与本技能新格式）；未知字符串忽略，`unknown` 映射 `""`；
  2. 否则兼容旧 `items` 数组（`file`/`usage`，`usage == "未识别"` 映射 `""`，其余须在 `IDENTIFY_USES` 内）；
  3. 解析失败仍 warning 并返回 `{}`。
- 新增 `latest_identify_path(root)` 与 `raw_image_purposes(root, warnings)`：按自然序扫描 `01_原始资料` 平铺图片，结合识别清单/文件名回退给出 `{文件名: 中文用途或 ""}`（与 `_collect_new_layout` 同一套规则，供适配脚本复用）。
- `_collect_new_layout`：
  1. 先按 `_final_dirs` 扫 `03_成图/<用途>`（原有逻辑）；
  2. 对仍为空的用途，扫 `02_图片处理/04_加工中间/适配/<用途>/` 作为第二层来源（`ADAPTED_DIR = 02_图片处理/04_加工中间/适配`）；若用到了适配层，加一条 warning「03_成图 为空，使用原图分类与适配副本」；
  3. 剩余用途按识别清单/文件名回退 `01_原始资料`：`name in identify and use == ""` 的原图明确跳过（计 number 并 warning「有 N 张原图识别为未识别，已跳过」）；派生用途永不从原图取（现有规则）；
  4. 已被成图或适配层覆盖的用途不再收集同名原图（现有行为）。
- 保持现有 `FolderReport` 字段不变。

### 5.4 适配规则（`adapt_raw_images.py --product R --folder F [--base-token T]`）

在 A 段 `normalize_colors.py` 之后、`plan_media.py` 之前执行（此时 Base SKU 颜色已归一并已确认，与 `plan_media` 读到的颜色完全一致；1–7 步仍使用原图做登记/OCR/看图，原图质量更好）。

- 前置：`03_成图` 仍有图时直接返回 `{"adapted": false, "skipped": "..."}`；识别清单缺失/不完整时非 0 退出并提示先完成原图分类。
- 颜色：`store.read_skus(R)` 去重顺序（同 `plan_media`）；再用 ERP SKU 的 `商品编码→原始颜色` 与 Base SKU 的 `商品编码→归一颜色` 建映射，把识别清单 `spec_colors` 里的 ERP 原始颜色换成 Base 归一颜色（兼容米白→米白色这类别名）。
- 输出根：`F/02_图片处理/04_加工中间/适配/`，附 `适配清单.json`（每项 `use/source/source_sha256/output/operation/size/output_sha256/action`，`spec_by_color`，`warnings`）。本目录由本技能独占管理：按计划生成，输出已存在且源 sha、操作、输出 sha 都一致则 `kept` 不重写；计划外的旧文件在 `适配/` 内清理。重复运行幂等。

| 用途 | 来源 | 处理 | 输出命名 |
|---|---|---|---|
| 主图 | 识别为 `main` 的原图（自然序） | `exif_transpose` → RGB → 居中裁切 1:1（`ImageOps.fit` 中心）→ 1200×1200 JPEG q90 | `适配/主图/01_主图.jpg`… |
| 细节图 | 识别为 `detail` 的原图（自然序） | `exif_transpose` → RGB → 等比缩放：宽 >1290 或高 >2000 时按 `min(1290/w, 2000/h)` 缩；宽 <620 时放大到宽 620；保证 <5MB（必要时降 JPEG 质量到 ≥75）；目标 JPEG q90 | `适配/细节图/01_细节图.jpg`… |
| 白底图 | 识别为 `white_bg` 的第一张原图 | 同主图（居中裁切 1:1，1200×1200） | `适配/白底图/白底图.jpg` |
| 规格图 | 识别为 `spec` 的原图按 `spec_colors` 对应到 Base 颜色；输出居中裁切 1:1 1200×1200 JPEG q90，文件名用颜色名（`/`、`／`、`\` 换成 `-`，使双色拼接命中 `match_spec_by_color` 的 `_combo_hit`） | 每色取自然序第一张；同色多张其余忽略并 warning | `适配/规格图/<颜色>.jpg` |
| 规格图（单色兜底） | 该款 Base 颜色只有 1 个且没有可用规格图 | 复用适配后的主图第一张，按 1200×1200 JPEG 写入规格图（不重绘）；manifest `operation=main_fallback` | `适配/规格图/<颜色>.jpg` |
| 多色缺规格图 | 多色款某颜色没有任何 spec 原图 | 不生成、不拿别的颜色顶替；warning「规格图缺 <颜色>」；B 段 `check_images` 报缺并停下（用户已确认） | — |
| 模特尺码图 | 识别为 `model_size` 的原图（自然序） | 只缩放不裁切（同细节图的商详尺寸窗口：宽 620–1290、高 ≤2000、<5MB）；已在窗口内则原尺寸重编码/保留 | `适配/模特尺码图/01_模特尺码图.jpg`… |
| 水洗标 / 材质图 | 不走适配 | 继续由 `validate_folder` 按识别清单从 `01_原始资料` 回退 | — |

> 审查补充决定（2026-12-21）：模特尺码图在 `plan_media` 里位于商详 `detail` 首项，会被 `check_images` 的商详尺寸门禁校验；普通相机原片（6000×4000）不缩放会直接拦住 B 段。因此纳入适配层，仅等比缩小/放大到平台窗口，绝不裁切，尺寸表内容完整保留。

- 适配产物全部用 `.jpg` 即可（`IMAGE_EXTS` 接受 jpg/jpeg/png）；`03_成图` 保持只读、为空。
- 缺 Pillow：报错退出并提示安装（与 B 段依赖一致）。

### 5.5 A 段流程文档（SKILL.md / README / 使用说明）改动

- SKILL.md 断点续跑第 1 步之前新增「**原图兜底准备**（`03_成图` 全空时）：
  1. `python scripts/prep/cli/prepare_raw_classify.py --folder F`
     - `final_empty=false`：跳过本段，按原流程走。
     - `need_classify=true`：按返回的 `prompt` 读提示词，逐张 Read `thumbs[].thumb`，回复存文件，执行 `python scripts/prep/cli/apply_raw_classify.py --folder F --reply <文件> --batch <batch>`；校验失败按 stderr 修正回复重试，不要绕过。
     - `need_classify=false`：已有可用识别清单（`reused_identify`），直接继续。
  2. 正常 A 段 1–7 步不变；第 7.5 步（`final_empty=true` 时）：`python scripts/prep/cli/adapt_raw_images.py --product R --folder F`，再执行第 8 步 `plan_media.py`。
- 「取图优先级」更新为：`03_成图/<用途>/` → `02_图片处理/04_加工中间/适配/<用途>/`（仅成图全空时的原图保真适配层）→ `02_图片处理/01_识别/识别清单*.json` 指定的 `01_原始资料/` → 文件名关键词兜底；`未知` 原图明确跳过。识别清单若来自图片处理 skill，其 `selection.colors[].images` 用于推导 `spec` 原图所属颜色（见 5.1 判定）。
- 新增「原图兜底规则」小节：分类定义、单色规格图用主图顶替、多色缺色停、派生 3x4 不造、原图只读。
- README 同步功能说明、A 段步骤表、目录约定（`04_加工中间/适配/`）、版本变更记录；版本升 **1.3.0**；新增 `references/draft/changelog-1.3.0.md`；新增用户说明 `抖店智能上新技能使用说明_v1.3.0.md`（保留 v1.2.1 旧文件，README 指向新文件）。

### 5.6 代码结构（新增/改动）

新增：

- `scripts/prep/core/raw_classify.py`：purpose 枚举/中英映射、回复校验与规范化（纯函数）。
- `scripts/prep/core/raw_adapt.py`：适配计划与图像处理（Pillow）、manifest 幂等（纯逻辑，路径与颜色由入参给）。
- `scripts/prep/cli/prepare_raw_classify.py`、`apply_raw_classify.py`、`adapt_raw_images.py`：薄 CLI 包装，输出单行 JSON，错误走 `CliError`/`run()`（与现有脚本一致）。
- `references/prep/classify-raw-prompt.md`：分类提示词。
- 测试：`scripts/prep/tests/core/test_raw_classify.py`、`test_raw_adapt.py`；在 `scripts/prep/tests/ingest/test_folder.py`、`tests/cli/test_cli.py`（或新 `tests/cli/test_raw_fallback.py`）补 CLI/集成测试。

改动：

- `scripts/prep/ingest/folder.py`：`ADAPTED_DIR`、识别清单新格式兼容、`raw_image_purposes`/`latest_identify_path`、`_collect_new_layout` 适配层与 `unknown` 跳过。
- 文档：`SKILL.md`、`README.md`、新增 changelog 与使用说明。

## 6. 错误与边界处理

- `prepare` 在目录不存在时 CliError；ERP 解析失败不阻塞分类（colors 为空 + warning，后续 `ingest_erp` 会阻塞）。
- `apply` 校验失败非 0 退出，不写任何识别清单/分类副本；重复对同一回复执行 `apply` 幂等（副本 `kept`，新批次文件覆盖同名批次）。
- `adapt` 在 `final_empty=false` 时跳过；识别清单缺失非 0 退出；单张图片损坏记 warning 并跳过该张（该用途缺口由 `plan_media`/`check_images` 报告）。
- 适配层只在 `03_成图` 对应用途为空时生效；图片处理 skill 后来产出成图时自动优先成图，无需清理适配层。
- 多色款缺某色规格图不生成兜底，保持 B 段原有门禁。

## 7. 测试与验收

自动化测试（根目录 `python -m pytest` 全绿）：

1. `test_folder.py`：读 `purposes` 格式识别清单（英文 id → 中文用途、`unknown` 跳过不进主图）；旧 `items` 格式仍兼容；适配层在成图为空时被采用、成图有图时成图优先；派生用途不从原图/适配层取。
2. `test_raw_classify.py`：回复校验（缺图/多图/重复/非法 purpose/无 main/spec 颜色合法与非法/单色自动补色）；文件名大小写与 stem 对齐；中文用途别名容错。
3. `test_raw_adapt.py`（用 Pillow 现造小图，快速）：主图/白底图/规格图居中裁切为 1200×1200 且主体居中（验证中心像素）；细节图缩放到宽 620–1290、高 ≤2000、<5MB；单色无 spec 时 `main_fallback`；多色缺色 warning 且不生成；manifest 幂等 `kept`/源变更重生成/旧文件清理；双色拼接规格图文件名命中 `match_spec_by_color`。
4. CLI 集成（临时款目录，真实 `validate_folder`/`plan_media`）：`03_成图` 全空 + 手写 `purposes` 识别清单 → `validate_folder` 返回正确用途；`prepare` → 回复 → `apply` → `adapt`（用 fake store 的归一颜色）→ `validate_folder` 取到适配层主图/细节图/规格图 + 原图水洗标/模特尺码图；`check_images.py` 对产出的 `images.json` 返回 `ok=true`；`plan_media` 的 `spec_by_color` 命中单色兜底规格图。

手工验证（两路）：复制 `wt26101392` 到临时目录并清空 `03_成图`（绝不动素材库原目录）：

- 复用路径：保留 `02_图片处理/01_识别/识别清单_20261220-02.json` → `prepare` 返回 `need_classify=false`、`reused_identify`；验证 `validate_folder` 分类正确（尺码表 `model_size`、水洗标 `wash_label`、主图 1 张、细节图 5 张）。
- 全量分类路径：临时副本只保留 `01_原始资料/`（删掉临时副本的识别清单与已分类）→ `prepare` 返回 `need_classify=true` → Read 缩略图 → 按提示词写出回复 → `apply` → `validate_folder`，核对同样得到上述分类；`unknown` 与漏分类会被 `apply` 拦下。

## 8. 留给实现阶段的小决定

- `prepare` 生成的 `batch` 与 `apply` 的默认批次号取值方式、manifest 字段命名细节。
- 适配层 warning 文案措辞、测试中 Pillow 造图参数。
