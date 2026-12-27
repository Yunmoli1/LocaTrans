"""翻译记录页面：实时搜索、双栏对照、一键回填/复制/删除/清空。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

import history


class HistoryView(QWidget):
    """翻译记录页面：搜索、查看（原文|译文双栏）、回填、复制、删除/清空。"""

    def __init__(self, on_load, on_status=None) -> None:
        super().__init__()
        self.setObjectName("pageRoot")
        self.on_load = on_load
        self.on_status = on_status

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索源文 / 译文…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        top.addWidget(self.search, 1)

        self.count_label = QLabel("0 条记录")
        self.count_label.setObjectName("mutedHint")
        top.addWidget(self.count_label)
        layout.addLayout(top)

        vsplit = QSplitter(Qt.Vertical)

        self.listw = QListWidget()
        self.listw.currentRowChanged.connect(self._show_detail)
        vsplit.addWidget(self.listw)

        detail_box = QWidget()
        detail_v = QVBoxLayout(detail_box)
        detail_v.setContentsMargins(0, 4, 0, 0)
        detail_v.setSpacing(6)

        self.meta = QLabel("")
        self.meta.setObjectName("mutedHint")
        detail_v.addWidget(self.meta)

        hsplit = QSplitter(Qt.Horizontal)
        for name, attr in (("原文", "detail_src"), ("译文", "detail_tgt")):
            pane = QWidget()
            col = QVBoxLayout(pane)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(4)
            lbl = QLabel(name)
            lbl.setObjectName("paneTitle")
            col.addWidget(lbl)
            edit = QPlainTextEdit()
            edit.setReadOnly(True)
            col.addWidget(edit)
            setattr(self, attr, edit)
            hsplit.addWidget(pane)
        hsplit.setSizes([400, 400])
        detail_v.addWidget(hsplit, 1)
        vsplit.addWidget(detail_box)
        vsplit.setSizes([210, 320])
        layout.addWidget(vsplit, 1)

        btns = QHBoxLayout()
        self.load_src_btn = QPushButton("载入源文")
        self.load_src_btn.clicked.connect(lambda: self._load("source"))
        self.load_tgt_btn = QPushButton("载入译文")
        self.load_tgt_btn.clicked.connect(lambda: self._load("target"))
        self.copy_tgt_btn = QPushButton("复制译文")
        self.copy_tgt_btn.clicked.connect(self._copy_target)
        self.delete_btn = QPushButton("删除记录")
        self.delete_btn.clicked.connect(self._delete)
        self.clear_all_btn = QPushButton("清空全部")
        self.clear_all_btn.clicked.connect(self._clear_all)
        for b in (self.load_src_btn, self.load_tgt_btn, self.copy_tgt_btn, self.delete_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(self.clear_all_btn)
        layout.addLayout(btns)

        self.refresh()

    def refresh(self) -> None:
        self.listw.clear()
        recs = history.search(self.search.text())
        self.count_label.setText(f"共 {len(recs)} 条")
        for rec in recs:
            preview = rec["source"][:50].replace("\n", " ")
            item = QListWidgetItem(
                f"{rec['created']}  ·  {rec['direction']}  ·  {rec['segments']}段"
                f"  ·  {rec['status']}\n    {preview}"
            )
            item.setData(Qt.UserRole, rec["id"])
            self.listw.addItem(item)
        has_items = self.listw.count() > 0
        self.clear_all_btn.setEnabled(has_items)
        if has_items:
            self.listw.setCurrentRow(0)
        else:
            self._show_detail(-1)

    def _current(self) -> dict | None:
        item = self.listw.currentItem()
        return history.get(item.data(Qt.UserRole)) if item else None

    def _show_detail(self, _row: int) -> None:
        rec = self._current()
        enabled = rec is not None
        for b in (self.load_src_btn, self.load_tgt_btn, self.copy_tgt_btn, self.delete_btn):
            b.setEnabled(enabled)
        if rec is None:
            self.meta.setText("")
            self.detail_src.setPlainText("")
            self.detail_tgt.setPlainText("")
            return
        self.meta.setText(
            f"[{rec['created']}]  {rec['direction']}  ·  {rec['segments']}段  ·"
            f"  {rec['elapsed']:.2f}秒  ·  {rec['status']}"
        )
        self.detail_src.setPlainText(rec["source"])
        self.detail_tgt.setPlainText(rec["target"])

    def _load(self, field: str) -> None:
        rec = self._current()
        if rec and self.on_load:
            self.on_load(rec[field])

    def _copy_target(self) -> None:
        rec = self._current()
        if rec:
            QApplication.clipboard().setText(rec["target"])
            if self.on_status:
                self.on_status("已复制译文到剪贴板")

    def _delete(self) -> None:
        rec = self._current()
        if rec is None:
            return
        history.delete(rec["id"])
        self.refresh()

    def _clear_all(self) -> None:
        ans = QMessageBox.question(
            self,
            "清空历史记录",
            "确定要删除全部翻译历史记录吗？此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            history.clear_all()
            self.refresh()
            if self.on_status:
                self.on_status("已清空全部翻译记录")
