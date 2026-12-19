#!/usr/bin/env python3
"""打印该款 Base：python scripts/resolve_base.py [--style-code C] [--folder F]
  ->  {"base_token": "...", "base_url": "...", "source": "product|last_batch|legacy",
       "style_code": "...", "folder": "...", "last_batch": {...} | null}

读 ~/.doudian-listing-prep/binding.json（环境变量 ANGE_BINDING_FILE 可改位置）。
旧 base_token 只在没有任何该款线索时兜底，输出 source=legacy。
"""
import json
import os
import sys
from pathlib import Path


def _entry(raw):
    if isinstance(raw, dict) and raw.get("base_token"):
        return raw
    if isinstance(raw, str) and raw:
        return {"base_token": raw}
    return None


def _matches(bases, folder_name, style_code):
    """绑定条目同时满足目录名与 style_code（给了哪个比哪个）。条目键是款目录名。"""
    hits = []
    for key, raw in (bases or {}).items():
        entry = _entry(raw)
        if not entry:
            continue
        entry_folder = Path(entry["folder"]).name if entry.get("folder") else key
        if folder_name and key != folder_name and entry_folder != folder_name:
            continue
        if style_code and entry.get("style_code") != style_code:
            continue
        hits.append((key, entry))
    return hits


def _hit(entry, source, style_code=None, folder=None):
    return {"base_token": entry["base_token"], "source": source, "base_url": entry.get("base_url"),
            "style_code": entry.get("style_code") or style_code, "folder": folder or entry.get("folder")}


def _resolve(data, explicit, style_code, folder):
    if explicit:
        return {"base_token": explicit, "source": "explicit", "base_url": None,
                "style_code": style_code, "folder": folder}
    bases = data.get("bases") or {}
    active = data.get("active") or {}
    last = data.get("last_batch") or {}
    if folder or style_code:
        # 显式指定款时必须精确命中该款；找不到就报错，绝不回退到 active/last 的其他款。
        hits = _matches(bases, Path(folder).name if folder else None, style_code)
        if len(hits) == 1:
            _, entry = hits[0]
            return _hit(entry, "product", style_code, folder)
        if not bases and data.get("base_token"):  # 旧单 Base 安装：完全没有分款 Base
            return {"base_token": data["base_token"], "source": "legacy", "base_url": data.get("base_url"),
                    "style_code": style_code, "folder": folder}
        return None
    # 没指定款：active → last_batch → 旧单 Base（只在完全没有分款 Base 时兜底）
    for name in dict.fromkeys(k for k in (active.get("folder"), active.get("style_code"),
                                          last.get("style_code")) if k):
        entry = _entry(bases.get(name))
        if entry:
            return _hit(entry, "product", active.get("style_code") or last.get("style_code"),
                        active.get("folder"))
    for code in dict.fromkeys(k for k in (active.get("style_code"), last.get("style_code")) if k):
        hits = _matches(bases, None, code)
        if hits:
            return _hit(hits[0][1], "product", code, active.get("folder"))
    if last.get("base_token"):
        return {"base_token": last["base_token"], "source": "last_batch", "base_url": None,
                "style_code": last.get("style_code"), "folder": last.get("folder")}
    if not bases and data.get("base_token"):
        return {"base_token": data["base_token"], "source": "legacy", "base_url": data.get("base_url"),
                "style_code": None, "folder": None}
    return None


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    explicit = style_code = folder = None
    i = 0
    while i < len(args):
        if args[i] == "--base-token" and i + 1 < len(args):
            explicit = args[i + 1]; i += 2
        elif args[i] == "--style-code" and i + 1 < len(args):
            style_code = args[i + 1]; i += 2
        elif args[i] == "--folder" and i + 1 < len(args):
            folder = args[i + 1]; i += 2
        else:
            i += 1
    path = Path(os.environ.get("ANGE_BINDING_FILE") or Path.home() / ".doudian-listing-prep" / "binding.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("没有找到 Base 绑定：请先运行 doudian-listing 的 scripts/prep/cli/bootstrap.py --style-code <款式编码> --folder <款目录>",
              file=sys.stderr)
        return 1
    resolved = _resolve(data, explicit, style_code, folder)
    if not resolved:
        print("没有找到该款的 Base：请先运行 scripts/prep/cli/bootstrap.py --style-code <款式编码> --folder <款目录>",
              file=sys.stderr)
        return 1
    print(json.dumps({"base_token": resolved["base_token"],
                      "base_url": resolved["base_url"] or data.get("base_url"),
                      "style_code": resolved["style_code"],
                      "folder": resolved["folder"],
                      "source": resolved["source"],
                      "title": data.get("title"),
                      "last_batch": data.get("last_batch")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
