"""设置与本地模型管理页：全局热键、截图偏好、系统托盘行为、HF 镜像与本地权重清理。"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListView,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from engine import MODEL_CATALOG
import model_manager
import settings


class SettingsPage(QWidget):
    """设置与本地模型管理页：全局热键、系统托盘行为、HF 镜像与本地权重清理。"""

    def __init__(
        self,
        on_apply_settings,
        on_auto_pick_hotkeys,
        on_delete_model,
        on_restart_app,
        on_quit_app,
        on_status,
    ) -> None:
        super().__init__()
        self.setObjectName("pageRoot")
        self.on_apply_settings = on_apply_settings
        self.on_auto_pick_hotkeys = on_auto_pick_hotkeys
        self.on_delete_model = on_delete_model
        self.on_restart_app = on_restart_app
        self.on_quit_app = on_quit_app
        self.on_status = on_status

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        content = QWidget()
        content.setObjectName("pageRoot")
        v = QVBoxLayout(content)
        v.setContentsMargins(16, 16, 16, 16)
        v.setSpacing(14)

        # ---- 卡片 1：全局热键与系统托盘 ----
        hk_card = QFrame()
        hk_card.setObjectName("topBar")
        hk_l = QVBoxLayout(hk_card)
        hk_l.setContentsMargins(16, 14, 16, 14)
        hk_l.setSpacing(10)

        hk_title = QLabel("全局热键与系统托盘")
        hk_title.setObjectName("paneTitle")
        hk_l.addWidget(hk_title)

        self.hk_enable_chk = QCheckBox("启用 Windows 全局热键（在任意软件中生效）")
        hk_l.addWidget(self.hk_enable_chk)

        # 唤出/隐藏热键
        row_show = QHBoxLayout()
        row_show.setSpacing(8)
        lbl_show = QLabel("唤出 / 隐藏主窗口")
        lbl_show.setFixedWidth(130)
        row_show.addWidget(lbl_show)
        self.hk_show_edit = QKeySequenceEdit()
        self.hk_show_edit.setMaximumSequenceLength(1)
        self.hk_show_edit.setFixedWidth(170)
        row_show.addWidget(self.hk_show_edit)
        clr_show = QPushButton("清空")
        clr_show.setObjectName("miniBtn")
        clr_show.clicked.connect(self.hk_show_edit.clear)
        row_show.addWidget(clr_show)
        self.hk_show_status = QLabel("")
        self.hk_show_status.setObjectName("mutedHint")
        row_show.addWidget(self.hk_show_status, 1)
        hk_l.addLayout(row_show)

        # 剪贴板快翻热键
        row_clip = QHBoxLayout()
        row_clip.setSpacing(8)
        lbl_clip = QLabel("翻译剪贴板内容")
        lbl_clip.setFixedWidth(130)
        row_clip.addWidget(lbl_clip)
        self.hk_clip_edit = QKeySequenceEdit()
        self.hk_clip_edit.setMaximumSequenceLength(1)
        self.hk_clip_edit.setFixedWidth(170)
        row_clip.addWidget(self.hk_clip_edit)
        clr_clip = QPushButton("清空")
        clr_clip.setObjectName("miniBtn")
        clr_clip.clicked.connect(self.hk_clip_edit.clear)
        row_clip.addWidget(clr_clip)
        self.hk_clip_status = QLabel("")
        self.hk_clip_status.setObjectName("mutedHint")
        row_clip.addWidget(self.hk_clip_status, 1)
        hk_l.addLayout(row_clip)

        # 截图框选翻译热键
        row_snip = QHBoxLayout()
        row_snip.setSpacing(8)
        lbl_snip = QLabel("截图框选翻译")
        lbl_snip.setFixedWidth(130)
        row_snip.addWidget(lbl_snip)
        self.hk_snip_edit = QKeySequenceEdit()
        self.hk_snip_edit.setMaximumSequenceLength(1)
        self.hk_snip_edit.setFixedWidth(170)
        row_snip.addWidget(self.hk_snip_edit)
        clr_snip = QPushButton("清空")
        clr_snip.setObjectName("miniBtn")
        clr_snip.clicked.connect(self.hk_snip_edit.clear)
        row_snip.addWidget(clr_snip)
        self.hk_snip_status = QLabel("")
        self.hk_snip_status.setObjectName("mutedHint")
        row_snip.addWidget(self.hk_snip_status, 1)
        hk_l.addLayout(row_snip)

        # 截图结果展示方式
        row_snip_mode = QHBoxLayout()
        row_snip_mode.setSpacing(8)
        lbl_snip_mode = QLabel("截图结果展示")
        lbl_snip_mode.setFixedWidth(130)
        row_snip_mode.addWidget(lbl_snip_mode)
        self.snip_mode_combo = QComboBox()
        self.snip_mode_combo.setView(QListView())
        self.snip_mode_combo.setMinimumWidth(260)
        self.snip_mode_combo.addItem("选区旁弹出轻量浮窗（不切窗口，推荐）", "popup")
        self.snip_mode_combo.addItem("直接唤醒主窗口并翻译", "main")
        row_snip_mode.addWidget(self.snip_mode_combo)
        row_snip_mode.addStretch(1)
        hk_l.addLayout(row_snip_mode)

        self.snip_copy_img_chk = QCheckBox("截图完成后自动将截图放入系统剪贴板")
        hk_l.addWidget(self.snip_copy_img_chk)

        self.tray_chk = QCheckBox("点击窗口关闭按钮时最小化到系统托盘（后台常驻）")
        hk_l.addWidget(self.tray_chk)

        hk_btns = QHBoxLayout()
        hk_btns.setSpacing(8)
        self.save_hk_btn = QPushButton("保存并应用")
        self.save_hk_btn.setObjectName("primaryBtn")
        self.save_hk_btn.clicked.connect(self._save_clicked)
        hk_btns.addWidget(self.save_hk_btn)

        self.auto_hk_btn = QPushButton("自动分配可用键")
        self.auto_hk_btn.setToolTip("自动检测系统空闲组合键，一键替换冲突热键")
        self.auto_hk_btn.clicked.connect(self.on_auto_pick_hotkeys)
        hk_btns.addWidget(self.auto_hk_btn)

        reset_hk_btn = QPushButton("恢复默认")
        reset_hk_btn.clicked.connect(self._reset_defaults)
        hk_btns.addWidget(reset_hk_btn)
        hk_btns.addStretch(1)
        hk_l.addLayout(hk_btns)

        hk_hint = QLabel("提示：点击输入框后直接按下组合键即可录制（需含 Ctrl/Alt/Shift 或 F1-F12）；冲突时可点「自动分配可用键」")
        hk_hint.setObjectName("mutedHint")
        hk_hint.setWordWrap(True)
        hk_l.addWidget(hk_hint)
        v.addWidget(hk_card)

        # ---- 卡片 2：下载源与外观 ----
        net_card = QFrame()
        net_card.setObjectName("topBar")
        net_l = QVBoxLayout(net_card)
        net_l.setContentsMargins(16, 14, 16, 14)
        net_l.setSpacing(10)

        net_title = QLabel("模型下载镜像与外观")
        net_title.setObjectName("paneTitle")
        net_l.addWidget(net_title)

        ep_row = QHBoxLayout()
        ep_row.setSpacing(8)
        ep_lbl = QLabel("HF 镜像地址")
        ep_lbl.setFixedWidth(130)
        ep_row.addWidget(ep_lbl)
        self.hf_edit = QLineEdit()
        self.hf_edit.setPlaceholderText("https://hf-mirror.com")
        ep_row.addWidget(self.hf_edit, 1)
        apply_ep_btn = QPushButton("应用镜像")
        apply_ep_btn.clicked.connect(self._save_clicked)
        ep_row.addWidget(apply_ep_btn)
        net_l.addLayout(ep_row)

        theme_hint = QLabel(
            "日间 / 夜间主题可通过左下角分段开关随时切换；所有偏好自动保存在 data/settings.json。"
        )
        theme_hint.setObjectName("mutedHint")
        net_l.addWidget(theme_hint)
        v.addWidget(net_card)

        # ---- 卡片 3：本地模型管理 ----
        mod_card = QFrame()
        mod_card.setObjectName("topBar")
        mod_l = QVBoxLayout(mod_card)
        mod_l.setContentsMargins(16, 14, 16, 14)
        mod_l.setSpacing(10)

        mod_head = QHBoxLayout()
        mod_title = QLabel("本地模型权重管理")
        mod_title.setObjectName("paneTitle")
        mod_head.addWidget(mod_title)
        mod_head.addStretch(1)
        self.total_size_label = QLabel("")
        self.total_size_label.setObjectName("mutedHint")
        mod_head.addWidget(self.total_size_label)
        mod_l.addLayout(mod_head)

        self.model_table = QTableWidget(0, 4)
        self.model_table.setHorizontalHeaderLabels(
            ["模型目录", "覆盖语言对", "状态", "占用空间"]
        )
        self.model_table.verticalHeader().setVisible(False)
        self.model_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.model_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.model_table.setSelectionMode(QAbstractItemView.SingleSelection)
        mhdr = self.model_table.horizontalHeader()
        mhdr.setSectionResizeMode(0, QHeaderView.Stretch)
        mhdr.setSectionResizeMode(1, QHeaderView.Stretch)
        mhdr.setSectionResizeMode(2, QHeaderView.Fixed)
        mhdr.setSectionResizeMode(3, QHeaderView.Fixed)
        self.model_table.setColumnWidth(2, 90)
        self.model_table.setColumnWidth(3, 100)
        self.model_table.setMinimumHeight(180)
        mod_l.addWidget(self.model_table)

        mod_btns = QHBoxLayout()
        mod_btns.setSpacing(8)
        refresh_btn = QPushButton("刷新列表")
        refresh_btn.clicked.connect(self.refresh_models)
        open_dir_btn = QPushButton("打开 models 文件夹")
        open_dir_btn.clicked.connect(self._open_models_dir)
        self.del_model_btn = QPushButton("删除选中模型")
        self.del_model_btn.clicked.connect(self._delete_selected_model)
        for b in (refresh_btn, open_dir_btn, self.del_model_btn):
            mod_btns.addWidget(b)
        mod_btns.addStretch(1)
        mod_l.addLayout(mod_btns)
        v.addWidget(mod_card)

        # ---- 卡片 4：应用控制（退出并重启 / 彻底退出） ----
        ctrl_card = QFrame()
        ctrl_card.setObjectName("topBar")
        ctrl_l = QVBoxLayout(ctrl_card)
        ctrl_l.setContentsMargins(16, 14, 16, 14)
        ctrl_l.setSpacing(10)

        ctrl_title = QLabel("应用控制")
        ctrl_title.setObjectName("paneTitle")
        ctrl_l.addWidget(ctrl_title)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(10)
        self.restart_btn = QPushButton("退出并重启")
        self.restart_btn.setToolTip("保存设置、释放热键与单实例锁并立即重新启动 LocaTrans")
        self.restart_btn.clicked.connect(self.on_restart_app)
        ctrl_row.addWidget(self.restart_btn)

        self.quit_btn = QPushButton("彻底退出")
        self.quit_btn.setToolTip("完全退出程序与系统托盘")
        self.quit_btn.clicked.connect(self.on_quit_app)
        ctrl_row.addWidget(self.quit_btn)
        ctrl_row.addStretch(1)

        ctrl_hint = QLabel("日常推荐使用根目录 LocaTrans.exe 启动（零黑框、自带图标）")
        ctrl_hint.setObjectName("mutedHint")
        ctrl_row.addWidget(ctrl_hint)
        ctrl_l.addLayout(ctrl_row)
        v.addWidget(ctrl_card)

        v.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        self.load_from_dict(settings.load())
        self.refresh_models()

    def load_from_dict(self, cfg: dict) -> None:
        self.hk_enable_chk.setChecked(bool(cfg.get("hotkey_enabled", True)))
        self.hk_show_edit.setKeySequence(
            QKeySequence(str(cfg.get("hotkey_show", "")))
        )
        self.hk_clip_edit.setKeySequence(
            QKeySequence(str(cfg.get("hotkey_clipboard", "")))
        )
        self.hk_snip_edit.setKeySequence(
            QKeySequence(str(cfg.get("hotkey_snip", "")))
        )
        mode = str(cfg.get("snip_mode", "popup"))
        idx = self.snip_mode_combo.findData(mode)
        self.snip_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.snip_copy_img_chk.setChecked(bool(cfg.get("snip_copy_image", True)))
        self.tray_chk.setChecked(bool(cfg.get("close_to_tray", True)))
        self.hf_edit.setText(str(cfg.get("hf_endpoint", settings.DEFAULTS["hf_endpoint"])))

    def set_hotkey_statuses(self, show_msg: str, clip_msg: str, snip_msg: str = "") -> None:
        self.hk_show_status.setText(show_msg)
        self.hk_clip_status.setText(clip_msg)
        self.hk_snip_status.setText(snip_msg)

    def _collect_cfg(self) -> dict:
        return {
            "hotkey_enabled": self.hk_enable_chk.isChecked(),
            "hotkey_show": self.hk_show_edit.keySequence().toString(QKeySequence.PortableText),
            "hotkey_clipboard": self.hk_clip_edit.keySequence().toString(QKeySequence.PortableText),
            "hotkey_snip": self.hk_snip_edit.keySequence().toString(QKeySequence.PortableText),
            "snip_mode": self.snip_mode_combo.currentData() or "popup",
            "snip_copy_image": self.snip_copy_img_chk.isChecked(),
            "close_to_tray": self.tray_chk.isChecked(),
            "hf_endpoint": self.hf_edit.text().strip() or settings.DEFAULTS["hf_endpoint"],
        }

    def _save_clicked(self) -> None:
        cfg = self._collect_cfg()
        self.on_apply_settings(cfg)

    def _reset_defaults(self) -> None:
        self.load_from_dict(settings.DEFAULTS)
        self.on_apply_settings(dict(settings.DEFAULTS))

    def _model_entries(self) -> list[tuple[str, str]]:
        """汇总所有模型目录及对应覆盖语言对。"""
        groups: dict[str, list[str]] = {}
        for (_s, _t), cat in MODEL_CATALOG.items():
            groups.setdefault(cat["model"], []).append(
                cat["label"].replace(" (NLLB)", "")
            )
        entries: list[tuple[str, str]] = []
        for model_name, labels in groups.items():
            desc = (
                " / ".join(labels)
                if len(labels) <= 2
                else f"{len(labels)} 个多语言对（中↔英/日/韩/法/俄/德/西）"
            )
            entries.append((model_name, desc))
        entries.append(("nllb-tokenizer", "NLLB 官方分词器（共享）"))
        return entries

    def refresh_models(self) -> None:
        entries = self._model_entries()
        self.model_table.setRowCount(len(entries))
        total_bytes = 0
        for row, (model_name, desc) in enumerate(entries):
            dest = model_manager.MODELS_DIR / model_name
            size = model_manager.downloaded_size(model_name)
            total_bytes += size
            ready = (
                (dest / "sentencepiece.bpe.model").exists()
                if model_name == "nllb-tokenizer"
                else (dest / "model.bin").exists() and not any(dest.rglob("*.incomplete"))
            )
            status = "已下载" if ready else ("未完成" if size > 0 else "未下载")
            size_str = f"{size / 1024 / 1024:.1f} MB" if size > 0 else "—"

            m_item = QTableWidgetItem(model_name)
            m_item.setData(Qt.UserRole, model_name)
            self.model_table.setItem(row, 0, m_item)
            self.model_table.setItem(row, 1, QTableWidgetItem(desc))
            s_item = QTableWidgetItem(status)
            s_item.setTextAlignment(Qt.AlignCenter)
            self.model_table.setItem(row, 2, s_item)
            sz_item = QTableWidgetItem(size_str)
            sz_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.model_table.setItem(row, 3, sz_item)
            self.model_table.setRowHeight(row, 32)

        self.total_size_label.setText(f"本地权重共占用 {total_bytes / 1024 / 1024:.1f} MB")

    def _open_models_dir(self) -> None:
        model_manager.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(model_manager.MODELS_DIR))

    def _delete_selected_model(self) -> None:
        row = self.model_table.currentRow()
        if row < 0:
            self.on_status("请先在表格中选择一个模型")
            return
        model_name = self.model_table.item(row, 0).data(Qt.UserRole)
        if not (model_manager.MODELS_DIR / model_name).exists():
            self.on_status("该模型尚未下载")
            return
        ans = QMessageBox.question(
            self,
            "删除本地模型",
            f"确定要删除本地模型目录「{model_name}」吗？\n删除后如再次使用对应语言对需重新下载。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            self.on_delete_model(model_name)
            self.refresh_models()
