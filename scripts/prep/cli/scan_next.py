"""默认入口：扫描素材库，返回第一个还没建好草稿的款。

python scripts/prep/cli/scan_next.py [--root <素材库目录>] [--base-token <Base>]
root 取值：--root > 环境变量 ANGE_WORKSPACE_ROOT > resources/config/workspace.json。

每款独立 Base：按 binding.bases[目录名或款式编码] -> 按标题（目录名/款式编码）查找 -> 旧 base_token（只读）判断状态。
输出 {root,total,done,pending,skipped,selected,warnings}；selected 为 null 表示全部已处理。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from base.runner import BaseError, LarkRunner  # noqa: E402
from cli._common import (CONFIG, CliError, make_store, read_binding, run,  # noqa: E402
                         find_token, title_matches)
from ingest.folder import erp_style_code  # noqa: E402
from ingest.workspace import is_style_dir, list_dirs, scan  # noqa: E402


def workspace_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("ANGE_WORKSPACE_ROOT")
    if env:
        return Path(env)
    config = CONFIG / "workspace.json"
    if not config.is_file():
        raise CliError(f"缺少素材库配置 {config}：写入 {{\"root\": \"<素材库目录>\"}}，或用 --root 指定")
    root = json.loads(config.read_text(encoding="utf-8")).get("root")
    if not root:
        raise CliError(f"{config} 未配置 root")
    return Path(root)


def _one(v):
    return v[0] if isinstance(v, list) and v else v


def _tokens_for(folder_name: str, erp_code: str | None, binding: dict,
                runner: LarkRunner, warnings: list[str]) -> list[str]:
    """按优先级列候选 Base：绑定表（目录名/款式编码）→ 标题精确匹配（目录名/款式编码）。

    标题命中但 Base 里没有当前款行时由调用方继续尝试后续候选。
    """
    bases = binding.get("bases") or {}
    keys = list(dict.fromkeys(k for k in (folder_name, erp_code) if k))
    tokens: list[str] = []
    for key in keys:
        entry = bases.get(key)
        token = entry.get("base_token") if isinstance(entry, dict) else entry
        if token and token not in tokens:
            tokens.append(token)
    for key in keys:
        matches = title_matches(runner, key, warnings)
        if len(matches) > 1:
            warnings.append(f"标题「{key}」有多个 Base，无法自动判断是否已处理")
            continue
        if matches:
            token = find_token(matches[0])
            if token and token not in tokens:
                tokens.append(token)
    return tokens


def _read_state(token: str, code: str, exec, warnings: list[str]) -> dict | None:
    """只按款式键精确匹配；不拿别的款的行顶替（旧 Base 只有一行时也不能误判）。"""
    try:
        rows = make_store(token, exec)._rows("products")
    except BaseError as exc:
        warnings.append(f"读不到该款 Base（{token}）：{exc}")
        return None
    match = [r for r in rows if str(r.get("款式键") or "") == code]
    if len(match) != 1:
        return None
    row = match[0]
    return {"资料状态": _one(row.get("资料状态")), "草稿状态": _one(row.get("草稿状态"))}


def collect(args, exec) -> dict:
    root = workspace_root(args.root)
    warnings: list[str] = []
    binding = read_binding()
    runner = LarkRunner(exec)
    dirs = list_dirs(root)
    states: dict[str, dict] = {}
    erp_codes: dict[str, str] = {}
    for folder in dirs:
        if not is_style_dir(folder):
            continue
        # 目录名不是改款编码时以 ERP 编码为准；Base 绑定键/标题也用目录名与 ERP 编码两者查找
        erp_code = erp_style_code(str(folder))
        code = erp_code or folder.name
        if erp_code:
            erp_codes[folder.name] = erp_code
        if args.base_token:
            tokens = [args.base_token]
        else:
            tokens = _tokens_for(folder.name, erp_code, binding, runner, warnings)
            legacy = binding.get("base_token")  # 旧 Base 只读兜底
            if legacy and legacy not in tokens:
                tokens.append(legacy)
        state = None
        read_warnings: list[str] = []
        for token in tokens:
            state = _read_state(token, code, exec, read_warnings)
            if state:
                break
        if state:
            states[folder.name] = state
        else:
            warnings.extend(read_warnings)
    result = scan(root, states, erp_codes=erp_codes)
    return {"root": str(root).replace("\\", "/"), **result,
            "warnings": list(dict.fromkeys(warnings))}


def main(argv: list[str] | None = None, exec=None) -> int:
    p = argparse.ArgumentParser(description="扫描素材库，选下一个待处理的款")
    p.add_argument("--root", help="素材库目录；默认读 resources/config/workspace.json")
    p.add_argument("--base-token", help="强制用这个 Base 判断全部款（调试用）")
    args = p.parse_args(argv)
    return run(lambda: collect(args, exec))


if __name__ == "__main__":
    sys.exit(main())
