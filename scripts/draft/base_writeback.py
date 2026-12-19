"""Write draft state back to the customer Base products table. update(product_rid, fields) is injected by the caller.

CLI（每个子命令输出一行 JSON，失败原因写 stderr 并非 0 退出）：
  python scripts/draft/base_writeback.py begin --base-token T --product R [--update]
  python scripts/draft/base_writeback.py finish --base-token T --product R [--draft-id D]
         [--diff-summary 无差异] [--seconds 3.5] [--failed failure.json|'[{"field":"x","error":"原因"}]']
  python scripts/draft/base_writeback.py blocked --base-token T --product R --reason 原因
  python scripts/draft/base_writeback.py unknown --base-token T --product R
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import base_gateway  # noqa: E402

CONTRACT = json.loads((Path(__file__).resolve().parents[2] / 'resources' / 'config' / 'base-contract.json')
                      .read_text(encoding='utf-8'))


class AlreadyFilled(RuntimeError):
    pass


def _one(v):
    return v[0] if isinstance(v, list) and v else v


def begin_fill(product, update):
    state = _one(product.get('草稿状态'))
    if state == '阻塞' and product.get('草稿ID'):  # 上轮已存草稿但有未闭合项：在同一草稿上继续
        return begin_update(product, update)
    if state == '未知':
        raise AlreadyFilled('草稿状态为未知：先只读恢复，不重放')
    if product.get('草稿ID') or state in ('填充中', '草稿已保存'):
        raise AlreadyFilled(f'已有草稿或正在填充（状态={state}，草稿ID={product.get("草稿ID")}），禁止重复填充')
    update(product['record_id'], {'草稿状态': '填充中'})


def begin_update(product, update):
    """用户明确选择重跑时使用：允许已有草稿ID，进入填充态更新同一份草稿。"""
    state = _one(product.get('草稿状态'))
    if state == '未知':
        raise AlreadyFilled('草稿状态为未知：先只读恢复，不重放')
    if state == '填充中':
        raise AlreadyFilled('草稿正在填充，禁止重复进入')
    update(product['record_id'], {'草稿状态': '填充中'})


def finish_saved(product_rid, draft_id, diff_summary, seconds, update):
    fields = {'草稿状态': '草稿已保存', '字段差异摘要': diff_summary, '耗时秒': seconds}
    if draft_id is not None:  # 没取到新 ID 时保留 Base 里已有的草稿ID，绝不清空
        fields['草稿ID'] = draft_id
    update(product_rid, fields)


def finish_result(product_rid, draft_id, diff_summary, seconds, failed, update):
    """保存后的终态：只有无失败、无差异才记为「草稿已保存」（批量扫描据此跳过）；
    否则记为「阻塞」并保留草稿ID，批量重扫时会再次处理，且 begin_fill 允许在同一草稿上继续。
    failed: [{'field': 字段名, 'error': 原因}]；diff_summary: 比对结论，「无差异」或空串视为干净。"""
    problems = [f"{f.get('field')}：{f.get('error', '')}".rstrip('：') for f in failed or []]
    if diff_summary not in ('无差异', '', None):
        problems.append(f'差异：{diff_summary}')
    if not problems:
        return finish_saved(product_rid, draft_id, diff_summary, seconds, update)
    fields = {'草稿状态': '阻塞', '字段差异摘要': diff_summary, '耗时秒': seconds,
              '阻塞原因': '；'.join(problems)[:500]}
    if draft_id is not None:
        fields['草稿ID'] = draft_id
    update(product_rid, fields)


def mark_blocked(product_rid, reason, update):
    update(product_rid, {'草稿状态': '阻塞', '阻塞原因': reason})


def mark_unknown(product_rid, update):
    update(product_rid, {'草稿状态': '未知'})


def write_update(base_token, table, product_rid, fields) -> dict:
    body = json.dumps({'update_records': {product_rid: fields}}, ensure_ascii=False)
    argv = ['lark-cli', 'base', '+record-batch-update', '--base-token', base_token,
            '--table-id', table, '--as', 'user', '--format', 'json', '--json', body]
    proc = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8')
    if proc.returncode:
        raise base_gateway.BaseError(f'lark-cli 退出码 {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:300]}')
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise base_gateway.BaseError(f'lark-cli 输出不是 JSON: {proc.stdout[:200]}') from exc
    if not isinstance(data, dict) or data.get('ok') is not True:
        raise base_gateway.BaseError(f'lark-cli 返回失败: {proc.stdout[:300]}')
    return data


def _load_failed(raw: str) -> list:
    text = (raw or '').strip()
    if not text:
        return []
    data = json.loads(text) if text[:1] in ('[', '{') else json.loads(
        Path(text).read_text(encoding='utf-8'))
    if not isinstance(data, list):
        raise ValueError('--failed 必须是 [{"field": ..., "error": ...}] 数组')
    return data


def main(argv=None, read_rows=None, update=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='回写抖店草稿状态与结果到 Base 商品资料')
    sub = parser.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('begin', help='进入填充态（正常新建用 begin；明确重跑加 --update）')
    b.add_argument('--base-token', required=True)
    b.add_argument('--product', required=True)
    b.add_argument('--update', action='store_true', help='明确重跑：允许已有草稿ID，进入更新同一草稿')
    f = sub.add_parser('finish', help='保存后的终态：无失败且无差异写草稿已保存，否则写阻塞')
    f.add_argument('--base-token', required=True)
    f.add_argument('--product', required=True)
    f.add_argument('--draft-id')
    f.add_argument('--diff-summary', default='')
    f.add_argument('--seconds', type=float, default=0.0)
    f.add_argument('--failed', default='[]', help='失败字段 JSON 数组文本或 JSON 文件路径')
    bl = sub.add_parser('blocked', help='标记阻塞并写阻塞原因')
    bl.add_argument('--base-token', required=True)
    bl.add_argument('--product', required=True)
    bl.add_argument('--reason', required=True)
    u = sub.add_parser('unknown', help='标记草稿状态未知（只读恢复，不重放）')
    u.add_argument('--base-token', required=True)
    u.add_argument('--product', required=True)
    a = parser.parse_args(argv)

    tables = CONTRACT['tables']
    reader = read_rows or base_gateway.read_rows
    writer = update or (lambda rid, fields: write_update(a.base_token, tables['products'], rid, fields))
    written = []

    def _update(rid, fields):
        written.append({'record_id': rid, 'fields': fields})
        writer(rid, fields)

    try:
        if a.cmd == 'begin':
            hits = [r for r in reader(a.base_token, tables['products']) if r.get('record_id') == a.product]
            if len(hits) != 1:
                raise ValueError(f'商品不存在: {a.product}')
            (begin_update if a.update else begin_fill)(hits[0], _update)
        elif a.cmd == 'finish':
            finish_result(a.product, a.draft_id, a.diff_summary, a.seconds, _load_failed(a.failed), _update)
        elif a.cmd == 'blocked':
            mark_blocked(a.product, a.reason, _update)
        else:
            mark_unknown(a.product, _update)
    except (AlreadyFilled, base_gateway.BaseError, ValueError, OSError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1
    action = 'begin_update' if a.cmd == 'begin' and a.update else ('begin_fill' if a.cmd == 'begin' else a.cmd)
    print(json.dumps({'action': action, 'written': written}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
