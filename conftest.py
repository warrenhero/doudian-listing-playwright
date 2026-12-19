"""让技能根目录的 `python -m pytest` 能直接收集 A/B 两段测试。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for p in (ROOT / "scripts" / "prep", ROOT / "scripts" / "draft"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
