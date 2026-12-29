"""文件翻译页面：顶部语言方向栏 + 左侧文件队列 + 右侧译本预览。"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

import formats
import glossary
import ocr
from paths import app_root
from ui.helpers import (
    MAX_PREVIEW_CHARS,
    _glossary_pair_key,
    _populate_pair_combo,
    _set_btn_danger,
)
from ui.widgets import DropList, ImagePreviewStrip, _load_pixmap_safe
from ui.workers import FileWorker


class FileTranslatePage(QWidget):
    """文件翻译页：顶部语言方向栏 + 左侧文件队列 + 右侧译本预览。"""

    def __init__(
        self,
        get_translator,
        on_status,
        on_pair_selected,
        on_swap_pair,
        on_busy_changed,
        on_glossary_toggled,
        on_auto_detect_toggled=None,
        auto_detect_enabled: bool = True,
    ) -> None:
        super().__init__()
        self.setObjectName("pageRoot")
        self.get_translator = get_translator
        self.on_status = on_status
        self.on_pair_selected = on_pair_selected
        self.on_swap_pair = on_swap_pair
        self.on_busy_changed = on_busy_changed
        self.on_glossary_toggled = on_glossary_toggled
        self.on_auto_detect_toggled = on_auto_detect_toggled
        self.worker: FileWorker | None = None
        self._current_out: Path | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(12)

        # ---- 顶部语言方向栏（与文本翻译页双向同步） ----
        bar = QFrame()
        bar.setObjectName("topBar")
        top = QHBoxLayout(bar)
        top.setContentsMargins(12, 8, 12, 8)
        top.setSpacing(8)

        dir_lbl = QLabel("翻译方向")
        dir_lbl.setObjectName("paneTitle")
        top.addWidget(dir_lbl)

        self.pair_combo = QComboBox()
        self.pair_combo.setMinimumWidth(190)
        _populate_pair_combo(self.pair_combo)
        self.pair_combo.currentIndexChanged.connect(
            lambda _i: self.on_pair_selected(self.pair_combo)
        )
        top.addWidget(self.pair_combo)

        self.swap_btn = QPushButton("⇄")
        self.swap_btn.setObjectName("swapBtn")
        self.swap_btn.setToolTip("互换翻译方向")
        self.swap_btn.clicked.connect(self.on_swap_pair)
        top.addWidget(self.swap_btn)

        self.engine_label = QLabel("引擎加载中…")
        self.engine_label.setObjectName("engineBadge")
        top.addWidget(self.engine_label)
        top.addStretch(1)

        self.auto_detect_chk = QCheckBox("自动切换")
        self.auto_detect_chk.setChecked(bool(auto_detect_enabled))
        self.auto_detect_chk.setToolTip(
            "按每个文件的内容自动识别源语种，并切换到本机已下载的对应引擎"
        )
        if self.on_auto_detect_toggled is not None:
            self.auto_detect_chk.toggled.connect(self.on_auto_detect_toggled)
        top.addWidget(self.auto_detect_chk)

        self.start_btn = QPushButton("开始翻译")
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.setMinimumWidth(116)
        self.start_btn.setEnabled(False)
        self.start_btn.clicked.connect(self._toggle)
        top.addWidget(self.start_btn)
        outer.addWidget(bar)

        # ---- 主体分栏：左侧队列 | 右侧预览 ----
        splitter = QSplitter(Qt.Horizontal)

        # 左列：文件队列
        left_w = QWidget()
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 6, 0)
        left.setSpacing(8)

        q_head_w = QWidget()
        q_head_w.setFixedHeight(30)
        q_head = QHBoxLayout(q_head_w)
        q_head.setContentsMargins(0, 0, 0, 0)
        q_title = QLabel("文件队列")
        q_title.setObjectName("paneTitle")
        q_head.addWidget(q_title)
        q_head.addStretch(1)
        exts_hint = QLabel("支持文档 / 字幕 / 图片 · 可拖入文件或文件夹")
        exts_hint.setToolTip(
            "支持格式：" + "  ".join(sorted(formats.SUPPORTED_EXTS))
        )
        exts_hint.setObjectName("mutedHint")
        q_head.addWidget(exts_hint)
        left.addWidget(q_head_w)

        self.listw = DropList()
        self.listw.files_dropped.connect(self.add_files)
        self.listw.itemClicked.connect(self._preview_item)
        left.addWidget(self.listw, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        left.addWidget(self.progress)

        self.progress_label = QLabel("")
        self.progress_label.setObjectName("mutedHint")
        self.progress_label.hide()
        left.addWidget(self.progress_label)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.add_btn = QPushButton("添加文件")
        self.add_btn.clicked.connect(self._add_via_dialog)
        self.remove_btn = QPushButton("移除选中")
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("清空")
        self.clear_btn.clicked.connect(self._clear_list)
        for b in (self.add_btn, self.remove_btn, self.clear_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        left.addLayout(btns)

        opts = QHBoxLayout()
        opts.setSpacing(14)
        self.bilingual = QCheckBox("双语对照（原文+译文）")
        self.bilingual.setToolTip(
            "保留原文与译文对照：\n"
            "• PDF 生成左右并排双语对照 PDF\n"
            "• 图片生成原图与译图并排对比图\n"
            "• Word / Excel / PPT / 文本 / 字幕输出逐段对照"
        )
        opts.addWidget(self.bilingual)
        self.central_chk = QCheckBox("输出到 translations 文件夹")
        self.central_chk.setChecked(True)
        self.central_chk.setToolTip(
            "按来源文件夹分组集中管理译本；\n"
            "取消勾选则保存到原文件旁（字幕需与视频同目录时使用）"
        )
        opts.addWidget(self.central_chk)
        self.glossary_chk = QCheckBox("启用术语表")
        self.glossary_chk.setChecked(glossary.is_global_enabled())
        self.glossary_chk.setToolTip("按左侧「术语表」页面配置的专有名词锁定译文")
        self.glossary_chk.toggled.connect(self.on_glossary_toggled)
        opts.addWidget(self.glossary_chk)
        opts.addStretch(1)
        left.addLayout(opts)

        splitter.addWidget(left_w)

        # 右列：译本预览
        right_w = QWidget()
        right = QVBoxLayout(right_w)
        right.setContentsMargins(6, 0, 0, 0)
        right.setSpacing(8)

        head_w = QWidget()
        head_w.setFixedHeight(30)
        head = QHBoxLayout(head_w)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        p_title = QLabel("译本预览")
        p_title.setObjectName("paneTitle")
        head.addWidget(p_title)
        head.addStretch(1)
        self.copy_preview_btn = QPushButton("复制译文")
        self.copy_preview_btn.setObjectName("miniBtn")
        self.copy_preview_btn.setEnabled(False)
        self.copy_preview_btn.clicked.connect(self._copy_preview)
        self.open_file_btn = QPushButton("打开文件")
        self.open_file_btn.setObjectName("miniBtn")
        self.open_file_btn.setEnabled(False)
        self.open_file_btn.clicked.connect(self._open_file)
        self.open_folder_btn = QPushButton("打开文件夹")
        self.open_folder_btn.setObjectName("miniBtn")
        self.open_folder_btn.setEnabled(False)
        self.open_folder_btn.clicked.connect(self._open_folder)
        for b in (self.copy_preview_btn, self.open_file_btn, self.open_folder_btn):
            head.addWidget(b)
        right.addWidget(head_w)

        self.img_preview = ImagePreviewStrip(closable=False)
        right.addWidget(self.img_preview)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("翻译完成后点击左侧文件项，在此预览译本内容")
        right.addWidget(self.preview, 1)

        splitter.addWidget(right_w)
        splitter.setSizes([430, 430])
        outer.addWidget(splitter, 1)

    # ---- 文件列表 ----

    def add_files(self, paths: list[Path]) -> None:
        if self.worker is not None:
            self.on_status("翻译进行中，暂不可修改文件队列")
            return
        existing = {
            self.listw.item(i).data(Qt.UserRole) for i in range(self.listw.count())
        }
        added = 0
        for p in paths:
            key = str(p.resolve())
            if key in existing:
                continue
            item = QListWidgetItem(f"{p.name}   ({p.parent})")
            item.setData(Qt.UserRole, key)
            self.listw.addItem(item)
            existing.add(key)
            added += 1
        if added:
            self.on_status(f"已添加 {added} 个文件（共 {self.listw.count()} 个）")

    def _add_via_dialog(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(formats.SUPPORTED_EXTS))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择要翻译的文件", "", f"支持的文件 ({exts})"
        )
        self.add_files([Path(p) for p in paths])

    def _remove_selected(self) -> None:
        for item in self.listw.selectedItems():
            self.listw.takeItem(self.listw.row(item))

    def _clear_list(self) -> None:
        self.listw.clear()
        self._current_out = None
        self.img_preview.clear_image()
        self.preview.setPlainText("")
        for b in (self.copy_preview_btn, self.open_file_btn, self.open_folder_btn):
            b.setEnabled(False)

    # ---- 预览 ----

    def _preview_item(self, item: QListWidgetItem) -> None:
        src_raw = item.data(Qt.UserRole)
        src_p = Path(src_raw) if src_raw else None
        out_raw = item.data(Qt.UserRole + 1)
        out_p = Path(out_raw) if (out_raw and Path(out_raw).exists()) else None

        # 仅对图片文件展示缩略图预览条（优先译后成品图，未翻译时展示原图）；
        # PDF 不做首页光栅渲染，避免切换选中时卡顿且只能看单页
        visual_p = out_p if out_p is not None else src_p
        if visual_p is not None and visual_p.exists() and visual_p.suffix.lower() in ocr.IMAGE_EXTS:
            tag = "译图 · " if visual_p == out_p else ""
            self.img_preview.set_image(_load_pixmap_safe(visual_p), f"{tag}{visual_p.name}")
        else:
            self.img_preview.clear_image()

        if out_p is not None:
            self._current_out = out_p
            try:
                text = formats.preview_text(out_p, MAX_PREVIEW_CHARS)
            except Exception as exc:
                text = f"（无法预览该译本：{exc}；请点击上方「打开文件」查看）"
            self.preview.setPlainText(text)
            for b in (self.copy_preview_btn, self.open_file_btn, self.open_folder_btn):
                b.setEnabled(True)
        else:
            self._current_out = None
            self.preview.setPlainText("")
            for b in (self.copy_preview_btn, self.open_file_btn, self.open_folder_btn):
                b.setEnabled(False)

    def _copy_preview(self) -> None:
        if self._current_out is not None and self._current_out.exists():
            try:
                text = formats.preview_text(self._current_out, 5_000_000)
                QApplication.clipboard().setText(text)
                self.on_status("已复制译本内容到剪贴板")
            except Exception as exc:
                self.on_status(f"复制失败: {exc}")

    def _open_file(self) -> None:
        if self._current_out is not None and self._current_out.exists():
            os.startfile(str(self._current_out))

    def _open_folder(self) -> None:
        if self._current_out is not None:
            os.startfile(str(self._current_out.parent))

    # ---- 队列执行 ----

    def _set_queue_editable(self, editable: bool) -> None:
        for b in (
            self.add_btn,
            self.remove_btn,
            self.clear_btn,
            self.bilingual,
            self.central_chk,
            self.glossary_chk,
            self.auto_detect_chk,
        ):
            b.setEnabled(editable)

    def _toggle(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.on_status("正在停止，当前块完成后停止…")
            return
        translator = self.get_translator()
        if translator is None:
            self.on_status("引擎尚未就绪")
            return
        files = [
            Path(self.listw.item(i).data(Qt.UserRole))
            for i in range(self.listw.count())
        ]
        if not files:
            self.on_status("请先拖入或添加文件")
            return
        central_root = (
            app_root() / "translations" if self.central_chk.isChecked() else None
        )
        applier = (
            glossary.build_applier(_glossary_pair_key(translator.pair))
            if glossary.is_global_enabled()
            else None
        )
        self.worker = FileWorker(
            files,
            translator,
            self.bilingual.isChecked(),
            central_root,
            glossary_applier=applier,
            auto_detect=self.auto_detect_chk.isChecked(),
            glossary_enabled=glossary.is_global_enabled(),
        )
        self.worker.file_started.connect(self._on_file_started)
        self.worker.file_stage.connect(self._on_file_stage)
        self.worker.file_done.connect(self._on_file_done)
        self.worker.file_progress.connect(self._on_file_progress)
        self.worker.finished.connect(self._on_all_done)
        self.start_btn.setText("停 止")
        _set_btn_danger(self.start_btn, True)
        self._set_queue_editable(False)
        self.progress.setRange(0, 0)  # 准备中不确定进度条
        self.progress.show()
        self.progress_label.setText(f"准备翻译 {len(files)} 个文件（{translator.label}）…")
        self.progress_label.show()
        self.on_busy_changed(True)
        self.on_status(f"开始翻译 {len(files)} 个文件（{translator.label}）…")
        self.worker.start()

    def _on_file_started(self, path: str, idx: int, total_files: int) -> None:
        self._on_file_stage(path, f"解析中 {idx}/{total_files}")
        self.progress.setRange(0, 0)
        self.progress_label.setText(f"[{idx}/{total_files}] 正在读取 {Path(path).name}…")

    def _on_file_stage(self, path: str, stage_tag: str) -> None:
        for i in range(self.listw.count()):
            item = self.listw.item(i)
            if item.data(Qt.UserRole) == path:
                item.setText(f"{Path(path).name}   [{stage_tag}]")
                break

    def _on_file_progress(self, msg: str, done: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(min(done, total))
        else:
            self.progress.setRange(0, 0)  # 流动动画，明确提示后台正在写入/压缩字体
        self.progress_label.setText(msg)
        self.on_status(msg)

    def _on_file_done(self, path: str, status: str, out: str) -> None:
        target_item = None
        for i in range(self.listw.count()):
            item = self.listw.item(i)
            if item.data(Qt.UserRole) == path:
                suffix = f" → {Path(out).name}" if out else ""
                item.setText(f"{Path(path).name}   [{status}]{suffix}")
                if out:
                    item.setData(Qt.UserRole + 1, out)
                    item.setToolTip(f"输出路径: {out}")
                target_item = item
                break
        self.on_status(f"{Path(path).name}: {status}")
        if out and target_item is not None:  # 自动预览最新完成的译本
            self.listw.setCurrentItem(target_item)
            self._preview_item(target_item)

    def _on_all_done(self) -> None:
        self.worker = None
        self.start_btn.setText("开始翻译")
        _set_btn_danger(self.start_btn, False)
        self._set_queue_editable(True)
        self.progress.hide()
        self.progress_label.hide()
        self.on_busy_changed(False)
        self.on_status("文件队列处理完毕")
