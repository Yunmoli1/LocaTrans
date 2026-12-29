"""应用设置持久化：统一读写 data/settings.json（兼容 theme.py 写入的 theme 字段）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

from paths import app_root

ROOT = app_root()
SETTINGS_PATH = ROOT / "data" / "settings.json"

DEFAULTS: dict = {
    "close_to_tray": True,
    "hotkey_enabled": True,
    "hotkey_show": "Alt+Shift+Q",
    "hotkey_clipboard": "Alt+Shift+T",
    "hotkey_snip": "Alt+Shift+S",
    "snip_mode": "popup",  # "popup" = 选区旁轻量浮窗 | "main" = 直接送入主窗口
    "snip_copy_image": True,  # 截图完成后自动将截图放入系统剪贴板
    "hf_endpoint": "https://hf-mirror.com",
    "last_pair": "en>zh",
    "auto_translate": False,
    "auto_detect_lang": True,
}


def load() -> dict:
    """读取全部配置，缺失字段以默认值补齐。"""
    data = dict(DEFAULTS)
    try:
        if SETTINGS_PATH.exists():
            raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data.update(raw)
    except Exception:
        pass
    return data


def save(updates: dict) -> dict:
    """增量合并保存配置（保留未知字段如 theme），返回保存后的完整字典。"""
    cur: dict = {}
    try:
        if SETTINGS_PATH.exists():
            raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cur.update(raw)
    except Exception:
        pass
    cur.update(updates)
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(
        json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return cur


def apply_hf_endpoint(endpoint: str | None = None) -> str:
    """把 HF 镜像地址同步到当前进程环境变量。"""
    ep = (endpoint if endpoint is not None else str(load().get("hf_endpoint", ""))).strip()
    if not ep:
        ep = DEFAULTS["hf_endpoint"]
    os.environ["HF_ENDPOINT"] = ep
    return ep
