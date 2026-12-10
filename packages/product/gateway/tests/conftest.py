# pytest 引导（块7 O1 D1 裁决同构）：测试不经 __main__ 入口——环境无 httpx
# 时注入包内 _vendor 纯 Python 树（环境已装则用环境，避免版本漂移双源）。
from __future__ import annotations

import sys
from pathlib import Path

try:
    import httpx  # noqa: F401
except ImportError:
    _vendor = (Path(__file__).resolve().parent.parent
               / "atlasfabric_gateway" / "_vendor")
    if _vendor.is_dir():
        sys.path.insert(0, str(_vendor))
