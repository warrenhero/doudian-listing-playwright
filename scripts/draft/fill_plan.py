#!/usr/bin/env python3
"""Turn confirmed Base facts + a captured category dictionary into one Playwright batch job, and compare the readback.

Offline only. The browser part is doudian_fill.js, run through the Playwright MCP.
"""
import argparse
import json
import re
import sys
from pathlib import Path

JS_TEMPLATE = Path(__file__).resolve().with_name('doudian_fill.js')
# 常见尺码从小到大；ERP 实际有几档用几档，未知尺码排在常见尺码之后按自然序处理。
SIZE_ORDER = ('XXXS', 'XXS', 'XS', 'S', 'M', 'L', 'XL', 'XXL', 'XXXL', '4XL', '5XL', '6XL')
# Source name -> the platform's standard name, only where it is the single equivalent candidate.
ALIASES = {'氨纶': '聚氨酯弹性纤维（氨纶）', '休闲风': '休闲'}
SELECT_KINDS = ('single', 'multi', 'search')
THICKNESS_DEFAULT = '常规款'
REMARK_TEMPLATE = '卡码往小拍'
# 搜索框字段：值不在抓取字典里也照填，平台会按输入弹出候选（品牌由平台自动带出）。
SEARCH_FIELDS = {'品牌'}
# 允许在正常入口新建选项的字段：值不在字典里时带 create 标记，由脚本点「新建」选项。
CREATE_FIELDS = {'适用年龄', '适用季节'}
# media-plan.json 里 A 段只留占位、B 段按款字段解析的图，以及款目录/通用图目录约定。
AFTER_SALE_DIR = '售后图'
FINAL_DIR = '03_成图'
COMMON_DIR = '_通用图'
POSTAGE_VALUES = ('包邮', '不包邮')


def size_sort_key(size):
    s = str(size).strip().upper()
    if s in SIZE_ORDER:
        return (0, SIZE_ORDER.index(s), 0, '')
    if re.fullmatch(r'\d+(?:\.\d+)?', s):
        return (1, 0, float(s), '')
    return (2, 0, 0, s)


def thickness_default_available(category):
    prop = next((p for p in category['properties'] if p['name'] == '厚度'), None)
    return bool(prop) and THICKNESS_DEFAULT in {o['name'] for o in prop.get('options') or []}


def spec_dimensions(category):
    """颜色/尺码两个维度的实际字段名；维度缺失或选项为空（抓取注入的空维度）都不支持批量上品。

    真实类目里常有空壳维度（如尺码大小 values=[]）与有值维度（码数/尺码/头盔尺码）并存，
    按「有非空选项」优先挑，不能只看维度名第一个含「尺码」的。找不到同名维度时退回任意非颜色且有值的维度。
    """
    dims = list((category.get('spec') or {}).get('dimensions', []))
    color = next((d for d in dims if '颜色' in d.get('name', '') and d.get('values')), None)
    size = next((d for d in dims if ('尺码' in d.get('name', '') or '码数' in d.get('name', '')) and d.get('values')), None)
    if size is None:
        size = next((d for d in dims if '颜色' not in d.get('name', '') and d.get('values')), None)
    if not color or not size:
        raise ValueError(f"类目不支持颜色×尺码规格：{' > '.join(category.get('path') or [])}")
    return {'color': color, 'size': size}


def build_job(style, category):
    facts = {k: v['value'] for k, v in style['facts'].items()}
    fields, clear, gaps = [], [], []
    material = []
    dims = spec_dimensions(category)

    def gap(field, reason):
        gaps.append({'field': field, 'reason': reason})

    for prop in category['properties']:
        name, kind = prop['name'], prop['input']
        value = facts.get(name)
        if value is None:
            if kind in SELECT_KINDS:
                clear.append(name)
            continue
        if kind == 'composition':
            parts = value.get('面料') if isinstance(value, dict) else None
            if parts:
                material = [[p['name'], str(p['percent'])] for p in parts]
            else:
                gap(name, '成分结构不是 {"面料": [...]}')
        elif kind == 'text':
            if isinstance(value, (list, tuple, dict)):
                gap(name, '文本字段值应为单个值，收到列表/对象')
            else:
                fields.append({'label': name, 'kind': kind, 'values': [str(value)]})
        elif kind in SELECT_KINDS:
            options = {o['name'] for o in prop.get('options') or []}
            raw = value if isinstance(value, list) else [value]
            # 来源名与平台标准名不同：只有该字段确实有标准名选项时才替换（氨纶→聚氨酯弹性纤维（氨纶）、休闲风→休闲）
            values = [ALIASES.get(v, v) if v not in options and ALIASES.get(v) in options else v for v in raw]
            missing = [v for v in values if v not in options]
            if not missing and (kind == 'multi' or len(values) == 1):
                fields.append({'label': name, 'kind': kind, 'values': values})
            elif missing and name in SEARCH_FIELDS and kind == 'search' and len(values) == 1:
                fields.append({'label': name, 'kind': kind, 'values': values, 'search': True})
            elif missing and name in CREATE_FIELDS and prop.get('allow_custom'):
                fields.append({'label': name, 'kind': kind, 'values': values, 'create': True})
            else:
                gap(name, f'字典内无精确选项：{missing or values}')
        else:
            gap(name, f'控件类型未适配：{kind}')

    if thickness_default_available(category) and '厚度' not in facts:  # 厚度 always needs a human; unconfirmed -> platform default 常规款
        fields.append({'label': '厚度', 'kind': 'single', 'values': [THICKNESS_DEFAULT]})
        clear[:] = [c for c in clear if c != '厚度']

    colors = list(dict.fromkeys(str(s['spec'].get('颜色', '')).strip() for s in style['skus']))
    if not colors:
        raise ValueError('没有 SKU，无法生成 job')
    if '' in colors:
        raise ValueError('SKU 缺颜色')
    groups = {v['name']: v.get('group', '') for v in dims['color'].get('values', [])}
    limits = (category.get('spec') or {}).get('limits') or {}
    can_add_custom = bool(dims['color'].get('allow_custom')) and not bool(limits.get('disable_add'))
    color_groups, custom_colors = {}, []
    for color in colors:
        color_groups[color] = groups.get(color, '')
        if color in groups:
            continue
        if '/' in color and can_add_custom:  # 双色拼接：平台无组合标准色，按自定义规格值新建
            custom_colors.append(color)
            continue
        gap(f'颜色:{color}', '字典内无该颜色')
    price = facts.get('草稿价')
    if price in (None, ''):
        gap('草稿价', '缺草稿价')
        price = ''
    stock = facts.get('初始库存')
    if stock in (None, ''):
        gap('初始库存', '缺初始库存')
        stock = ''
    seen = set()
    skus = []
    for s in style['skus']:
        color, size = str(s['spec'].get('颜色', '')).strip(), str(s['spec'].get('尺码', '')).strip()
        if not size:
            raise ValueError('SKU 缺尺码')
        if (color, size) in seen:
            raise ValueError(f'SKU 重复：{color}/{size}')
        seen.add((color, size))
        skus.append({'color': color, 'size': size, 'code': s['merchant_code'],
                     'price': price, 'stock': stock})
    skus.sort(key=lambda s: (colors.index(s['color']), size_sort_key(s['size'])))

    def is_num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    raw_height = facts.get('身高')
    height_bad = raw_height not in (None, '') and not (
        isinstance(raw_height, (list, tuple)) and len(raw_height) == 2 and all(is_num(x) for x in raw_height))
    height = None if height_bad else raw_height
    raw_weights = facts.get('体重区间')
    weights_bad = raw_weights not in (None, '') and not isinstance(raw_weights, dict)
    weights = {} if weights_bad else (raw_weights or {})
    size_rows, size_remarks = {}, {}
    for size in dict.fromkeys(sku['size'] for sku in skus):
        weight = weights.get(size)
        weight_ok = isinstance(weight, dict) and is_num(weight.get('最小')) and is_num(weight.get('最大'))
        if not weight_ok:
            reason = ('本款售卖尺码缺体重来源' if weight is None and not weights_bad
                      else '体重来源格式无效（应为 {"最小": 数, "最大": 数}）')
            gap(f'体重区间:{size}', reason)
            weight = None
        if height is None:
            gap(f'身高:{size}', '身高来源格式无效（应为 [最小, 最大] 两个数字）' if height_bad else '缺身高来源')
        if weight:
            size_remarks[size] = f"{weight['最小']}-{weight['最大']}斤 {REMARK_TEMPLATE}"
        size_rows[size] = [f'{height[0]}~{height[1]}' if height else '',
                           f"{weight['最小']}~{weight['最大']}" if weight else '']

    raw_shipping = facts.get('首次上新现货发货时间')
    shipping_hours = raw_shipping.get('小时') if isinstance(raw_shipping, dict) else None
    if not is_num(shipping_hours):
        if raw_shipping not in (None, ''):
            gap('首次上新现货发货时间', '格式无效（应为 {"小时": 数}）')
        shipping_hours = None
    hours = shipping_hours
    size_groups = {v['name']: v.get('group', '') for v in dims['size'].get('values', [])}
    return {'job_version': 2, 'style_key': style['style_key'], 'colors': colors, 'color_groups': color_groups,
            'color_group_map': groups, 'size_group_map': size_groups, 'custom_colors': custom_colors,
            'spec_dims': {'color': dims['color']['name'], 'size': dims['size']['name']},
            'material': material, 'fields': fields,
            'clear': clear, 'skus': skus, 'size_rows': size_rows, 'size_remarks': size_remarks,
            'shipping': f'{hours}小时' if hours else '', 'images': {'main': [], 'detail': []},
            'fulfillment': {'stock_count': '付款减库存', 'status': '下架'}, 'gaps': gaps}



def _abs_image(folder, raw):
    p = Path(raw)
    return str((p if p.is_absolute() else Path(folder) / p).resolve())


def _after_sale_image(folder, name):
    root = Path(folder).resolve()
    candidates = [root / FINAL_DIR / AFTER_SALE_DIR / name,
                  root.parent / COMMON_DIR / AFTER_SALE_DIR / name]
    for p in candidates:
        if p.is_file():
            return str(p.resolve())
    raise ValueError(f"缺售后图 {name}：请放到 03_成图/售后图/ 或 _通用图/售后图/")


def _resolve_media_entry(entry, folder, postage):
    if not isinstance(entry, dict):
        raise ValueError(f"media-plan 图片项格式错误：{entry!r}")
    if entry.get('src') == 'b_stage':
        if entry.get('role') != '售后图':
            raise ValueError(f"未知 B 段图片占位：{entry.get('role')}")
        if postage not in POSTAGE_VALUES:
            raise ValueError(f"包邮字段值无效：{postage!r}（应为 包邮/不包邮）")
        name = (entry.get('map') or {}).get(postage)
        if not name:
            raise ValueError(f"售后图占位缺 {postage} 映射")
        return _after_sale_image(folder, name)
    raw = entry.get('path')
    if not isinstance(raw, str) or not raw:
        raise ValueError(f"media-plan 图片项缺 path：{entry!r}")
    return _abs_image(folder, raw)


def assemble_images(plan, folder, postage):
    """把 A 段 media-plan.json 解析成 fill_plan build --images 所需的绝对路径 JSON。"""
    postage = str(postage or '').strip()
    if postage not in POSTAGE_VALUES:
        raise ValueError(f"包邮字段值无效：{postage!r}（应为 包邮/不包邮）")

    def paths(key):
        return [_resolve_media_entry(e, folder, postage) for e in plan.get(key) or []]

    detail = paths('detail') + paths('care')  # 养护图固定接在商详第 8 步
    spec = {}
    for color, raw in (plan.get('spec_by_color') or {}).items():
        if not isinstance(raw, str) or not raw:
            raise ValueError(f"规格图路径错误：{color}={raw!r}")
        spec[color] = _abs_image(folder, raw)
    return {
        'main': paths('main'),
        'main_3_4': paths('main_3_4'),
        'white_bg': paths('white_bg'),
        'detail': detail,
        'spec_by_color': spec,
    }

def _actual(kind, got):
    return got.get('inp', []) if kind == 'text' else got.get('sel', [])


def compare(job, readback):
    """Every difference between the job and one DOM readback. Empty list means the page matches the sources."""
    diffs = []

    def check(field, expected, actual):
        if expected != actual:
            diffs.append({'field': field, 'expected': expected, 'actual': actual})

    page = readback['fields']
    if job['material']:
        check('面料材质', job['material'], readback.get('composition', []))
    for f in job['fields']:
        check(f['label'], sorted(f['values']), sorted(_actual(f['kind'], page.get(f['label'], {}))))
    for label in job['clear']:
        check(label, [], page.get(label, {}).get('sel', []))

    want = {f"{s['color']}:{s['size']}": s for s in job['skus']}
    got = {f"{s.get('color', '')}:{s['size']}": s for s in readback['skus']}
    for key in list(want) + [k for k in got if k not in want]:
        expected, actual = want.get(key), got.get(key)
        if expected and actual:
            actual = {k: actual.get(k, '') for k in expected}
        check(f'SKU:{key}', expected, actual)

    got_remarks = readback.get('spec_remarks', {})
    for size, text in job.get('size_remarks', {}).items():
        check(f'规格备注:{size}', text, got_remarks.get(size, ''))
    # SKU 行顺序按颜色分别比：页面可能把颜色排在尺码之后，也可能按尺码分组，不假设全局顺序
    got_by_color = {}
    for s in readback['skus']:
        if f"{s.get('color', '')}:{s['size']}" in want:
            got_by_color.setdefault(s.get('color', ''), []).append(s['size'])
    for color in job['colors']:
        expected = [s['size'] for s in job['skus']
                    if s['color'] == color and s['size'] in got_by_color.get(color, [])]
        label = 'SKU顺序' if len(job['colors']) == 1 else f'SKU顺序:{color}'
        check(label, expected, got_by_color.get(color, []))

    # 颜色按集合比（页面上颜色的 chip 位置不可控），尺码按 job 顺序比
    check('颜色集合', sorted(job['colors']), sorted({s.get('color', '') for s in readback['skus']}))
    want_sizes = list(dict.fromkeys(s['size'] for s in job['skus']))
    spec = readback.get('spec_remarks')
    if not isinstance(spec, dict):
        diffs.append({'field': '规格顺序', 'expected': want_sizes,
                      'actual': 'readback 缺 spec_remarks'})
    else:
        got_order = [k for k in spec if k not in set(job['colors'])]
        check('规格顺序', want_sizes, got_order)

    rows = readback['size_rows']
    for size in list(job['size_rows']) + [s for s in rows if s not in job['size_rows']]:
        expected, actual = job['size_rows'].get(size), rows.get(size)
        if expected and actual:  # measures without a source must stay empty
            expected = expected + [''] * (len(actual) - len(expected))
        check(f'尺码表:{size}', expected, actual)
    # job rows are built in SIZE_ORDER; rows that are missing or extra are already reported above
    check('尺码表顺序', [s for s in job['size_rows'] if s in rows], [s for s in rows if s in job['size_rows']])

    if job['shipping']:
        check('现货发货时间', [job['shipping']], page.get('现货发货时间', {}).get('chk', []))
    for key, label in (('stock_count', '订单库存计数'), ('status', '商品状态')):
        value = (job.get('fulfillment') or {}).get(key)
        if value:
            check(label, [value], page.get(label, {}).get('chk', []))
    for key, label in (('main', '主图'), ('detail', '商品详情')):
        if job['images'][key]:
            check(label, len(job['images'][key]), readback.get(f'{key}_count'))
    return diffs


def render(job, mode, url_part):
    """Return the function source for browser_run_code_unsafe. mode: read (no writes) | fill (writes, never saves) | clear (清空 JOB.clear 并回读，保存前最后一步)."""
    if mode not in ('read', 'fill', 'clear'):
        raise ValueError(f'未知模式：{mode}')
    if job.get('job_version') != 2:
        raise ValueError('旧版 job，请重新 build')
    args = {'__JOB__': job, '__MODE__': mode, '__URL_PART__': url_part}
    code = JS_TEMPLATE.read_text(encoding='utf-8')
    # 单趟替换：数据里若恰好含占位符字样（如款号 __MODE__），不能被后续轮次二次替换破坏脚本。
    code = re.sub(r'__JOB__|__MODE__|__URL_PART__',
                  lambda m: json.dumps(args[m.group(0)], ensure_ascii=False), code)
    return code


def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='action', required=True)
    p = sub.add_parser('build', help='生成 job.json')
    p.add_argument('--style', required=True, help='load_confirmed 输出的单款 JSON')
    p.add_argument('--category', required=True, help='类目字典 categories/<id>.json')
    p.add_argument('--images', required=True,
                   help='JSON: 绝对路径图片清单（先用 images 子命令由 media-plan.json 生成）')
    p.add_argument('--output', required=True)
    p = sub.add_parser('render', help='生成可交给 Playwright 执行的脚本')
    p.add_argument('--job', required=True)
    p.add_argument('--mode', required=True, choices=['read', 'fill', 'clear'])
    p.add_argument('--url-part', required=True, help='目标标签页 URL 必须包含的片段，须唯一匹配')
    p.add_argument('--output', required=True)
    p = sub.add_parser('compare', help='比对回读结果')
    p.add_argument('--job', required=True)
    p.add_argument('--readback', required=True)
    p = sub.add_parser('images', help='把 media-plan.json 解析成 build --images 用的绝对路径 JSON')
    p.add_argument('--plan', required=True, help='A 段产出的 media-plan.json')
    p.add_argument('--folder', required=True, help='款目录（解析相对路径与本款覆盖图）')
    p.add_argument('--postage', required=True, help='款字段「包邮」的值：包邮 / 不包邮')
    p.add_argument('--output', required=True)
    a = parser.parse_args()
    if a.action == 'build':
        job = build_job(_load(a.style), _load(a.category))
        job['images'] = _load(a.images)
        Path(a.output).write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding='utf-8')
        print(json.dumps({'fields': len(job['fields']), 'clear': job['clear'], 'gaps': job['gaps']}, ensure_ascii=False))
        if job['gaps']:
            print(f"存在缺口 {len(job['gaps'])} 项：{', '.join(g['field'] for g in job['gaps'])}", file=sys.stderr)
            sys.exit(1)
    elif a.action == 'render':
        Path(a.output).write_text(render(_load(a.job), a.mode, a.url_part), encoding='utf-8')
        print(json.dumps({'output': a.output, 'mode': a.mode}, ensure_ascii=False))
    elif a.action == 'images':
        images = assemble_images(_load(a.plan), a.folder, a.postage)
        Path(a.output).write_text(json.dumps(images, ensure_ascii=False, indent=1), encoding='utf-8')
        print(json.dumps({'output': a.output,
                          'counts': {k: len(v) for k, v in images.items()}}, ensure_ascii=False))
    else:
        diffs = compare(_load(a.job), _load(a.readback))
        print(json.dumps({'match': not diffs, 'diffs': diffs}, ensure_ascii=False))


if __name__ == '__main__':
    main()
