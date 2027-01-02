"""LocaTrans：本地离线翻译桌面端主入口。

功能:
  - 文本翻译：多语言对（Opus-MT / NLLB-200）、方向互换、流式输出、保留段落空行、快捷键、历史去重
  - 截图翻译：全局快捷键全屏框选离线 OCR，支持选区旁轻量浮窗与自动写入剪贴板
  - 文件翻译：支持拖入文件/文件夹（txt/md/srt/vtt/docx/xlsx/pptx/pdf/图片），原格式保真与双语对照输出
  - 多词库术语表：多词库独立启停、内置领域词库、TXT/TSV/CSV/JSON 导入导出
  - 翻译记录：实时搜索、双栏对照、一键回填/复制/删除/清空

运行: .venv/Scripts/python.exe src/app.py
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QAction, QFont, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from engine import (
    MODEL_CATALOG,
    Translator,
    evict_model_cache,
    make_passthrough,
    resolve_auto_pair,
)
import formats
import glossary
import history
import hotkeys
import model_manager
import ocr
from paths import app_root, is_frozen, resource_dir
import settings
import snipper
import theme
from ui import (
    CreateWordbookDialog,
    DropList,
    FileTranslatePage,
    FileWorker,
    GlossaryPage,
    HistoryView,
    ImagePreviewStrip,
    ImageViewerDialog,
    MAX_PREVIEW_CHARS,
    OcrWorker,
    PairWorker,
    SettingsPage,
    SourcePlainTextEdit,
    TranslateWorker,
    _ClickableThumb,
    _PanScrollArea,
    _format_text_stats,
    _glossary_pair_key,
    _key_pair,
    _load_pixmap_safe,
    _mb,
    _pair_key,
    _populate_pair_combo,
    _set_btn_danger,
    split_lines,
)

ROOT = app_root()
_ICONS = resource_dir() / "icons"
APP_ICON_PATH = (
    _ICONS / "app.ico" if (_ICONS / "app.ico").exists() else _ICONS / "app.svg"
)
APP_USER_MODEL_ID = "LocaTrans.OfflineTranslator.App"
SINGLE_INSTANCE_NAME = "LocaTrans_SingleInstance_v1"


class MainWindow(QMainWindow):
    def __init__(self, *, autoload_pair: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("LocaTrans - 本地离线翻译")
        self.resize(1080, 680)
        self.setMinimumSize(820, 520)
        if APP_ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(APP_ICON_PATH)))

        self.translators: dict[tuple[str, str], Translator] = {}
        self.translator: Translator | None = None
        self.current_pair: tuple[str, str] | None = None
        self.worker: TranslateWorker | None = None
        self.pair_worker: PairWorker | None = None
        self.ocr_worker: OcrWorker | None = None
        self._snip_overlay: snipper.ScreenSnipperOverlay | None = None
        self._snip_popup: snipper.SnipResultPopup | None = None
        self._snip_worker: snipper.SnipTranslateWorker | None = None
        self._retired_snip_workers: list[snipper.SnipTranslateWorker] = []
        self._snip_hid_main = False
        self._t0 = 0.0
        self._force_quit = False
        self._tray_notified = False
        self._tray: QSystemTrayIcon | None = None
        self._tray_pin_action: QAction | None = None
        self._tray_snip_action: QAction | None = None
        self._instance_server: QLocalServer | None = None
        self._pending_auto_translate = False
        self._last_translated_key: tuple[tuple[str, str], str] | None = None
        self.current_theme = theme.load_saved_theme()
        self._cfg = settings.load()
        settings.apply_hf_endpoint(self._cfg.get("hf_endpoint"))
        self._restore_window_geometry()

        # 下载进度轮询
        self._poll = QTimer(self)
        self._poll.setInterval(500)
        self._poll.timeout.connect(self._poll_download)

        # 翻译实时计时
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

        # 自动翻译防抖定时器（停顿 650ms 后自动触发）
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(650)
        self._auto_timer.timeout.connect(self._on_auto_translate_timeout)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())
        root.addWidget(self._build_stack(), 1)
        self.setCentralWidget(central)

        # 窗口内快捷键：Ctrl+Enter 翻译，Esc 停止
        QShortcut(QKeySequence("Ctrl+Return"), self, self._on_shortcut_translate)
        QShortcut(QKeySequence("Ctrl+Enter"), self, self._on_shortcut_translate)
        QShortcut(QKeySequence("Escape"), self, self._on_shortcut_stop)

        # 全局热键 + 系统托盘
        self._hotkeys = hotkeys.GlobalHotkeyManager(self)
        self._hotkeys.triggered.connect(self._on_global_hotkey)
        self._init_tray()
        self._apply_settings(self._cfg, save=False, announce=False)

        self.set_theme(self.current_theme, save=False, announce=False)

        if autoload_pair:
            self.statusBar().showMessage("引擎加载中…")
            init_pair = self._resolve_initial_pair()
            self._switch_pair(init_pair)  # 恢复上次已下载的语言对，默认 en→zh
        else:
            self.statusBar().showMessage("就绪")

    def _resolve_initial_pair(self) -> tuple[str, str]:
        """优先恢复上次使用的已下载语言对，避免启动时误弹下载提示。"""
        saved = str(self._cfg.get("last_pair", "en>zh"))
        try:
            pair = _key_pair(saved)
            if pair in MODEL_CATALOG and Translator.is_downloaded(*pair):
                return pair
        except Exception:
            pass
        return ("en", "zh")

    def _restore_window_geometry(self) -> None:
        size = self._cfg.get("window_size")
        if isinstance(size, list) and len(size) == 2:
            try:
                w = max(820, min(3840, int(size[0])))
                h = max(520, min(2160, int(size[1])))
                self.resize(w, h)
            except Exception:
                pass
        pos = self._cfg.get("window_pos")
        if isinstance(pos, list) and len(pos) == 2:
            try:
                x, y = int(pos[0]), int(pos[1])
                screens = QApplication.screens()
                if any(s.availableGeometry().contains(x + 40, y + 40) for s in screens):
                    self.move(x, y)
            except Exception:
                pass

    def _save_window_geometry(self) -> None:
        if self.isMinimized() or self.isMaximized():
            return
        try:
            g = self.geometry()
            settings.save(
                {
                    "window_size": [g.width(), g.height()],
                    "window_pos": [g.x(), g.y()],
                }
            )
        except Exception:
            pass

    # ---- 布局 ----

    def _build_sidebar(self) -> QWidget:
        """导航式侧边栏：品牌标题 + 功能入口 + 日间/夜间模式切换。"""
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setAttribute(Qt.WA_StyledBackground, True)
        sidebar.setFixedWidth(196)

        v = QVBoxLayout(sidebar)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        title = QLabel("LocaTrans")
        title.setObjectName("sideTitle")
        v.addWidget(title)

        sub = QLabel("完全离线 · 本地推理")
        sub.setObjectName("sideSub")
        v.addWidget(sub)

        self.nav_buttons: dict[str, QPushButton] = {}
        for idx, name in enumerate(("翻译", "文件翻译", "翻译记录", "术语表", "⚙ 设置")):
            btn = QPushButton(name)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            v.addWidget(btn)
            self.nav_buttons[name] = btn
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for idx, btn in enumerate(self.nav_buttons.values()):
            self.nav_group.addButton(btn, idx)
        self.nav_group.idClicked.connect(self._on_nav)

        v.addStretch(1)

        # 日间 / 夜间模式切换器
        theme_wrap = QWidget()
        tw_l = QVBoxLayout(theme_wrap)
        tw_l.setContentsMargins(12, 6, 12, 4)
        tw_l.setSpacing(0)

        theme_box = QFrame()
        theme_box.setObjectName("themeBox")
        tb_l = QHBoxLayout(theme_box)
        tb_l.setContentsMargins(3, 3, 3, 3)
        tb_l.setSpacing(3)

        self.light_btn = QPushButton("☀ 日间")
        self.light_btn.setObjectName("themeSegBtn")
        self.light_btn.setCheckable(True)
        self.light_btn.setToolTip("切换到日间浅色模式")
        self.dark_btn = QPushButton("🌙 夜间")
        self.dark_btn.setObjectName("themeSegBtn")
        self.dark_btn.setCheckable(True)
        self.dark_btn.setToolTip("切换到夜间暗色模式")

        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_group.addButton(self.light_btn, 0)
        self.theme_group.addButton(self.dark_btn, 1)
        self.light_btn.clicked.connect(lambda: self.set_theme("light"))
        self.dark_btn.clicked.connect(lambda: self.set_theme("dark"))

        tb_l.addWidget(self.light_btn, 1)
        tb_l.addWidget(self.dark_btn, 1)
        tw_l.addWidget(theme_box)
        v.addWidget(theme_wrap)

        self.side_foot = QLabel("Ctrl+Enter 快速翻译\nEsc 停止当前任务")
        self.side_foot.setObjectName("sideFoot")
        v.addWidget(self.side_foot)
        return sidebar

    def set_theme(self, theme_name: str, *, save: bool = True, announce: bool = True) -> None:
        """切换日间 / 夜间模式并同步窗口标题栏与侧边栏开关。"""
        if theme_name not in theme.THEMES:
            theme_name = "light"
        self.current_theme = theme_name
        app = QApplication.instance()
        if app is not None:
            theme.apply_theme(app, theme_name, self)
        self.light_btn.setChecked(theme_name == "light")
        self.dark_btn.setChecked(theme_name == "dark")
        if save:
            theme.save_theme(theme_name)
        if announce:
            label = "夜间暗色模式" if theme_name == "dark" else "日间浅色模式"
            self.statusBar().showMessage(f"已切换至{label}", 2500)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        theme.set_windows_titlebar_dark(self, self.current_theme == "dark")

    def _build_stack(self) -> QWidget:
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_translate_page())  # index 0
        self.file_page = FileTranslatePage(
            get_translator=lambda: self.translator,
            on_status=lambda m: self.statusBar().showMessage(m),
            on_pair_selected=self._on_pair_selected_from,
            on_swap_pair=self._swap_pair,
            on_busy_changed=self._on_file_busy_changed,
            on_glossary_toggled=self._on_glossary_toggled,
            on_auto_detect_toggled=self._on_auto_detect_toggled,
            auto_detect_enabled=bool(self._cfg.get("auto_detect_lang", True)),
        )
        self.stack.addWidget(self.file_page)  # index 1
        self.history_view = HistoryView(
            on_load=self._load_from_history,
            on_status=lambda m: self.statusBar().showMessage(m, 3000),
        )
        self.stack.addWidget(self.history_view)  # index 2
        self.glossary_page = GlossaryPage(
            on_status=lambda m: self.statusBar().showMessage(m, 3500),
            on_glossary_changed=self._refresh_glossary_indicators,
        )
        self.stack.addWidget(self.glossary_page)  # index 3
        self.settings_page = SettingsPage(
            on_apply_settings=lambda cfg: self._apply_settings(cfg, save=True, announce=True),
            on_auto_pick_hotkeys=self._auto_pick_hotkeys,
            on_delete_model=self._delete_local_model,
            on_restart_app=self._restart_app,
            on_quit_app=self._quit_app,
            on_status=lambda m: self.statusBar().showMessage(m, 3500),
        )
        self.stack.addWidget(self.settings_page)  # index 4
        return self.stack

    def _build_translate_page(self) -> QWidget:
        """翻译页：顶部操作栏（语言对/互换/置顶/清空/翻译）+ 可调双栏编辑器。"""
        page = QWidget()
        page.setObjectName("pageRoot")
        v = QVBoxLayout(page)
        v.setContentsMargins(14, 14, 14, 14)
        v.setSpacing(12)

        bar = QFrame()
        bar.setObjectName("topBar")
        top = QHBoxLayout(bar)
        top.setContentsMargins(10, 8, 10, 8)
        top.setSpacing(6)

        self.pair_combo = QComboBox()
        self.pair_combo.setMinimumWidth(168)
        _populate_pair_combo(self.pair_combo)
        self.pair_combo.currentIndexChanged.connect(
            lambda _i: self._on_pair_selected_from(self.pair_combo)
        )
        top.addWidget(self.pair_combo)

        self.swap_btn = QPushButton("⇄")
        self.swap_btn.setObjectName("swapBtn")
        self.swap_btn.setToolTip("互换翻译方向")
        self.swap_btn.clicked.connect(self._swap_pair)
        top.addWidget(self.swap_btn)

        self.engine_label = QLabel("引擎加载中…")
        self.engine_label.setObjectName("engineBadge")
        top.addWidget(self.engine_label)
        top.addStretch(1)

        self.glossary_chk = QCheckBox("术语表")
        self.glossary_chk.setChecked(glossary.is_global_enabled())
        self.glossary_chk.setToolTip("启用后按左侧「术语表」页面配置的专有名词锁定译文")
        self.glossary_chk.toggled.connect(self._on_glossary_toggled)
        top.addWidget(self.glossary_chk)

        self.auto_detect_chk = QCheckBox("自动切换")
        self.auto_detect_chk.setChecked(bool(self._cfg.get("auto_detect_lang", True)))
        self.auto_detect_chk.setToolTip(
            "自动识别源文语种并切换到本机已下载的对应引擎（如中↔英/日/韩/法/俄/德/西）"
        )
        self.auto_detect_chk.toggled.connect(self._on_auto_detect_toggled)
        top.addWidget(self.auto_detect_chk)

        self.auto_chk = QCheckBox("自动翻译")
        self.auto_chk.setChecked(bool(self._cfg.get("auto_translate", False)))
        self.auto_chk.setToolTip("开启后输入停顿约 0.6 秒自动触发翻译（适合查词与短句）")
        self.auto_chk.toggled.connect(self._on_auto_translate_toggled)
        top.addWidget(self.auto_chk)

        self.pin_btn = QPushButton("置顶")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setToolTip("固定窗口，浮在其他应用上方")
        self.pin_btn.toggled.connect(self._toggle_pin)
        top.addWidget(self.pin_btn)

        clear_btn = QPushButton("清空")
        clear_btn.clicked.connect(self._clear)
        top.addWidget(clear_btn)

        self.btn = QPushButton("翻 译")
        self.btn.setObjectName("primaryBtn")
        self.btn.setMinimumWidth(86)
        self.btn.setEnabled(False)
        self.btn.setToolTip("开始翻译（Ctrl+Enter）")
        self.btn.clicked.connect(self._on_btn)
        top.addWidget(self.btn)
        v.addWidget(bar)

        # 原文 / 译文双栏（可拖拽调宽）
        splitter = QSplitter(Qt.Horizontal)

        src_pane = QWidget()
        src_v = QVBoxLayout(src_pane)
        src_v.setContentsMargins(0, 0, 6, 0)
        src_v.setSpacing(6)
        src_head_w = QWidget()
        src_head_w.setFixedHeight(30)
        src_head = QHBoxLayout(src_head_w)
        src_head.setContentsMargins(0, 0, 0, 0)
        src_head.setSpacing(8)
        src_title = QLabel("原文")
        src_title.setObjectName("paneTitle")
        src_head.addWidget(src_title)
        src_head.addStretch(1)
        self.src_stats = QLabel("0 字 · 0 行")
        self.src_stats.setObjectName("mutedHint")
        src_head.addWidget(self.src_stats)
        self.snip_btn = QPushButton("截图翻译")
        self.snip_btn.setObjectName("miniBtn")
        self.snip_btn.setToolTip("框选屏幕区域离线 OCR 并翻译（也支持随时按全局快捷键触发）")
        self.snip_btn.clicked.connect(lambda: self._start_snip(hide_main=True))
        src_head.addWidget(self.snip_btn)
        self.ocr_btn = QPushButton("图片 OCR")
        self.ocr_btn.setObjectName("miniBtn")
        self.ocr_btn.setToolTip("选择图片离线识别文字并翻译；也可直接在原文框 Ctrl+V 粘贴截图")
        self.ocr_btn.clicked.connect(self._pick_ocr_image)
        src_head.addWidget(self.ocr_btn)
        src_v.addWidget(src_head_w)

        self.ocr_preview = ImagePreviewStrip(closable=True)
        src_v.addWidget(self.ocr_preview)

        self.source = SourcePlainTextEdit()
        self.source.setPlaceholderText(
            "在此粘贴原文或直接 Ctrl+V 粘贴截图 / 拖入图片…（支持长文本切分与空行保留）"
        )
        self.source.textChanged.connect(self._update_src_stats)
        self.source.image_pasted.connect(self._start_ocr_qimage)
        self.source.image_file_dropped.connect(self._start_ocr_file)
        src_v.addWidget(self.source, 1)
        splitter.addWidget(src_pane)

        tgt_pane = QWidget()
        tgt_v = QVBoxLayout(tgt_pane)
        tgt_v.setContentsMargins(6, 0, 0, 0)
        tgt_v.setSpacing(6)
        tgt_head_w = QWidget()
        tgt_head_w.setFixedHeight(30)
        tgt_head = QHBoxLayout(tgt_head_w)
        tgt_head.setContentsMargins(0, 0, 0, 0)
        tgt_head.setSpacing(8)
        tgt_title = QLabel("译文")
        tgt_title.setObjectName("paneTitle")
        tgt_head.addWidget(tgt_title)
        tgt_head.addStretch(1)
        self.tgt_stats = QLabel("0 字 · 0 行")
        self.tgt_stats.setObjectName("mutedHint")
        tgt_head.addWidget(self.tgt_stats)
        self.back_trans_btn = QPushButton("回译核对")
        self.back_trans_btn.setObjectName("miniBtn")
        self.back_trans_btn.setEnabled(False)
        self.back_trans_btn.setToolTip("将当前译文填入原文框并互换语言方向自动回译，快速核对语义准确度")
        self.back_trans_btn.clicked.connect(self._back_translate)
        tgt_head.addWidget(self.back_trans_btn)

        self.copy_btn = QPushButton("复制译文")
        self.copy_btn.setObjectName("miniBtn")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy_target)
        tgt_head.addWidget(self.copy_btn)
        tgt_v.addWidget(tgt_head_w)

        self.target = QPlainTextEdit()
        self.target.setReadOnly(True)
        self.target.setPlaceholderText("译文将流式显示在这里")
        self.target.textChanged.connect(self._update_tgt_stats)
        tgt_v.addWidget(self.target, 1)
        splitter.addWidget(tgt_pane)

        splitter.setSizes([440, 440])
        v.addWidget(splitter, 1)
        return page

    # ---- 导航与快捷键 ----

    def _on_nav(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        if idx == 2:
            self.history_view.refresh()  # 进入记录页时刷新列表
        elif idx == 3:
            if self.current_pair is not None:
                self.glossary_page.set_pair(self.current_pair)
            self.glossary_page.refresh()
        elif idx == 4:
            self.settings_page.refresh_models()

    # ---- 系统托盘、全局热键与设置应用 ----

    def _init_tray(self) -> None:
        if (
            os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
            or not QSystemTrayIcon.isSystemTrayAvailable()
        ):
            return
        icon = QIcon(str(APP_ICON_PATH)) if APP_ICON_PATH.exists() else self.windowIcon()
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("LocaTrans - 本地离线翻译")

        menu = QMenu(self)
        act_show = menu.addAction("显示主窗口")
        act_show.triggered.connect(self._bring_to_front)
        self._tray_clip_action = menu.addAction("翻译剪贴板内容")
        self._tray_clip_action.triggered.connect(self._translate_clipboard)
        self._tray_snip_action = menu.addAction("截图框选翻译")
        self._tray_snip_action.triggered.connect(lambda: self._start_snip(hide_main=False))
        self._tray_pin_action = menu.addAction("窗口置顶")
        self._tray_pin_action.setCheckable(True)
        self._tray_pin_action.toggled.connect(self.pin_btn.setChecked)
        menu.addSeparator()
        act_restart = menu.addAction("重启 LocaTrans")
        act_restart.triggered.connect(self._restart_app)
        act_quit = menu.addAction("退出 LocaTrans")
        act_quit.triggered.connect(self._quit_app)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._bring_to_front()

    def _bring_to_front(self) -> None:
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        theme.set_windows_titlebar_dark(self, self.current_theme == "dark")

    def _toggle_window_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
            if self._tray is not None:
                self.hide()
            else:
                self.showMinimized()
        else:
            self._bring_to_front()
            self.source.setFocus()

    def _translate_clipboard(self) -> None:
        self._bring_to_front()
        self.nav_buttons["翻译"].setChecked(True)
        self.stack.setCurrentIndex(0)
        cb = QApplication.clipboard()
        clip = cb.text()
        if clip and clip.strip():
            self.source.setPlainText(clip)
            if self.translator is None or self._is_busy():
                self.statusBar().showMessage("引擎忙碌或加载中，已将剪贴板内容填入原文框", 3500)
                return
            self._start_translate()
            return
        mime = cb.mimeData()
        if mime is not None and mime.hasImage():
            qimg = cb.image()
            if not qimg.isNull():
                self._start_ocr_qimage(qimg)
                return
        self.statusBar().showMessage("剪贴板为空，请先复制文本或截图", 3000)

    # ---- 图片 OCR（选图 / Ctrl+V 粘贴截图 / 拖图 / 剪贴板快翻） ----

    def _pick_ocr_image(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(ocr.IMAGE_EXTS))
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要 OCR 识别的图片", "", f"图片文件 ({exts})"
        )
        if path:
            self._start_ocr_file(Path(path))

    def _start_ocr_file(self, path: Path) -> None:
        if self.ocr_worker is not None:
            self.statusBar().showMessage("正在进行图片识别，请稍候…", 2500)
            return
        pm = _load_pixmap_safe(path)
        if not pm.isNull():
            self.ocr_preview.set_image(pm, path.name)
        self.ocr_btn.setEnabled(False)
        self.statusBar().showMessage(f"正在离线 OCR 识别：{path.name}…")
        self.ocr_worker = OcrWorker(image_path=path)
        self.ocr_worker.ok.connect(self._on_ocr_ok)
        self.ocr_worker.fail.connect(self._on_ocr_fail)
        self.ocr_worker.finished.connect(self._on_ocr_finished)
        self.ocr_worker.start()

    def _start_ocr_qimage(self, qimg: QImage, title: str = "剪贴板截图") -> None:
        if self.ocr_worker is not None:
            self.statusBar().showMessage("正在进行图片识别，请稍候…", 2500)
            return
        png_bytes = ocr.qimage_to_png_bytes(qimg)
        if not png_bytes:
            self.statusBar().showMessage("读取图片失败", 3000)
            return
        self.ocr_preview.set_image(QPixmap.fromImage(qimg), title)
        self.ocr_btn.setEnabled(False)
        self.statusBar().showMessage(f"正在离线 OCR 识别{title}…")
        self.ocr_worker = OcrWorker(image_bytes=png_bytes)
        self.ocr_worker.ok.connect(self._on_ocr_ok)
        self.ocr_worker.fail.connect(self._on_ocr_fail)
        self.ocr_worker.finished.connect(self._on_ocr_finished)
        self.ocr_worker.start()

    # ---- 全局屏幕框选截图翻译 ----

    def _start_snip(self, *, hide_main: bool = False) -> None:
        """启动全屏高 DPI 框选截图：支持从全局热键、托盘或主窗口按钮触发。"""
        if self._snip_overlay is not None:
            return
        self._close_snip_popup()
        if hide_main and self.isVisible() and not self.isMinimized():
            self._snip_hid_main = True
            self.hide()
            QTimer.singleShot(180, self._launch_snip_overlay)
        else:
            self._snip_hid_main = False
            self._launch_snip_overlay()

    def _launch_snip_overlay(
        self,
        *,
        override_pixmap: QPixmap | None = None,
        override_geometry: QRect | None = None,
    ) -> None:
        if self._snip_overlay is not None:
            return
        overlay = snipper.ScreenSnipperOverlay(
            override_pixmap=override_pixmap,
            override_geometry=override_geometry,
        )
        overlay.captured.connect(self._on_snip_captured)
        overlay.cancelled.connect(self._on_snip_cancelled)
        overlay.destroyed.connect(lambda: setattr(self, "_snip_overlay", None))
        self._snip_overlay = overlay
        overlay.start()

    def _on_snip_cancelled(self) -> None:
        self._snip_overlay = None
        if self._snip_hid_main:
            self._snip_hid_main = False
            self._bring_to_front()

    def _retire_snip_worker(self) -> None:
        w = self._snip_worker
        if w is None:
            return
        self._snip_worker = None
        w.cancel()
        if w.isRunning():
            self._retired_snip_workers.append(w)
            w.finished.connect(
                lambda worker=w: self._retired_snip_workers.remove(worker)
                if worker in self._retired_snip_workers
                else None
            )

    def _close_snip_popup(self) -> None:
        self._retire_snip_worker()
        if self._snip_popup is not None:
            pop = self._snip_popup
            self._snip_popup = None
            try:
                pop.close()
                pop.deleteLater()
            except Exception:
                pass

    def _on_snip_captured(self, qimg: QImage, global_rect: QRect) -> None:
        self._snip_overlay = None
        hid_main = self._snip_hid_main
        self._snip_hid_main = False
        if bool(self._cfg.get("snip_copy_image", True)) and not qimg.isNull():
            QApplication.clipboard().setImage(qimg)
        mode = str(self._cfg.get("snip_mode", "popup"))

        if mode == "main":
            self._bring_to_front()
            self.nav_buttons["翻译"].setChecked(True)
            self.stack.setCurrentIndex(0)
            self._start_ocr_qimage(qimg, title="截屏区域")
            return

        # 默认 popup 模式：选区旁弹出轻量浮窗，不强行打断当前窗口
        if hid_main:
            # 从主窗按钮点出来的：让主窗悄然留在背后，用户关掉浮窗还能回主窗
            self.showNormal()
        self._show_snip_popup(qimg, global_rect)

    def _show_snip_popup(self, qimg: QImage, anchor_rect: QRect) -> None:
        self._close_snip_popup()
        png_bytes = ocr.qimage_to_png_bytes(qimg)
        popup = snipper.SnipResultPopup(qimg, self.current_pair, anchor_rect)
        popup.open_in_main_requested.connect(self._open_snip_in_main)
        popup.resnip_requested.connect(
            lambda: QTimer.singleShot(120, lambda: self._start_snip(hide_main=False))
        )
        popup.destroyed.connect(lambda: self._on_snip_popup_destroyed(popup))
        self._snip_popup = popup
        popup.show()
        popup.raise_()
        popup.activateWindow()

        if not png_bytes:
            popup.on_fail("截取区域图像编码失败")
            return

        applier = None
        if self.current_pair is not None and glossary.is_global_enabled():
            applier = glossary.build_applier(_glossary_pair_key(self.current_pair))

        worker = snipper.SnipTranslateWorker(
            png_bytes,
            self.translator,
            glossary_applier=applier,
            auto_detect=self._is_auto_detect_enabled(),
            glossary_enabled=glossary.is_global_enabled(),
        )
        worker.ocr_done.connect(
            lambda lines, dt, p=popup: p.on_ocr_done(lines, dt)
            if self._snip_popup is p
            else None
        )
        worker.pair_switched.connect(
            lambda pair, tr, p=popup: self._on_snip_pair_switched(p, pair, tr)
        )
        worker.chunk.connect(
            lambda blk, p=popup: p.on_chunk(blk) if self._snip_popup is p else None
        )
        worker.finished_ok.connect(
            lambda s, t, dt, fl, p=popup: self._on_snip_worker_ok(p, s, t, dt, fl)
        )
        worker.fail.connect(
            lambda msg, p=popup: p.on_fail(msg) if self._snip_popup is p else None
        )
        worker.finished.connect(
            lambda w=worker: setattr(self, "_snip_worker", None)
            if self._snip_worker is w
            else None
        )
        self._snip_worker = worker
        worker.start()

    def _on_snip_pair_switched(
        self,
        popup: snipper.SnipResultPopup,
        pair: tuple[str, str],
        translator: Translator,
    ) -> None:
        self.translators[pair] = translator
        if self._snip_popup is popup:
            popup.on_pair_switched(pair)
        if not self._is_busy() and pair != self.current_pair:
            self._apply_pair(pair, run_pending=False)

    def _on_snip_worker_ok(
        self,
        popup: snipper.SnipResultPopup,
        src: str,
        tgt: str,
        elapsed: float,
        failed: int,
    ) -> None:
        if self._snip_popup is popup:
            popup.on_done(src, tgt, elapsed, failed)
        if self.stack.currentIndex() == 2 and tgt.strip():
            self.history_view.refresh()

    def _on_snip_popup_destroyed(self, popup: snipper.SnipResultPopup) -> None:
        if self._snip_popup is popup:
            self._snip_popup = None
            self._retire_snip_worker()

    def _open_snip_in_main(self, qimg: QImage, src_text: str, tgt_text: str) -> None:
        """从截图浮窗一键送入主窗口：带原图预览、已识别原文和译文，零重复耗时。"""
        self._bring_to_front()
        self.nav_buttons["翻译"].setChecked(True)
        self.stack.setCurrentIndex(0)
        if not qimg.isNull():
            self.ocr_preview.set_image(QPixmap.fromImage(qimg), "截屏区域")
        if src_text.strip():
            self._auto_timer.stop()
            self.source.setPlainText(src_text)
            if tgt_text.strip():
                self.target.setPlainText(tgt_text)
                self.copy_btn.setEnabled(True)
                self.back_trans_btn.setEnabled(True)
                if self.current_pair is not None:
                    self._last_translated_key = (self.current_pair, src_text.strip())
                self.statusBar().showMessage("已将截图原图与译文送入主窗口", 3000)
            elif self.translator is not None and not self._is_busy():
                self._start_translate()
        elif not qimg.isNull():
            self._start_ocr_qimage(qimg, title="截屏区域")

    def _on_ocr_ok(self, lines: list[str], elapsed: float) -> None:
        if not lines:
            self.statusBar().showMessage(f"未在图片中识别到文字（用时 {elapsed:.2f} 秒）", 4000)
            return
        self.source.setPlainText("\n".join(lines))
        if self.translator is not None and not self._is_busy():
            self.statusBar().showMessage(
                f"OCR 完成（识别 {len(lines)} 行，{elapsed:.2f} 秒），正在自动翻译…"
            )
            self._start_translate()
        else:
            self.statusBar().showMessage(
                f"OCR 完成（识别 {len(lines)} 行，{elapsed:.2f} 秒），已填入原文框", 4000
            )

    def _on_ocr_fail(self, msg: str) -> None:
        self.statusBar().showMessage(f"OCR 识别失败: {msg}", 5000)

    def _on_ocr_finished(self) -> None:
        self.ocr_worker = None
        self.ocr_btn.setEnabled(True)

    def _on_global_hotkey(self, action: str) -> None:
        if action == "show":
            self._toggle_window_visibility()
        elif action == "clipboard":
            self._translate_clipboard()
        elif action == "snip":
            self._start_snip(hide_main=False)

    def _apply_settings(
        self, cfg: dict, *, save: bool = True, announce: bool = True
    ) -> None:
        self._cfg.update(cfg)
        if save:
            settings.save(self._cfg)
        settings.apply_hf_endpoint(self._cfg.get("hf_endpoint"))

        self._hotkeys.unregister_all()
        hk_on = bool(self._cfg.get("hotkey_enabled", True))
        show_seq = str(self._cfg.get("hotkey_show", "")).strip()
        clip_seq = str(self._cfg.get("hotkey_clipboard", "")).strip()
        snip_seq = str(self._cfg.get("hotkey_snip", "")).strip()

        if hk_on:
            seen: dict[tuple[int, int], str] = {}

            def _reg_one(name: str, label: str, seq: str) -> tuple[bool, str]:
                p = hotkeys.parse_hotkey(seq)
                if p is not None and p in seen:
                    return False, f"「{seq}」与{seen[p]}热键重复，请区分设置"
                ok, msg = self._hotkeys.register(name, seq)
                if ok and p is not None:
                    seen[p] = label
                return ok, msg

            ok1, msg1 = _reg_one("show", "唤出", show_seq)
            ok2, msg2 = _reg_one("clipboard", "剪贴板快翻", clip_seq)
            ok3, msg3 = _reg_one("snip", "截图翻译", snip_seq)
            show_st = f"✓ {msg1}" if ok1 else f"⚠ {msg1}"
            clip_st = f"✓ {msg2}" if ok2 else f"⚠ {msg2}"
            snip_st = f"✓ {msg3}" if ok3 else f"⚠ {msg3}"
        else:
            ok1 = ok2 = ok3 = True
            show_st = clip_st = snip_st = "已关闭"

        self.settings_page.set_hotkey_statuses(show_st, clip_st, snip_st)
        self._update_sidebar_foot(hk_on, show_seq, clip_seq, snip_seq)
        if self._tray is not None:
            if hasattr(self, "_tray_clip_action"):
                hint = f"（{clip_seq}）" if (hk_on and clip_seq) else ""
                self._tray_clip_action.setText(f"翻译剪贴板内容{hint}")
            if self._tray_snip_action is not None:
                hint = f"（{snip_seq}）" if (hk_on and snip_seq) else ""
                self._tray_snip_action.setText(f"截图框选翻译{hint}")

        if announce:
            if hk_on and (not ok1 or not ok2 or not ok3):
                self.statusBar().showMessage("设置已保存，但部分热键冲突（可点「自动分配可用键」）", 5000)
            else:
                self.statusBar().showMessage("设置已保存并生效", 3000)

    def _auto_pick_hotkeys(self) -> None:
        """为冲突或未设置的热键自动探测当前系统空闲组合并立即保存生效。"""
        cfg = self.settings_page._collect_cfg()
        cfg["hotkey_enabled"] = True
        self._hotkeys.unregister_all()

        used: set[tuple[int, int]] = set()

        def _pick(cur: str, candidates: list[str]) -> str:
            p_cur = hotkeys.parse_hotkey(cur)
            if cur and p_cur not in used and self._hotkeys.is_available(cur):
                picked = cur
            else:
                picked = self._hotkeys.find_available(candidates, exclude=used) or cur
            p = hotkeys.parse_hotkey(picked)
            if p is not None:
                used.add(p)
            return picked

        cfg["hotkey_show"] = _pick(
            str(cfg.get("hotkey_show", "")).strip(), hotkeys.SHOW_CANDIDATES
        )
        cfg["hotkey_clipboard"] = _pick(
            str(cfg.get("hotkey_clipboard", "")).strip(), hotkeys.CLIPBOARD_CANDIDATES
        )
        cfg["hotkey_snip"] = _pick(
            str(cfg.get("hotkey_snip", "")).strip(), hotkeys.SNIP_CANDIDATES
        )
        self.settings_page.load_from_dict(cfg)
        self._apply_settings(cfg, save=True, announce=True)

    def _update_sidebar_foot(
        self, hk_on: bool, show_seq: str, clip_seq: str, snip_seq: str = ""
    ) -> None:
        lines = ["Ctrl+Enter 翻译 · Esc 停止"]
        if hk_on:
            parts = []
            if show_seq:
                parts.append(f"{show_seq} 唤出")
            if clip_seq:
                parts.append(f"{clip_seq} 快翻")
            if parts:
                lines.append(" · ".join(parts))
            if snip_seq:
                lines.append(f"{snip_seq} 截图翻译")
        self.side_foot.setText("\n".join(lines))

    def _delete_local_model(self, model_name: str) -> None:
        if self._is_busy():
            QMessageBox.warning(self, "无法删除", "翻译或模型加载进行中，请稍后再删除。")
            return
        if self.translator is not None and self.translator.model_name == model_name:
            QMessageBox.warning(
                self,
                "模型正在使用中",
                f"当前引擎正在使用「{model_name}」，请先切换到其他语言对后再删除。",
            )
            return
        if (
            model_name == "nllb-tokenizer"
            and self.translator is not None
            and self.translator.family == "nllb"
        ):
            QMessageBox.warning(
                self,
                "分词器正在使用中",
                "当前 NLLB 引擎正在使用该分词器，请先切换到中↔英后再删除。",
            )
            return
        try:
            evict_model_cache(model_name)
            for pair in [
                p for p, tr in list(self.translators.items())
                if tr.model_name == model_name
                or (model_name == "nllb-tokenizer" and tr.family == "nllb")
            ]:
                self.translators.pop(pair, None)
            model_manager.delete_model(model_name)
            self._refresh_pair_combo_labels()
            self.statusBar().showMessage(f"已删除本地模型：{model_name}", 3500)
        except Exception as exc:
            QMessageBox.warning(self, "删除失败", str(exc))

    def _restart_app(self) -> None:
        """优雅释放单实例锁与热键后，拉起新进程并退出当前实例。"""
        if self._is_busy():
            ans = QMessageBox.question(
                self,
                "正在执行任务",
                "当前有翻译或模型加载任务正在进行，确定要立即退出并重启吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
        self._save_window_geometry()
        self._hotkeys.shutdown()
        if self._tray is not None:
            self._tray.hide()
        if self._instance_server is not None:
            self._instance_server.close()
            self._instance_server = None
        QLocalServer.removeServer(SINGLE_INSTANCE_NAME)

        if is_frozen():
            cmd = [sys.executable]
        else:
            exe_launcher = ROOT / "LocaTrans.exe"
            cmd = (
                [str(exe_launcher)]
                if exe_launcher.exists()
                else [sys.executable, str(Path(__file__).resolve())]
            )
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        subprocess.Popen(cmd, cwd=str(ROOT), creationflags=flags)
        self._quit_app()

    def _quit_app(self) -> None:
        self._close_snip_popup()
        if self._snip_overlay is not None:
            try:
                self._snip_overlay.close()
            except Exception:
                pass
            self._snip_overlay = None
        self._force_quit = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _on_glossary_toggled(self, on: bool) -> None:
        glossary.set_global_enabled(on)
        self._refresh_glossary_indicators()

    def _refresh_glossary_indicators(self) -> None:
        enabled = glossary.is_global_enabled()
        cnt = glossary.count_active(_glossary_pair_key(self.current_pair)) if self.current_pair else 0
        suffix = f" ({cnt})" if cnt > 0 else ""

        self.glossary_chk.blockSignals(True)
        self.glossary_chk.setChecked(enabled)
        self.glossary_chk.setText(f"术语表{suffix}")
        self.glossary_chk.blockSignals(False)

        if hasattr(self, "file_page"):
            self.file_page.glossary_chk.blockSignals(True)
            self.file_page.glossary_chk.setChecked(enabled)
            self.file_page.glossary_chk.setText(f"启用术语表{suffix}")
            self.file_page.glossary_chk.blockSignals(False)

        if hasattr(self, "glossary_page"):
            self.glossary_page.sync_global_enabled(enabled)

    def _on_shortcut_translate(self) -> None:
        if self.stack.currentIndex() == 0 and self.worker is None:
            self._start_translate()

    def _on_shortcut_stop(self) -> None:
        if self.stack.currentIndex() == 0 and self.worker is not None:
            self._on_btn()
        elif self.stack.currentIndex() == 1 and self.file_page.worker is not None:
            self.file_page._toggle()

    def _load_from_history(self, text: str) -> None:
        """从记录页回填到翻译页，并自动跳回翻译界面。"""
        self.source.setPlainText(text)
        self.nav_buttons["翻译"].setChecked(True)
        self.stack.setCurrentIndex(0)
        self.statusBar().showMessage("已载入到翻译页", 3000)

    def _update_src_stats(self) -> None:
        text = self.source.toPlainText()
        self.src_stats.setText(_format_text_stats(text))
        if hasattr(self, "auto_chk") and self.auto_chk.isChecked():
            if text.strip():
                self._auto_timer.start()
            else:
                self._auto_timer.stop()

    def _is_auto_detect_enabled(self) -> bool:
        if hasattr(self, "auto_detect_chk"):
            return self.auto_detect_chk.isChecked()
        return bool(self._cfg.get("auto_detect_lang", True))

    def _on_auto_detect_toggled(self, on: bool) -> None:
        enabled = bool(on)
        self._cfg["auto_detect_lang"] = enabled
        settings.save({"auto_detect_lang": enabled})
        for chk in (
            getattr(self, "auto_detect_chk", None),
            getattr(getattr(self, "file_page", None), "auto_detect_chk", None),
        ):
            if chk is not None and chk.isChecked() != enabled:
                chk.blockSignals(True)
                chk.setChecked(enabled)
                chk.blockSignals(False)
        self.statusBar().showMessage(
            "已开启自动识别语言并切换引擎" if enabled else "已关闭自动切换引擎",
            2500,
        )

    def _on_auto_translate_toggled(self, on: bool) -> None:
        self._cfg["auto_translate"] = bool(on)
        settings.save({"auto_translate": bool(on)})
        if not on:
            self._auto_timer.stop()
        elif self.source.toPlainText().strip():
            self._auto_timer.start()

    def _on_auto_translate_timeout(self) -> None:
        if (
            not self.auto_chk.isChecked()
            or self.stack.currentIndex() != 0
            or self.translator is None
            or self._is_busy()
        ):
            return
        text = self.source.toPlainText()
        if not text.strip():
            return
        cur_key = (self.current_pair, text)
        if cur_key == self._last_translated_key:
            return
        self._start_translate()

    def _update_tgt_stats(self) -> None:
        text = self.target.toPlainText()
        self.tgt_stats.setText(_format_text_stats(text))
        has_text = bool(text.strip())
        self.copy_btn.setEnabled(has_text)
        can_back = (
            has_text
            and not self._is_busy()
            and self.current_pair is not None
            and (self.current_pair[1], self.current_pair[0]) in MODEL_CATALOG
        )
        self.back_trans_btn.setEnabled(can_back)

    def _back_translate(self) -> None:
        """一键回译核对：把译文放入原文框，互换方向并自动翻译。"""
        text = self.target.toPlainText().strip()
        if not text or self._is_busy() or self.current_pair is None:
            return
        rev = (self.current_pair[1], self.current_pair[0])
        if rev not in MODEL_CATALOG:
            return
        self._auto_timer.stop()
        self.source.setPlainText(text)
        self.target.setPlainText("")
        self._pending_auto_translate = True
        self._request_pair_change(rev)

    def _copy_target(self) -> None:
        text = self.target.toPlainText()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.copy_btn.setText("已复制 ✓")
        self.statusBar().showMessage("已复制译文到剪贴板", 2500)
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("复制译文"))

    # ---- 语言对管理（主翻译页 & 文件翻译页双向同步） ----

    def _all_pair_combos(self) -> tuple[QComboBox, ...]:
        if hasattr(self, "file_page"):
            return (self.pair_combo, self.file_page.pair_combo)
        return (self.pair_combo,)

    def _all_swap_btns(self) -> tuple[QPushButton, ...]:
        if hasattr(self, "file_page"):
            return (self.swap_btn, self.file_page.swap_btn)
        return (self.swap_btn,)

    def _all_engine_labels(self) -> tuple[QLabel, ...]:
        if hasattr(self, "file_page"):
            return (self.engine_label, self.file_page.engine_label)
        return (self.engine_label,)

    def _is_busy(self) -> bool:
        file_busy = hasattr(self, "file_page") and self.file_page.worker is not None
        return (
            self.worker is not None
            or self.pair_worker is not None
            or file_busy
        )

    def _set_pair_controls_enabled(self, enabled: bool) -> None:
        for cb in self._all_pair_combos():
            cb.setEnabled(enabled)
        can_swap = (
            enabled
            and self.current_pair is not None
            and (self.current_pair[1], self.current_pair[0]) in MODEL_CATALOG
        )
        for btn in self._all_swap_btns():
            btn.setEnabled(can_swap)

    def _sync_pair_combos_selection(self, pair: tuple[str, str] | None) -> None:
        if pair is None:
            return
        key = _pair_key(pair)
        for cb in self._all_pair_combos():
            idx = cb.findData(key)
            if idx >= 0 and cb.currentIndex() != idx:
                cb.blockSignals(True)
                cb.setCurrentIndex(idx)
                cb.blockSignals(False)

    def _refresh_pair_combo_labels(self) -> None:
        for cb in self._all_pair_combos():
            for i in range(cb.count()):
                p = _key_pair(cb.itemData(i))
                suffix = "" if Translator.is_downloaded(*p) else "（未下载）"
                cb.setItemText(i, MODEL_CATALOG[p]["label"] + suffix)

    def _on_file_busy_changed(self, busy: bool) -> None:
        self._set_pair_controls_enabled(not busy and self.worker is None and self.pair_worker is None)
        self.btn.setEnabled(not busy and self.translator is not None and self.pair_worker is None)

    def _swap_pair(self) -> None:
        if self._is_busy() or self.current_pair is None:
            return
        rev = (self.current_pair[1], self.current_pair[0])
        if rev not in MODEL_CATALOG:
            return
        self._request_pair_change(rev)

    def _switch_pair(self, pair: tuple[str, str]) -> None:
        self._sync_pair_combos_selection(pair)
        if pair in self.translators:  # 已缓存，直接切换
            self._apply_pair(pair)
            return
        cat = MODEL_CATALOG[pair]
        need_download = not Translator.is_downloaded(*pair)
        self.btn.setEnabled(False)
        if hasattr(self, "file_page"):
            self.file_page.start_btn.setEnabled(False)
        self._set_pair_controls_enabled(False)
        for lbl in self._all_engine_labels():
            lbl.setText("模型下载中…" if need_download else "引擎加载中…")
        if need_download:
            size_mb = cat.get("size_mb", 150)
            self.statusBar().showMessage(
                f"正在下载「{cat['label']}」模型（约 {size_mb} MB，仅首次）…"
            )
            self._poll.start()
        else:
            self.statusBar().showMessage(f"正在加载「{cat['label']}」引擎…")
        self.pair_worker = PairWorker(pair)
        self.pair_worker.ok.connect(self._on_pair_ok)
        self.pair_worker.fail.connect(self._on_pair_fail)
        self.pair_worker.start()

    def _on_pair_ok(self, pair: tuple[str, str], translator: Translator) -> None:
        self._poll.stop()
        self.pair_worker = None
        self.translators[pair] = translator
        # 刷新全部语言对的后缀：一次 NLLB 下载会解锁共享该权重的所有语言对
        self._refresh_pair_combo_labels()
        self._apply_pair(pair)

    def _on_pair_fail(self, msg: str) -> None:
        self._poll.stop()
        self.pair_worker = None
        self._sync_pair_combos_selection(self.current_pair)
        self._set_pair_controls_enabled(True)
        if self.translator is not None:
            self._apply_pair(self.current_pair)
        self.statusBar().showMessage(f"语言对加载失败: {msg}")

    def _apply_pair(self, pair: tuple[str, str], *, run_pending: bool = True) -> None:
        self.current_pair = pair
        self.translator = self.translators[pair]
        self._sync_pair_combos_selection(pair)
        desc = (
            "NLLB-200 · 离线"
            if self.translator.family == "nllb"
            else "Opus-MT · 离线"
        )
        full_desc = (
            "NLLB-200 · CPU/INT8 · 完全离线"
            if self.translator.family == "nllb"
            else "Opus-MT · CPU/INT8 · 完全离线"
        )
        for lbl in self._all_engine_labels():
            lbl.setText(desc)
            lbl.setToolTip(full_desc)
        idle = not self._is_busy()
        self._set_pair_controls_enabled(idle)
        self.btn.setEnabled(self.worker is None and (not hasattr(self, "file_page") or self.file_page.worker is None))
        if hasattr(self, "file_page"):
            self.file_page.start_btn.setEnabled(self.worker is None)
        self._refresh_glossary_indicators()
        self._update_tgt_stats()
        pair_key = _pair_key(pair)
        if self._cfg.get("last_pair") != pair_key:
            self._cfg["last_pair"] = pair_key
            settings.save({"last_pair": pair_key})
        self.statusBar().showMessage(f"引擎就绪：{self.translator.label}", 4000)
        if run_pending and self._pending_auto_translate:
            self._pending_auto_translate = False
            if self.source.toPlainText().strip() and not self._is_busy():
                self._start_translate()

    def _on_pair_selected_from(self, combo: QComboBox) -> None:
        if self._is_busy():
            return
        key = combo.currentData()
        if key is None:
            return
        pair = _key_pair(key)
        self._request_pair_change(pair)

    def _request_pair_change(self, pair: tuple[str, str]) -> None:
        if pair == self.current_pair:
            self._sync_pair_combos_selection(pair)
            return

        # 未下载的权重必须先经用户确认才下载
        if not Translator.is_downloaded(*pair):
            cat = MODEL_CATALOG[pair]
            size_mb = cat.get("size_mb", 150)
            dest = model_manager.MODELS_DIR / cat["model"]
            answer = QMessageBox.question(
                self,
                "下载模型",
                f"语言对「{cat['label']}」的翻译权重尚未下载。\n\n"
                f"模型来源: {cat['repo']}（HF 镜像，仅首次需要）\n"
                f"大小: 约 {size_mb} MB\n"
                f"保存位置: {dest}\n\n"
                f"是否现在下载？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,  # 默认焦点在“否”，防止误触
            )
            if answer != QMessageBox.Yes:
                self._pending_auto_translate = False
                self._sync_pair_combos_selection(self.current_pair)
                self.statusBar().showMessage("已取消下载", 3000)
                return

        self._switch_pair(pair)

    def _poll_download(self) -> None:
        if self.pair_worker is None:
            self._poll.stop()
            return
        pair = self.pair_worker.pair
        cat = MODEL_CATALOG[pair]
        size = model_manager.downloaded_size(cat["model"])
        size_mb = cat.get("size_mb", 150)
        self.statusBar().showMessage(
            f"正在下载「{cat['label']}」模型… 已 {_mb(size)} / ~{size_mb} MB"
        )

    # ---- 置顶 ----

    def _toggle_pin(self, on: bool) -> None:
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.pin_btn.setText("已置顶" if on else "置顶")
        if self._tray_pin_action is not None and self._tray_pin_action.isChecked() != on:
            self._tray_pin_action.blockSignals(True)
            self._tray_pin_action.setChecked(on)
            self._tray_pin_action.blockSignals(False)
        self.show()
        theme.set_windows_titlebar_dark(self, self.current_theme == "dark")

    # ---- 文本翻译 ----

    def _on_btn(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.statusBar().showMessage("正在停止…")
        else:
            self._start_translate()

    def _start_translate(self) -> None:
        if self.translator is None or self._is_busy():
            return
        raw_text = self.source.toPlainText()
        sentences = split_lines(raw_text)
        if not sentences:
            return
        self._auto_timer.stop()

        # 自动识别源文语种并切换到本机已下载的对应引擎
        if self._is_auto_detect_enabled():
            target_pair = resolve_auto_pair(
                raw_text, self.current_pair, downloaded_only=True
            )
            if target_pair is not None and target_pair != self.current_pair:
                if target_pair in self.translators:
                    self._apply_pair(target_pair, run_pending=False)
                else:
                    self._pending_auto_translate = True
                    self._switch_pair(target_pair)
                    return

        self._last_translated_key = (self.current_pair, raw_text)
        self.btn.setText("停 止")
        _set_btn_danger(self.btn, True)
        self._set_pair_controls_enabled(False)
        if hasattr(self, "file_page"):
            self.file_page.start_btn.setEnabled(False)
        self.target.setPlainText("")
        self._t0 = time.perf_counter()
        self._timer.start()
        applier = glossary.build_applier(_glossary_pair_key(self.translator.pair))
        self.worker = TranslateWorker(
            self.translator, sentences, glossary_applier=applier
        )
        self.worker.chunk.connect(self._on_chunk)
        self.worker.finished_ok.connect(self._on_finished)
        self.worker.fail.connect(self._on_fail)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

    def _on_chunk(self, block: list[str], done: int, total: int) -> None:
        if block:
            self.target.appendPlainText("\n".join(block))

    def _tick(self) -> None:
        if self.worker is not None:
            elapsed = time.perf_counter() - self._t0
            self.statusBar().showMessage(
                f"翻译中（{self.translator.label}）… {elapsed:.1f} 秒"
            )

    def _on_finished(
        self, elapsed: float, done: int, total: int, cancelled: bool, failed: int
    ) -> None:
        self._timer.stop()
        if cancelled:
            status = "已中断"
        elif failed > 0:
            status = f"完成（{failed} 段失败，保留原文）"
        else:
            status = "完成"
        speed = f"{done / elapsed:.1f} 段/秒" if elapsed > 0 else ""
        self.statusBar().showMessage(
            f"{status}：{self.translator.label} · 译文 {done}/{total} 段"
            f" · 用时 {elapsed:.2f} 秒 · {speed}"
        )
        try:
            history.add(
                direction=self.translator.label,
                source=self.source.toPlainText(),
                target=self.target.toPlainText(),
                segments=done,
                elapsed=elapsed,
                status=status,
            )
        except Exception:
            pass  # 历史写入失败不影响主功能

    def _on_fail(self, msg: str) -> None:
        self._timer.stop()
        self.statusBar().showMessage(f"翻译出错: {msg}")

    def _on_worker_finished(self) -> None:
        self._timer.stop()
        self.btn.setText("翻 译")
        _set_btn_danger(self.btn, False)
        self.worker = None
        self._set_pair_controls_enabled(self.pair_worker is None)
        if hasattr(self, "file_page"):
            self.file_page.start_btn.setEnabled(self.pair_worker is None)
        self._update_tgt_stats()

    def _clear(self) -> None:
        self.source.setPlainText("")
        self.target.setPlainText("")
        self.ocr_preview.clear_image()
        self.statusBar().showMessage("已清空", 2000)

    def closeEvent(self, event) -> None:
        self._save_window_geometry()
        if (
            not self._force_quit
            and self._tray is not None
            and self._cfg.get("close_to_tray", True)
        ):
            event.ignore()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                hk = self._cfg.get("hotkey_show", "")
                hint = f"或按 {hk} " if (self._cfg.get("hotkey_enabled") and hk) else ""
                self._tray.showMessage(
                    "LocaTrans 已后台常驻",
                    f"点击托盘图标{hint}可随时唤出窗口；右键托盘图标可彻底退出。",
                    QSystemTrayIcon.Information,
                    3000,
                )
            return

        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(3000)
        if self.file_page.worker is not None:
            self.file_page.worker.cancel()
            self.file_page.worker.wait(10000)
        if self.pair_worker is not None:
            self.pair_worker.wait(3000)
        if self.ocr_worker is not None:
            self.ocr_worker.wait(5000)
        self._hotkeys.shutdown()
        if self._tray is not None:
            self._tray.hide()
        if self._instance_server is not None:
            self._instance_server.close()
            self._instance_server = None
        event.accept()
        app = QApplication.instance()
        if app is not None:
            app.quit()


def _notify_running_instance(server_name: str = SINGLE_INSTANCE_NAME) -> bool:
    """若已有实例在运行，发消息唤出其主窗口并返回 True；否则返回 False。"""
    sock = QLocalSocket()
    sock.connectToServer(server_name)
    if sock.waitForConnected(250):
        sock.write(b"SHOW\n")
        sock.flush()
        sock.waitForBytesWritten(250)
        sock.disconnectFromServer()
        return True
    return False


def _start_instance_server(
    on_wake, server_name: str = SINGLE_INSTANCE_NAME
) -> QLocalServer | None:
    """启动本地单实例 IPC 监听服务，收到新启动请求时回调 on_wake。"""
    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    if not server.listen(server_name):
        return None

    def _on_new_conn() -> None:
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is not None:
                conn.waitForReadyRead(100)
                conn.readAll()
                conn.disconnectFromServer()
                conn.deleteLater()
        on_wake()

    server.newConnection.connect(_on_new_conn)
    return server


def _set_windows_app_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                APP_USER_MODEL_ID
            )
        except Exception:
            pass


def _run_selftest() -> int:
    """打包后自检模式（--selftest）：验证内置资源、全部核心依赖与离屏窗口启动。"""
    import engine as _eng

    checks: list[str] = []
    assert APP_ICON_PATH.exists(), f"missing icon: {APP_ICON_PATH}"
    assert (resource_dir() / "icons" / "check.svg").exists(), "missing check.svg"
    checks.append(f"root={ROOT}")
    checks.append(f"icons={resource_dir() / 'icons'}")

    # 验证关键运行时依赖（含惰性导入与数据文件）
    import ctranslate2
    import cv2
    import doc_render
    import docx
    import openpyxl
    import PIL
    import pptx
    import pymupdf
    import pysbd
    from rapidocr_onnxruntime import RapidOCR
    import sentencepiece
    import snipper as _snip

    assert pysbd.Segmenter(language="en", clean=False).segment("Mr. Dorn left. Then she stayed.")
    assert len(glossary.list_presets()) >= 4
    _ = RapidOCR()  # 验证内置 ONNX 模型与字典打包完整
    # 实测瘦身后 PyMuPDF 红黑擦除回写与 OpenCV TELEA 修复均正常可用
    import numpy as _np
    _img_probe = _np.full((32, 32, 3), 240, dtype=_np.uint8)
    _mask_probe = _np.zeros((32, 32), dtype=_np.uint8)
    _mask_probe[8:24, 8:24] = 255
    _ = cv2.inpaint(_img_probe, _mask_probe, 3, cv2.INPAINT_TELEA)
    _pdf_probe = pymupdf.open()
    _pg = _pdf_probe.new_page(width=200, height=100)
    _pg.insert_text((20, 40), "Hello", fontsize=12)
    _pg.add_redact_annot(pymupdf.Rect(10, 20, 100, 60), fill=False)
    _pg.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_NONE,
        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
    )
    _pdf_probe.close()
    _ = (
        ctranslate2,
        doc_render,
        docx,
        openpyxl,
        PIL,
        pptx,
        sentencepiece,
        _snip,
    )
    checks.append("deps+pysbd+RapidOCR+sp+cv2_inpaint+pymupdf+snipper=OK")

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication([])
    app.setStyle("Fusion")
    win = MainWindow(autoload_pair=False)
    win.show()
    app.processEvents()
    # 如果旁边带了 en->zh 权重，顺手真翻一句验证 CTranslate2 + MarianTokenizer
    if _eng.Translator.is_downloaded("en", "zh"):
        tr = _eng.Translator.for_pair("en", "zh")
        out = tr.translate("The empire must pay its debts.")
        assert "债" in out, out
        checks.append(f"en->zh={out}")
    win._force_quit = True
    win.close()

    report = "SELFTEST OK | " + " | ".join(checks)
    (ROOT / "selftest_ok.txt").write_text(report + "\n", encoding="utf-8")
    return 0


def main() -> None:
    if "--selftest" in sys.argv:
        try:
            sys.exit(_run_selftest())
        except Exception as exc:
            import traceback

            (ROOT / "selftest_err.txt").write_text(
                traceback.format_exc() + f"\n{exc}\n", encoding="utf-8"
            )
            sys.exit(1)
    _set_windows_app_id()
    app = QApplication(sys.argv)
    if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
        if _notify_running_instance():
            sys.exit(0)
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    font = QFont("Microsoft YaHei UI", 10)
    app.setFont(font)
    if APP_ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(APP_ICON_PATH)))
    win = MainWindow()
    server = (
        _start_instance_server(win._bring_to_front)
        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
        else None
    )
    win._instance_server = server
    if server is not None:
        app.aboutToQuit.connect(server.close)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
