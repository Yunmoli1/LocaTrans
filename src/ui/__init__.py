"""LocaTrans 界面子模块包（按页面与职责拆分）。"""
from __future__ import annotations

from ui.file_page import FileTranslatePage
from ui.glossary_page import CreateWordbookDialog, GlossaryPage
from ui.helpers import (
    MAX_PREVIEW_CHARS,
    _format_text_stats,
    _glossary_pair_key,
    _key_pair,
    _mb,
    _pair_key,
    _populate_pair_combo,
    _set_btn_danger,
    split_lines,
)
from ui.history_page import HistoryView
from ui.settings_page import SettingsPage
from ui.widgets import (
    DropList,
    ImagePreviewStrip,
    ImageViewerDialog,
    SourcePlainTextEdit,
    _ClickableThumb,
    _PanScrollArea,
    _load_pixmap_safe,
)
from ui.workers import FileWorker, OcrWorker, PairWorker, TranslateWorker

__all__ = [
    "CreateWordbookDialog",
    "DropList",
    "FileTranslatePage",
    "FileWorker",
    "GlossaryPage",
    "HistoryView",
    "ImagePreviewStrip",
    "ImageViewerDialog",
    "MAX_PREVIEW_CHARS",
    "OcrWorker",
    "PairWorker",
    "SettingsPage",
    "SourcePlainTextEdit",
    "TranslateWorker",
    "_ClickableThumb",
    "_PanScrollArea",
    "_format_text_stats",
    "_glossary_pair_key",
    "_key_pair",
    "_load_pixmap_safe",
    "_mb",
    "_pair_key",
    "_populate_pair_combo",
    "_set_btn_danger",
    "split_lines",
]
