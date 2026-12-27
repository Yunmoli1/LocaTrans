"""统一路径解析：同时兼容源码运行与 PyInstaller (--onedir) 独立发行包运行。

- app_root()     : 可写运行根目录（models/、data/、translations/、.hf-cache/ 所在位置）
- resource_dir() : 只读内置资源目录（icons/ 所在位置）
"""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_dir() -> Path:
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent
