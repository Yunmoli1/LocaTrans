"""日间 / 夜间主题定义、调色板构建、QSS 渲染与本地偏好持久化。

通过统一使用 Qt Fusion 样式 + 完整 QPalette + 全控件显式前后景色，
彻底避免 Windows 11 深/浅色系统主题导致的白字白底或下拉箭头丢失问题。
"""
from __future__ import annotations

import ctypes
import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from paths import app_root, resource_dir

ROOT = app_root()
ICONS_DIR = resource_dir() / "icons"
SETTINGS_PATH = ROOT / "data" / "settings.json"

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "name": "light",
        "win_bg": "#f3f5f9",
        "surface": "#ffffff",
        "panel_bg": "#ffffff",
        "sidebar_bg": "#e9edf4",
        "sidebar_border": "#d6dce6",
        "sidebar_title": "#141923",
        "sidebar_sub": "#5b6578",
        "nav_text": "#384152",
        "nav_hover_bg": "#dde3ee",
        "nav_hover_text": "#141923",
        "nav_active_bg": "#ffffff",
        "nav_active_text": "#1d4ed8",
        "text": "#181d26",
        "text_muted": "#5a6475",
        "placeholder": "#8b95a7",
        "border": "#cfd6e2",
        "border_subtle": "#e1e6ef",
        "input_bg": "#ffffff",
        "btn_bg": "#ffffff",
        "btn_text": "#1f2633",
        "btn_hover": "#f1f4f9",
        "btn_pressed": "#e5eaf2",
        "btn_disabled_bg": "#f1f3f7",
        "btn_disabled_text": "#9aa3b2",
        "btn_checked_bg": "#e0edff",
        "btn_checked_text": "#1d4ed8",
        "btn_checked_border": "#60a5fa",
        "badge_bg": "#eef2f8",
        "badge_text": "#3d4859",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "accent_pressed": "#1e40af",
        "accent_disabled": "#93c5fd",
        "danger": "#dc2626",
        "danger_hover": "#b91c1c",
        "sel_bg": "#dbeafe",
        "sel_text": "#1e3a8a",
        "item_hover": "#f1f5fb",
        "progress_bg": "#dde3ee",
        "scroll_handle": "#c4ccd9",
        "scroll_hover": "#a6b1c4",
        "seg_bg": "#dce2ec",
        "seg_active_bg": "#ffffff",
        "seg_active_text": "#1d4ed8",
        "seg_text": "#4a5568",
    },
    "dark": {
        "name": "dark",
        "win_bg": "#131720",
        "surface": "#1b202c",
        "panel_bg": "#181d28",
        "sidebar_bg": "#0e1118",
        "sidebar_border": "#232a38",
        "sidebar_title": "#f1f5f9",
        "sidebar_sub": "#7e8aa0",
        "nav_text": "#a6b2c7",
        "nav_hover_bg": "#191f2c",
        "nav_hover_text": "#e6edf8",
        "nav_active_bg": "#21293a",
        "nav_active_text": "#ffffff",
        "text": "#e6ecf7",
        "text_muted": "#929fb5",
        "placeholder": "#64728a",
        "border": "#30394b",
        "border_subtle": "#242c3b",
        "input_bg": "#1b202c",
        "btn_bg": "#222938",
        "btn_text": "#e2e8f4",
        "btn_hover": "#2b3447",
        "btn_pressed": "#333e54",
        "btn_disabled_bg": "#1a1f2b",
        "btn_disabled_text": "#59657c",
        "btn_checked_bg": "#1e3354",
        "btn_checked_text": "#93c5fd",
        "btn_checked_border": "#3b82f6",
        "badge_bg": "#232a3a",
        "badge_text": "#b8c4d9",
        "accent": "#3b82f6",
        "accent_hover": "#2563eb",
        "accent_pressed": "#1d4ed8",
        "accent_disabled": "#24437a",
        "danger": "#ef4444",
        "danger_hover": "#dc2626",
        "sel_bg": "#1f375e",
        "sel_text": "#e0eeff",
        "item_hover": "#242c3c",
        "progress_bg": "#262f40",
        "scroll_handle": "#384359",
        "scroll_hover": "#4c5a75",
        "seg_bg": "#171c26",
        "seg_active_bg": "#273145",
        "seg_active_text": "#ffffff",
        "seg_text": "#8a96ad",
    },
}


def load_saved_theme() -> str:
    """读取用户保存的主题；首次启动自动跟随系统深/浅色。"""
    try:
        if SETTINGS_PATH.exists():
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            t = data.get("theme")
            if t in THEMES:
                return t
    except Exception:
        pass
    app = QApplication.instance()
    if app is not None:
        try:
            if app.styleHints().colorScheme() == Qt.ColorScheme.Dark:
                return "dark"
        except Exception:
            pass
    return "light"


def save_theme(theme_name: str) -> None:
    if theme_name not in THEMES:
        return
    try:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if SETTINGS_PATH.exists():
            try:
                data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        data["theme"] = theme_name
        SETTINGS_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def build_palette(theme_name: str) -> QPalette:
    t = THEMES[theme_name]
    p = QPalette()
    p.setColor(QPalette.Window, QColor(t["win_bg"]))
    p.setColor(QPalette.WindowText, QColor(t["text"]))
    p.setColor(QPalette.Base, QColor(t["input_bg"]))
    p.setColor(QPalette.AlternateBase, QColor(t["panel_bg"]))
    p.setColor(QPalette.ToolTipBase, QColor(t["surface"]))
    p.setColor(QPalette.ToolTipText, QColor(t["text"]))
    p.setColor(QPalette.Text, QColor(t["text"]))
    p.setColor(QPalette.PlaceholderText, QColor(t["placeholder"]))
    p.setColor(QPalette.Button, QColor(t["btn_bg"]))
    p.setColor(QPalette.ButtonText, QColor(t["btn_text"]))
    p.setColor(QPalette.BrightText, QColor("#ffffff"))
    p.setColor(QPalette.Highlight, QColor(t["sel_bg"]))
    p.setColor(QPalette.HighlightedText, QColor(t["sel_text"]))
    p.setColor(QPalette.Link, QColor(t["accent"]))
    # 禁用态文字与控件颜色
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(t["btn_disabled_text"]))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(t["btn_disabled_text"]))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(t["btn_disabled_text"]))
    return p


def build_stylesheet(theme_name: str) -> str:
    t = THEMES[theme_name]
    check_icon = (ICONS_DIR / "check.svg").as_posix()
    chevron_icon = (
        ICONS_DIR / ("chevron-down-dark.svg" if theme_name == "dark" else "chevron-down-light.svg")
    ).as_posix()
    return f"""
QMainWindow, QDialog, QMessageBox, QWidget#pageRoot {{
    background-color: {t["win_bg"]};
    color: {t["text"]};
}}
QScrollArea, QScrollArea > QWidget > QWidget {{
    background-color: {t["win_bg"]};
    border: none;
}}
QLabel {{
    color: {t["text"]};
    background-color: transparent;
}}

/* ---- 侧边栏 ---- */
QWidget#sidebar {{
    background-color: {t["sidebar_bg"]};
    border-right: 1px solid {t["sidebar_border"]};
}}
QLabel#sideTitle {{
    color: {t["sidebar_title"]};
    font-size: 16px;
    font-weight: 700;
    padding: 18px 16px 2px 16px;
}}
QLabel#sideSub {{
    color: {t["sidebar_sub"]};
    font-size: 11px;
    padding: 0px 16px 14px 16px;
}}
QPushButton#navBtn {{
    color: {t["nav_text"]};
    background-color: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 0px;
    text-align: left;
    padding: 11px 16px;
    font-size: 13px;
}}
QPushButton#navBtn:hover {{
    background-color: {t["nav_hover_bg"]};
    color: {t["nav_hover_text"]};
}}
QPushButton#navBtn:checked {{
    background-color: {t["nav_active_bg"]};
    color: {t["nav_active_text"]};
    font-weight: 600;
    border-left: 3px solid {t["accent"]};
}}
QLabel#sideFoot {{
    color: {t["sidebar_sub"]};
    font-size: 11px;
    padding: 8px 14px 14px 14px;
}}

/* 侧边栏日间/夜间分段开关 */
QFrame#themeBox {{
    background-color: {t["seg_bg"]};
    border: 1px solid {t["sidebar_border"]};
    border-radius: 7px;
}}
QPushButton#themeSegBtn {{
    background-color: transparent;
    color: {t["seg_text"]};
    border: none;
    border-radius: 5px;
    padding: 5px 8px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#themeSegBtn:hover:!checked {{
    color: {t["nav_hover_text"]};
}}
QPushButton#themeSegBtn:checked {{
    background-color: {t["seg_active_bg"]};
    color: {t["seg_active_text"]};
    font-weight: 600;
}}

/* ---- 顶部操作栏 & 标签 ---- */
QFrame#topBar {{
    background-color: {t["panel_bg"]};
    border: 1px solid {t["border_subtle"]};
    border-radius: 8px;
}}
QFrame#snipPopup {{
    background-color: {t["panel_bg"]};
    border: 1px solid {t["accent"]};
    border-radius: 10px;
}}
QLabel#engineBadge {{
    color: {t["badge_text"]};
    background-color: {t["badge_bg"]};
    border-radius: 5px;
    padding: 4px 9px;
    font-size: 12px;
}}
QLabel#paneTitle {{
    color: {t["text"]};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#mutedHint {{
    color: {t["text_muted"]};
    font-size: 12px;
}}
QLabel#imgThumb {{
    background-color: {t["win_bg"]};
    border: 1px solid {t["border"]};
    border-radius: 6px;
    padding: 2px;
}}
QLabel#imgThumb:hover {{
    border-color: {t["accent"]};
}}

/* ---- 下拉选择框（含弹出列表，显式锁定前景/背景色） ---- */
QComboBox {{
    background-color: {t["input_bg"]};
    color: {t["text"]};
    border: 1px solid {t["border"]};
    border-radius: 6px;
    padding: 5px 28px 5px 10px;
    min-height: 22px;
    font-size: 13px;
}}
QComboBox:hover {{
    border-color: {t["accent"]};
}}
QComboBox:disabled {{
    background-color: {t["btn_disabled_bg"]};
    color: {t["btn_disabled_text"]};
    border-color: {t["border_subtle"]};
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border-left: 1px solid {t["border_subtle"]};
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
    background-color: transparent;
}}
QComboBox::down-arrow {{
    image: url("{chevron_icon}");
    width: 12px;
    height: 12px;
}}
QComboBox QAbstractItemView {{
    background-color: {t["surface"]};
    color: {t["text"]};
    border: 1px solid {t["border"]};
    border-radius: 6px;
    padding: 4px;
    outline: 0;
    selection-background-color: {t["sel_bg"]};
    selection-color: {t["sel_text"]};
}}
QComboBox QAbstractItemView::item {{
    min-height: 28px;
    padding: 4px 10px;
    color: {t["text"]};
    border-radius: 4px;
}}
QComboBox QAbstractItemView::item:hover {{
    background-color: {t["item_hover"]};
    color: {t["text"]};
}}
QComboBox QAbstractItemView::item:selected {{
    background-color: {t["sel_bg"]};
    color: {t["sel_text"]};
}}

/* ---- 输入框 / 编辑器 / 列表 ---- */
QLineEdit, QPlainTextEdit, QListWidget {{
    background-color: {t["input_bg"]};
    color: {t["text"]};
    border: 1px solid {t["border"]};
    border-radius: 8px;
    padding: 7px;
    outline: 0;
    selection-background-color: {t["sel_bg"]};
    selection-color: {t["sel_text"]};
}}
QPlainTextEdit:focus, QLineEdit:focus {{
    border: 1px solid {t["accent"]};
}}
QListWidget::item {{
    color: {t["text"]};
    padding: 7px 10px;
    border-radius: 6px;
    margin: 1px 0px;
}}
QListWidget::item:hover:!selected {{
    background-color: {t["item_hover"]};
    color: {t["text"]};
}}
QListWidget::item:selected {{
    background-color: {t["sel_bg"]};
    color: {t["sel_text"]};
}}

/* ---- 表格（术语表） ---- */
QTableWidget, QTableView {{
    background-color: {t["input_bg"]};
    color: {t["text"]};
    gridline-color: {t["border_subtle"]};
    border: 1px solid {t["border"]};
    border-radius: 8px;
    outline: 0;
    selection-background-color: {t["sel_bg"]};
    selection-color: {t["sel_text"]};
}}
QTableWidget::item, QTableView::item {{
    color: {t["text"]};
    padding: 5px 8px;
}}
QTableWidget::item:selected, QTableView::item:selected {{
    background-color: {t["sel_bg"]};
    color: {t["sel_text"]};
}}
QHeaderView::section {{
    background-color: {t["badge_bg"]};
    color: {t["text"]};
    border: none;
    border-bottom: 1px solid {t["border"]};
    border-right: 1px solid {t["border_subtle"]};
    padding: 7px 10px;
    font-weight: 600;
    font-size: 12px;
}}
QTableCornerButton::section {{
    background-color: {t["badge_bg"]};
    border: none;
    border-bottom: 1px solid {t["border"]};
}}

/* ---- 复选框 ---- */
QCheckBox {{
    color: {t["text"]};
    spacing: 7px;
    font-size: 13px;
    background-color: transparent;
}}
QCheckBox:disabled {{
    color: {t["btn_disabled_text"]};
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {t["border"]};
    background-color: {t["input_bg"]};
}}
QCheckBox::indicator:hover {{
    border-color: {t["accent"]};
}}
QCheckBox::indicator:checked {{
    background-color: {t["accent"]};
    border-color: {t["accent"]};
    image: url("{check_icon}");
}}
QCheckBox::indicator:disabled {{
    background-color: {t["btn_disabled_bg"]};
    border-color: {t["border_subtle"]};
}}

/* ---- 按钮 ---- */
QPushButton {{
    background-color: {t["btn_bg"]};
    color: {t["btn_text"]};
    border: 1px solid {t["border"]};
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 13px;
}}
QPushButton:hover {{
    background-color: {t["btn_hover"]};
    border-color: {t["accent"]};
}}
QPushButton:pressed {{
    background-color: {t["btn_pressed"]};
}}
QPushButton:disabled {{
    background-color: {t["btn_disabled_bg"]};
    color: {t["btn_disabled_text"]};
    border-color: {t["border_subtle"]};
}}
QPushButton:checked {{
    background-color: {t["btn_checked_bg"]};
    color: {t["btn_checked_text"]};
    border-color: {t["btn_checked_border"]};
}}

QPushButton#primaryBtn {{
    background-color: {t["accent"]};
    color: #ffffff;
    border: none;
    font-weight: 600;
    padding: 7px 18px;
}}
QPushButton#primaryBtn:hover {{
    background-color: {t["accent_hover"]};
}}
QPushButton#primaryBtn:pressed {{
    background-color: {t["accent_pressed"]};
}}
QPushButton#primaryBtn:disabled {{
    background-color: {t["accent_disabled"]};
    color: #dbeafe;
}}
QPushButton#primaryBtn[danger="true"] {{
    background-color: {t["danger"]};
    color: #ffffff;
}}
QPushButton#primaryBtn[danger="true"]:hover {{
    background-color: {t["danger_hover"]};
}}

QPushButton#swapBtn {{
    padding: 5px 10px;
    font-size: 14px;
    font-weight: 600;
}}
QPushButton#miniBtn {{
    padding: 3px 10px;
    font-size: 12px;
}}

/* ---- 进度条 / 分隔条 / 滚动条 / 状态栏 / 菜单 ---- */
QProgressBar {{
    background-color: {t["progress_bg"]};
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
}}
QProgressBar::chunk {{
    background-color: {t["accent"]};
    border-radius: 4px;
}}

QSplitter::handle {{
    background-color: transparent;
}}
QSplitter::handle:hover {{
    background-color: {t["sel_bg"]};
}}

QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {t["scroll_handle"]};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t["scroll_hover"]};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {t["scroll_handle"]};
    border-radius: 4px;
    min-width: 24px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {t["scroll_hover"]};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}

QMenu {{
    background-color: {t["surface"]};
    color: {t["text"]};
    border: 1px solid {t["border"]};
    border-radius: 6px;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 20px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {t["sel_bg"]};
    color: {t["sel_text"]};
}}

QToolTip {{
    background-color: {t["surface"]};
    color: {t["text"]};
    border: 1px solid {t["border"]};
    border-radius: 4px;
    padding: 4px 8px;
}}

QStatusBar {{
    background-color: {t["panel_bg"]};
    border-top: 1px solid {t["border_subtle"]};
    color: {t["text_muted"]};
    font-size: 12px;
}}
"""


def set_windows_titlebar_dark(window: QWidget, dark: bool) -> None:
    """在 Windows 10/11 上同步切换原生窗口标题栏的深/浅色。"""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.winId())
        val = ctypes.c_int(1 if dark else 0)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 20H1+ / Win11), 19 兼容旧版 Win10
        dwmapi = ctypes.windll.dwmapi
        for attr in (20, 19):
            res = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
            if res == 0:
                break
    except Exception:
        pass


def apply_theme(app: QApplication, theme_name: str, window: QWidget | None = None) -> None:
    """应用主题到整个 QApplication（含 Fusion 样式、调色板、QSS 和标题栏）。"""
    if theme_name not in THEMES:
        theme_name = "light"
    app.setStyle("Fusion")
    app.setPalette(build_palette(theme_name))
    app.setStyleSheet(build_stylesheet(theme_name))
    if window is not None:
        set_windows_titlebar_dark(window, theme_name == "dark")
