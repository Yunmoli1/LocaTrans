"""术语表管理页面与新建词库弹窗：多词库独立开关、内置词库与 TXT/TSV/CSV/JSON 导入导出。"""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from engine import MODEL_CATALOG
import glossary
import theme
from ui.helpers import _glossary_pair_key


class CreateWordbookDialog(QDialog):
    """新建自定义词库弹窗：清晰展示 TXT/TSV/CSV 规则，支持留空建库、批量粘贴或读取文件。"""

    def __init__(self, pair_label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"新建自定义词库 - {pair_label}")
        self.resize(560, 480)
        self.setMinimumSize(460, 400)
        self._source_ext = ".txt"

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)

        # ---- 1. 词库名称 ----
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        name_lbl = QLabel("词库名称")
        name_lbl.setObjectName("paneTitle")
        name_lbl.setFixedWidth(72)
        name_row.addWidget(name_lbl)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：AI 论文专词 / 我的小说人名 / 游戏术语")
        name_row.addWidget(self.name_edit, 1)
        v.addLayout(name_row)

        # ---- 2. 醒目的格式规则说明卡片 ----
        rule_card = QFrame()
        rule_card.setObjectName("topBar")
        rl = QVBoxLayout(rule_card)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(4)
        rule_lbl = QLabel(glossary.FORMAT_RULES_TEXT)
        rule_lbl.setObjectName("mutedHint")
        rule_lbl.setWordWrap(True)
        rl.addWidget(rule_lbl)
        v.addWidget(rule_card)

        # ---- 3. 可选初始词条（粘贴或从文件读入） ----
        head = QHBoxLayout()
        head_lbl = QLabel("初始词条（可选，留空则创建空白词库）")
        head_lbl.setObjectName("paneTitle")
        head.addWidget(head_lbl)
        head.addStretch(1)
        load_btn = QPushButton("从文件读取…")
        load_btn.setObjectName("miniBtn")
        load_btn.setToolTip("读取本地 .txt / .tsv / .csv / .json 词库文件到下方编辑区")
        load_btn.clicked.connect(self._load_from_file)
        head.addWidget(load_btn)
        v.addLayout(head)

        self.content_edit = QPlainTextEdit()
        self.content_edit.setPlaceholderText(
            "# 示例（每行一条，可直接粘贴或修改）：\n"
            "dot-product attention = 点积注意力\n"
            "Transformer -> Transformer\n"
            "softmax = softmax"
        )
        self.content_edit.textChanged.connect(self._update_preview_count)
        v.addWidget(self.content_edit, 1)

        # ---- 4. 底部识别预览与确认按钮 ----
        foot = QHBoxLayout()
        self.count_label = QLabel("当前识别到 0 条有效词条（也可创建后在表格中逐条添加）")
        self.count_label.setObjectName("mutedHint")
        foot.addWidget(self.count_label, 1)

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        foot.addWidget(cancel_btn)

        ok_btn = QPushButton("创建词库")
        ok_btn.setObjectName("primaryBtn")
        ok_btn.clicked.connect(self._on_accept)
        foot.addWidget(ok_btn)
        v.addLayout(foot)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        win = self.window().parent() if self.parent() else None
        is_dark = getattr(win, "current_theme", theme.load_saved_theme()) == "dark"
        theme.set_windows_titlebar_dark(self, is_dark)

    def _load_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择词库文本或表格文件",
            "",
            "词库文件 (*.txt *.tsv *.csv *.json);;所有文件 (*.*)",
        )
        if not path:
            return
        p = Path(path)
        try:
            raw = glossary._read_text_smart(p)
        except Exception as exc:
            QMessageBox.warning(self, "读取失败", str(exc))
            return
        self._source_ext = p.suffix.lower() or ".txt"
        self.content_edit.setPlainText(raw)
        if not self.name_edit.text().strip():
            self.name_edit.setText(p.stem)
        self._update_preview_count()

    def _parse_terms(self) -> list[glossary.Term]:
        raw = self.content_edit.toPlainText().strip()
        if not raw:
            return []
        try:
            return glossary.parse_import_text(raw, self._source_ext)
        except Exception:
            return []

    def _update_preview_count(self) -> None:
        raw = self.content_edit.toPlainText().strip()
        if not raw:
            self._source_ext = ".txt"
            self.count_label.setText("当前识别到 0 条有效词条（也可创建后在表格中逐条添加）")
            return
        n = len(self._parse_terms())
        self.count_label.setText(f"已识别 {n} 条有效词条")

    def _on_accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "提示", "请先输入词库名称。")
            self.name_edit.setFocus()
            return
        self.accept()

    def result_data(self) -> tuple[str, list[glossary.Term]]:
        return self.name_edit.text().strip(), self._parse_terms()


class GlossaryPage(QWidget):
    """术语表管理页：按语言对维护多个独立词库，支持独立开关、新建/导入/重命名/删除与 TXT/TSV 导出。"""

    def __init__(self, on_status, on_glossary_changed) -> None:
        super().__init__()
        self.setObjectName("pageRoot")
        self.on_status = on_status
        self.on_glossary_changed = on_glossary_changed
        self._terms: list[glossary.Term] = []
        self._loading = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        # ---- 第 1 栏：所属语言对 + 全局总开关 + 内置词库 + 导出 ----
        bar = QFrame()
        bar.setObjectName("topBar")
        top = QHBoxLayout(bar)
        top.setContentsMargins(12, 8, 12, 8)
        top.setSpacing(10)

        lbl = QLabel("所属语言对")
        lbl.setObjectName("paneTitle")
        top.addWidget(lbl)

        self.pair_combo = QComboBox()
        self.pair_combo.setMinimumWidth(185)
        self.pair_combo.setView(QListView())
        self.pair_combo.setMaxVisibleItems(12)
        seen_gkeys: set[str] = set()
        for (src, tgt), cat in MODEL_CATALOG.items():
            gkey = _glossary_pair_key((src, tgt))
            if gkey in seen_gkeys:
                continue
            seen_gkeys.add(gkey)
            self.pair_combo.addItem(cat["label"].replace(" (NLLB)", ""), gkey)
        self.pair_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        top.addWidget(self.pair_combo)

        self.enable_chk = QCheckBox("启用术语表")
        self.enable_chk.setChecked(glossary.is_global_enabled())
        self.enable_chk.toggled.connect(self._on_global_toggled)
        top.addWidget(self.enable_chk)
        top.addStretch(1)

        self.preset_btn = QPushButton("内置词库 ▾")
        self.preset_btn.setToolTip("按领域一键载入内置精选词库（独立建库，可随时单独启停）")
        self.preset_btn.clicked.connect(self._open_preset_menu)
        top.addWidget(self.preset_btn)

        self.export_btn = QPushButton("导出 TXT / TSV")
        self.export_btn.setToolTip("导出当前词库为记事本友好的 .txt（源词 = 译词）或 Excel 友好的 .tsv")
        self.export_btn.clicked.connect(self._export_file)
        top.addWidget(self.export_btn)
        outer.addWidget(bar)

        # ---- 第 2 栏：多词库切换、独立启停、新建 / 导入 / 重命名 / 删除 ----
        book_bar = QFrame()
        book_bar.setObjectName("topBar")
        bl = QHBoxLayout(book_bar)
        bl.setContentsMargins(12, 8, 12, 8)
        bl.setSpacing(8)

        bl_lbl = QLabel("当前词库")
        bl_lbl.setObjectName("paneTitle")
        bl.addWidget(bl_lbl)

        self.book_combo = QComboBox()
        self.book_combo.setMinimumWidth(205)
        self.book_combo.setView(QListView())
        self.book_combo.currentIndexChanged.connect(self._on_book_changed)
        bl.addWidget(self.book_combo)

        self.book_enable_chk = QCheckBox("启用此词库")
        self.book_enable_chk.setToolTip("取消勾选可临时停用整本词库而不删除词条，方便在论文/小说/代码场景间自由切换")
        self.book_enable_chk.toggled.connect(self._on_book_enabled_toggled)
        bl.addWidget(self.book_enable_chk)
        bl.addStretch(1)

        self.new_book_btn = QPushButton("+ 新建词库")
        self.new_book_btn.setObjectName("miniBtn")
        self.new_book_btn.setToolTip("新建独立词库（内附 TXT/TSV 格式规则说明，支持批量粘贴或读取文件）")
        self.new_book_btn.clicked.connect(self._create_book_dialog)
        bl.addWidget(self.new_book_btn)

        self.import_btn = QPushButton("导入词库")
        self.import_btn.setObjectName("miniBtn")
        self.import_btn.setToolTip("导入 .txt / .tsv / .csv / .json，可新建为独立词库或合并到当前词库")
        self.import_btn.clicked.connect(self._import_file)
        bl.addWidget(self.import_btn)

        self.rename_book_btn = QPushButton("重命名")
        self.rename_book_btn.setObjectName("miniBtn")
        self.rename_book_btn.clicked.connect(self._rename_book)
        bl.addWidget(self.rename_book_btn)

        self.del_book_btn = QPushButton("删除词库")
        self.del_book_btn.setObjectName("miniBtn")
        self.del_book_btn.clicked.connect(self._delete_book)
        bl.addWidget(self.del_book_btn)
        outer.addWidget(book_bar)

        # ---- 快速新增行 ----
        add_bar = QFrame()
        add_bar.setObjectName("topBar")
        add_l = QHBoxLayout(add_bar)
        add_l.setContentsMargins(12, 8, 12, 8)
        add_l.setSpacing(8)

        self.src_edit = QLineEdit()
        self.src_edit.setPlaceholderText("源词（如 softmax / dot-product attention / Isaure）")
        add_l.addWidget(self.src_edit, 1)

        arrow = QLabel("→")
        arrow.setObjectName("paneTitle")
        add_l.addWidget(arrow)

        self.tgt_edit = QLineEdit()
        self.tgt_edit.setPlaceholderText("译词（如 softmax / 点积注意力 / 伊索尔）")
        self.tgt_edit.returnPressed.connect(self._add_term)
        add_l.addWidget(self.tgt_edit, 1)

        self.case_chk = QCheckBox("区分大小写")
        add_l.addWidget(self.case_chk)

        self.add_btn = QPushButton("添加 / 更新")
        self.add_btn.setObjectName("primaryBtn")
        self.add_btn.clicked.connect(self._add_term)
        add_l.addWidget(self.add_btn)
        outer.addWidget(add_bar)

        # ---- 搜索与统计 ----
        srch_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("筛选当前词库的术语…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._render_table)
        srch_row.addWidget(self.search_edit, 1)

        self.stats_label = QLabel("共 0 条")
        self.stats_label.setObjectName("mutedHint")
        srch_row.addWidget(self.stats_label)
        outer.addLayout(srch_row)

        # ---- 术语表格 ----
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["启用", "源词", "译词", "区分大小写"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 56)
        self.table.setColumnWidth(3, 92)
        self.table.itemChanged.connect(self._on_item_changed)
        outer.addWidget(self.table, 1)

        # ---- 底部操作行 ----
        foot = QHBoxLayout()
        self.del_btn = QPushButton("删除选中")
        self.del_btn.clicked.connect(self._delete_selected)
        foot.addWidget(self.del_btn)

        self.clear_btn = QPushButton("清空当前词库")
        self.clear_btn.clicked.connect(self._clear_pair)
        foot.addWidget(self.clear_btn)
        foot.addStretch(1)

        hint = QLabel("双击单元格可直接修改；TXT 规则：每行「源词 = 译词」或「源词 -> 译词」，# 开头为注释")
        hint.setObjectName("mutedHint")
        foot.addWidget(hint)
        outer.addLayout(foot)

        self.refresh()

    def current_pair_key(self) -> str:
        return self.pair_combo.currentData() or "en>zh"

    def current_book_name(self) -> str:
        return self.book_combo.currentData() or glossary.DEFAULT_BOOK_NAME

    def set_pair(self, pair: tuple[str, str] | None) -> None:
        if pair is None:
            return
        idx = self.pair_combo.findData(_glossary_pair_key(pair))
        if idx >= 0 and self.pair_combo.currentIndex() != idx:
            self.pair_combo.setCurrentIndex(idx)

    def sync_global_enabled(self, on: bool) -> None:
        if self.enable_chk.isChecked() != on:
            self.enable_chk.blockSignals(True)
            self.enable_chk.setChecked(on)
            self.enable_chk.blockSignals(False)

    def _on_global_toggled(self, on: bool) -> None:
        glossary.set_global_enabled(on)
        self.on_glossary_changed()

    def _reload_book_combo(self, select_book: str | None = None) -> None:
        pk = self.current_pair_key()
        books = glossary.list_books(pk)
        want = select_book or self.book_combo.currentData() or glossary.DEFAULT_BOOK_NAME

        self.book_combo.blockSignals(True)
        self.book_combo.clear()
        sel_idx = 0
        for i, b in enumerate(books):
            flag = "✓" if b["enabled"] else "○"
            self.book_combo.addItem(f"{flag} {b['name']}（{b['count']}）", b["name"])
            if b["name"] == want:
                sel_idx = i
        self.book_combo.setCurrentIndex(sel_idx)
        self.book_combo.blockSignals(False)

        cur_b = books[sel_idx]
        self.book_enable_chk.blockSignals(True)
        self.book_enable_chk.setChecked(bool(cur_b["enabled"]))
        self.book_enable_chk.blockSignals(False)
        is_default = cur_b["name"] == glossary.DEFAULT_BOOK_NAME
        self.rename_book_btn.setEnabled(not is_default)
        self.del_book_btn.setEnabled(not is_default)

    def _on_book_changed(self, _idx: int) -> None:
        pk = self.current_pair_key()
        cur_name = self.current_book_name()
        books = glossary.list_books(pk)
        cur_b = next((b for b in books if b["name"] == cur_name), books[0])
        self.book_enable_chk.blockSignals(True)
        self.book_enable_chk.setChecked(bool(cur_b["enabled"]))
        self.book_enable_chk.blockSignals(False)
        is_default = cur_name == glossary.DEFAULT_BOOK_NAME
        self.rename_book_btn.setEnabled(not is_default)
        self.del_book_btn.setEnabled(not is_default)
        self._terms = glossary.list_terms(pk, cur_name)
        self._render_table()

    def _on_book_enabled_toggled(self, on: bool) -> None:
        pk = self.current_pair_key()
        bname = self.current_book_name()
        glossary.set_book_enabled(pk, bname, on)
        self._reload_book_combo(select_book=bname)
        self._update_stats_label()
        self.on_glossary_changed()
        self.on_status(f"已{'启用' if on else '停用'}词库「{bname}」")

    def refresh(self, select_book: str | None = None) -> None:
        self.sync_global_enabled(glossary.is_global_enabled())
        self._reload_book_combo(select_book=select_book)
        self._terms = glossary.list_terms(self.current_pair_key(), self.current_book_name())
        self._render_table()

    def _update_stats_label(self) -> None:
        active_book = sum(1 for t in self._terms if t.enabled)
        total_pair_active = glossary.count_active(self.current_pair_key())
        self.stats_label.setText(
            f"当前词库 {len(self._terms)} 条（启用 {active_book}） · 本方向合计生效 {total_pair_active} 条"
        )

    def _render_table(self) -> None:
        self._loading = True
        try:
            q = self.search_edit.text().strip().lower()
            rows: list[tuple[int, glossary.Term]] = []
            for idx, term in enumerate(self._terms):
                if q and q not in term.source.lower() and q not in term.target.lower():
                    continue
                rows.append((idx, term))

            self.table.setRowCount(len(rows))
            for r, (orig_idx, term) in enumerate(rows):
                en_item = QTableWidgetItem()
                en_item.setFlags(
                    Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable
                )
                en_item.setCheckState(Qt.Checked if term.enabled else Qt.Unchecked)
                en_item.setData(Qt.UserRole, orig_idx)
                en_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r, 0, en_item)

                src_item = QTableWidgetItem(term.source)
                self.table.setItem(r, 1, src_item)

                tgt_item = QTableWidgetItem(term.target)
                self.table.setItem(r, 2, tgt_item)

                cs_item = QTableWidgetItem()
                cs_item.setFlags(
                    Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable
                )
                cs_item.setCheckState(
                    Qt.Checked if term.case_sensitive else Qt.Unchecked
                )
                cs_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r, 3, cs_item)
                self.table.setRowHeight(r, 32)

            self._update_stats_label()
            self.clear_btn.setEnabled(bool(self._terms))
            self.export_btn.setEnabled(bool(self._terms))
        finally:
            self._loading = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        row = item.row()
        en_item = self.table.item(row, 0)
        if en_item is None:
            return
        orig_idx = en_item.data(Qt.UserRole)
        if orig_idx is None or not (0 <= orig_idx < len(self._terms)):
            return
        term = self._terms[orig_idx]
        col = item.column()
        if col == 0:
            term.enabled = item.checkState() == Qt.Checked
        elif col == 1:
            val = item.text().strip()
            if not val:
                self._render_table()
                return
            term.source = val
        elif col == 2:
            val = item.text().strip()
            if not val:
                self._render_table()
                return
            term.target = val
        elif col == 3:
            term.case_sensitive = item.checkState() == Qt.Checked
        pk = self.current_pair_key()
        bname = self.current_book_name()
        glossary.save_terms(pk, self._terms, bname)
        self._terms = glossary.list_terms(pk, bname)
        self._reload_book_combo(select_book=bname)
        self._update_stats_label()
        self.on_glossary_changed()

    def _add_term(self) -> None:
        src = self.src_edit.text().strip()
        tgt = self.tgt_edit.text().strip()
        if not src or not tgt:
            self.on_status("请输入源词和译词")
            return
        bname = self.current_book_name()
        created = glossary.upsert_term(
            self.current_pair_key(),
            glossary.Term(
                source=src,
                target=tgt,
                case_sensitive=self.case_chk.isChecked(),
                enabled=True,
            ),
            book_name=bname,
        )
        self.src_edit.clear()
        self.tgt_edit.clear()
        self.src_edit.setFocus()
        self.refresh(select_book=bname)
        self.on_glossary_changed()
        verb = "已添加" if created else "已更新"
        self.on_status(f"[{bname}] {verb}术语：{src} → {tgt}")

    def _delete_selected(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        remove_indices = set()
        for r in rows:
            en_item = self.table.item(r, 0)
            if en_item is not None and en_item.data(Qt.UserRole) is not None:
                remove_indices.add(en_item.data(Qt.UserRole))
        bname = self.current_book_name()
        self._terms = [t for i, t in enumerate(self._terms) if i not in remove_indices]
        glossary.save_terms(self.current_pair_key(), self._terms, bname)
        self.refresh(select_book=bname)
        self.on_glossary_changed()
        self.on_status(f"已从「{bname}」删除 {len(remove_indices)} 条术语")

    def _clear_pair(self) -> None:
        if not self._terms:
            return
        bname = self.current_book_name()
        ans = QMessageBox.question(
            self,
            "清空当前词库",
            f"确定要清空词库「{bname}」下的全部 {len(self._terms)} 条术语吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            glossary.save_terms(self.current_pair_key(), [], bname)
            self.refresh(select_book=bname)
            self.on_glossary_changed()
            self.on_status(f"已清空词库「{bname}」")

    def _create_book_dialog(self) -> None:
        dlg = CreateWordbookDialog(self.pair_combo.currentText(), self)
        if dlg.exec() != QDialog.Accepted:
            return
        name, terms = dlg.result_data()
        try:
            created = glossary.create_book(
                self.current_pair_key(), name, terms=terms, enabled=True
            )
            self.refresh(select_book=created)
            self.on_glossary_changed()
            self.on_status(f"已新建词库「{created}」（含 {len(terms)} 条术语）")
        except Exception as exc:
            QMessageBox.warning(self, "创建失败", str(exc))

    def _rename_book(self) -> None:
        old = self.current_book_name()
        if old == glossary.DEFAULT_BOOK_NAME:
            return
        new_name, ok = QInputDialog.getText(
            self, "重命名词库", "请输入新的词库名称：", text=old
        )
        if not ok or not new_name.strip():
            return
        try:
            renamed = glossary.rename_book(self.current_pair_key(), old, new_name.strip())
            self.refresh(select_book=renamed)
            self.on_status(f"已将词库重命名为「{renamed}」")
        except Exception as exc:
            QMessageBox.warning(self, "重命名失败", str(exc))

    def _delete_book(self) -> None:
        bname = self.current_book_name()
        if bname == glossary.DEFAULT_BOOK_NAME:
            return
        ans = QMessageBox.question(
            self,
            "删除词库",
            f"确定要删除整个词库「{bname}」及其中的 {len(self._terms)} 条术语吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            glossary.delete_book(self.current_pair_key(), bname)
            self.refresh(select_book=glossary.DEFAULT_BOOK_NAME)
            self.on_glossary_changed()
            self.on_status(f"已删除词库「{bname}」")

    def _open_preset_menu(self) -> None:
        menu = QMenu(self)
        cur_key = self.current_pair_key()
        matched = glossary.list_presets(cur_key)
        others = [p for p in glossary.list_presets() if p["pair_key"] != cur_key]

        if matched:
            for pack in matched:
                act = menu.addAction(f"{pack['name']}（{len(pack['terms'])} 条）")
                act.setToolTip(pack.get("desc", ""))
                act.triggered.connect(
                    lambda _chk=False, pid=pack["id"]: self._install_preset_pack(pid)
                )
            if len(matched) > 1:
                menu.addSeparator()
                all_act = menu.addAction(f"一键载入当前语言对全部内置词库（{len(matched)} 套）")
                all_act.triggered.connect(
                    lambda _chk=False, ids=[p["id"] for p in matched]: self._install_preset_packs(ids)
                )
        else:
            empty_act = menu.addAction("当前语言对暂无专属内置词库")
            empty_act.setEnabled(False)

        if others:
            menu.addSeparator()
            sub_hdr = menu.addAction("其他语言对词库（载入并自动切换）：")
            sub_hdr.setEnabled(False)
            for pack in others:
                act = menu.addAction(f"{pack['name']}（{len(pack['terms'])} 条）")
                act.triggered.connect(
                    lambda _chk=False, pid=pack["id"], pk=pack["pair_key"]: self._install_preset_pack(pid, switch_key=pk)
                )

        pos = self.preset_btn.mapToGlobal(self.preset_btn.rect().bottomLeft())
        menu.exec(pos)

    def _install_preset_pack(self, preset_id: str, switch_key: str | None = None) -> None:
        name, added, skipped = glossary.install_preset(preset_id)
        if switch_key:
            idx = self.pair_combo.findData(switch_key)
            if idx >= 0:
                self.pair_combo.setCurrentIndex(idx)
        self.refresh(select_book=name)
        self.on_glossary_changed()
        self.on_status(f"已载入内置词库「{name}」：新增 {added} 条（跳过已有 {skipped} 条）")

    def _install_preset_packs(self, preset_ids: list[str]) -> None:
        total_add = 0
        total_skip = 0
        last_name = None
        for pid in preset_ids:
            last_name, added, skipped = glossary.install_preset(pid)
            total_add += added
            total_skip += skipped
        self.refresh(select_book=last_name)
        self.on_glossary_changed()
        self.on_status(f"已载入全部内置词库：新增 {total_add} 条（跳过已有 {total_skip} 条）")

    def _import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入词库（支持 .txt 源词=译词 / .tsv / .csv / .json）",
            "",
            "词库文件 (*.txt *.tsv *.csv *.json);;所有文件 (*.*)",
        )
        if not path:
            return
        p = Path(path)
        cur_book = self.current_book_name()
        box = QMessageBox(self)
        box.setWindowTitle("选择导入方式")
        box.setText(
            f"即将导入文件「{p.name}」\n\n"
            f"• 按文件名创建独立词库「{p.stem}」（推荐，方便随时单独启停）\n"
            f"• 或合并到当前词库「{cur_book}」"
        )
        btn_new = box.addButton(f"导入为独立词库「{p.stem}」", QMessageBox.AcceptRole)
        btn_cur = box.addButton(f"合并到「{cur_book}」", QMessageBox.ActionRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_new:
            target_book = p.stem
        elif clicked == btn_cur:
            target_book = cur_book
        else:
            return

        try:
            added, updated = glossary.import_file(p, self.current_pair_key(), book_name=target_book)
            self.refresh(select_book=target_book)
            self.on_glossary_changed()
            self.on_status(f"已导入到「{target_book}」：新增 {added} 条，更新 {updated} 条")
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", str(exc))

    def _export_file(self) -> None:
        bname = self.current_book_name()
        safe_name = re.sub(r'[\\/:*?"<>|]+', "_", bname).strip() or "glossary"
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "导出当前词库",
            f"{safe_name}.txt",
            "纯文本词库 — 源词 = 译词 (*.txt);;制表符表格 — Excel 友好 (*.tsv)",
        )
        if not path:
            return
        out_p = Path(path)
        if not out_p.suffix:
            out_p = out_p.with_suffix(".tsv" if "tsv" in selected_filter.lower() else ".txt")
        try:
            n = glossary.export_file(out_p, self.current_pair_key(), book_name=bname)
            self.on_status(f"已导出「{bname}」共 {n} 条术语到 {out_p.name}")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
