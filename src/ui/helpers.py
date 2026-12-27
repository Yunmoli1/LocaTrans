"""UI 通用辅助函数与常量。"""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QListView, QPushButton

from engine import MODEL_CATALOG, Translator

MAX_PREVIEW_CHARS = 200_000  # 预览上限，避免数 MB 长篇译本卡顿界面


def split_lines(text: str) -> list[str]:
    """按行切分：保留正文内部空行以维持段落结构，去除首尾纯空行。"""
    if not text.strip():
        return []
    lines = [ln.strip() for ln in text.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _pair_key(pair: tuple[str, str]) -> str:
    """语言对的字符串键（PySide6 的 userData 存元组会被转成列表，查找会失配）。"""
    return f"{pair[0]}>{pair[1]}"


def _glossary_pair_key(pair: tuple[str, str]) -> str:
    """术语表按语种方向归一化键（如 en_nllb>zh_nllb 自动复用 en>zh 术语表）。"""
    return f"{pair[0].split('_')[0]}>{pair[1].split('_')[0]}"


def _key_pair(key: str) -> tuple[str, str]:
    src, tgt = key.split(">")
    return src, tgt


def _mb(n_bytes: int) -> str:
    return f"{n_bytes / 1024 / 1024:.0f}"


def _format_text_stats(text: str) -> str:
    if not text:
        return "0 字 · 0 行"
    chars = len(text.replace("\n", "").replace("\r", ""))
    non_empty = sum(1 for ln in text.splitlines() if ln.strip())
    return f"{chars} 字 · {non_empty} 段"


def _set_btn_danger(btn: QPushButton, danger: bool) -> None:
    btn.setProperty("danger", "true" if danger else "false")
    btn.style().unpolish(btn)
    btn.style().polish(btn)


def _populate_pair_combo(combo: QComboBox) -> None:
    combo.setView(QListView())
    combo.clear()
    combo.setMaxVisibleItems(12)
    for (src, tgt), cat in MODEL_CATALOG.items():
        suffix = "" if Translator.is_downloaded(src, tgt) else "（未下载）"
        combo.addItem(cat["label"] + suffix, _pair_key((src, tgt)))
