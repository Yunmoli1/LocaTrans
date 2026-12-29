"""屏幕框选截屏与轻量贴边翻译浮窗。

核心组件:
  - ScreenSnipperOverlay: 全屏冻结画面、暗色蒙版、高亮框选、高 DPI 精确物理像素裁剪
  - SnipTranslateWorker:  后台依次执行离线 OCR 与流式翻译（可安全取消，不阻塞主窗口）
  - SnipResultPopup:      选区旁轻量贴边翻译浮窗（复制、展开原文对照、钉住置顶、重截、送入主窗）
"""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QPoint, QRect, QThread, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from engine import MODEL_CATALOG, Translator, make_passthrough, resolve_auto_pair
import glossary
import history
import ocr


class ScreenSnipperOverlay(QWidget):
    """全屏高 DPI 截屏框选遮罩：拖拽选区松手即截取，右键或 Esc 取消。"""

    captured = Signal(object, object)  # QImage, QRect (选区全局逻辑矩形)
    cancelled = Signal()

    def __init__(
        self,
        *,
        override_pixmap: QPixmap | None = None,
        override_geometry: QRect | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)

        if override_pixmap is not None and override_geometry is not None:
            self._screen_geo = QRect(override_geometry)
            self._bg_pixmap = QPixmap(override_pixmap)
        else:
            screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            if screen is not None:
                self._screen_geo = screen.geometry()
                self._bg_pixmap = screen.grabWindow(0)
            else:
                self._screen_geo = QRect(0, 0, 1280, 720)
                self._bg_pixmap = QPixmap(self._screen_geo.size())
                self._bg_pixmap.fill(QColor("#1e293b"))

        if self._bg_pixmap.isNull():
            self._bg_pixmap = QPixmap(self._screen_geo.size())
            self._bg_pixmap.fill(QColor("#1e293b"))

        self._dragging = False
        self._origin = QPoint()
        self._current = QPoint()
        self._selection = QRect()
        self._finished = False

        self.setGeometry(self._screen_geo)

    def start(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)

    def _finish_cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.hide()
        self.cancelled.emit()
        self.close()

    def _crop_selection(self, rect: QRect) -> QImage:
        """按逻辑坐标与物理截图比例精确裁剪高清区域（兼容任意 Windows DPI 缩放）。"""
        w_log = max(1, self.width())
        h_log = max(1, self.height())
        sx = self._bg_pixmap.width() / w_log
        sy = self._bg_pixmap.height() / h_log
        px_rect = QRect(
            int(round(rect.x() * sx)),
            int(round(rect.y() * sy)),
            max(1, int(round(rect.width() * sx))),
            max(1, int(round(rect.height() * sy))),
        ).intersected(self._bg_pixmap.rect())
        if px_rect.isEmpty():
            return QImage()
        return self._bg_pixmap.copy(px_rect).toImage()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        # 1. 绘制冻结桌面底图
        p.drawPixmap(self.rect(), self._bg_pixmap)

        sel = self._selection.normalized().intersected(self.rect())
        mask_color = QColor(0, 0, 0, 118)

        if sel.isEmpty():
            p.fillRect(self.rect(), mask_color)
        else:
            # 四块蒙版围绕选区，选区内部 100% 保持原亮度
            w, h = self.width(), self.height()
            p.fillRect(0, 0, w, sel.top(), mask_color)
            p.fillRect(0, sel.bottom() + 1, w, h - sel.bottom() - 1, mask_color)
            p.fillRect(0, sel.top(), sel.left(), sel.height(), mask_color)
            p.fillRect(sel.right() + 1, sel.top(), w - sel.right() - 1, sel.height(), mask_color)

            # 蓝色边框与四角锚点
            border_pen = QPen(QColor("#3b82f6"), 2)
            p.setPen(border_pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(sel.adjusted(0, 0, -1, -1))

            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#60a5fa"))
            r = 3
            for cx, cy in (
                (sel.left(), sel.top()),
                (sel.right(), sel.top()),
                (sel.left(), sel.bottom()),
                (sel.right(), sel.bottom()),
            ):
                p.drawEllipse(QPoint(cx, cy), r, r)

            # 选区真实像素尺寸提示胶囊
            sx = self._bg_pixmap.width() / max(1, self.width())
            sy = self._bg_pixmap.height() / max(1, self.height())
            dim_text = f"{int(round(sel.width() * sx))} × {int(round(sel.height() * sy))} px"
            f = QFont("Microsoft YaHei UI", 9)
            p.setFont(f)
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(dim_text) + 16
            th = fm.height() + 8
            tx = sel.left()
            ty = sel.top() - th - 6
            if ty < 8:
                ty = sel.top() + 6
            if tx + tw > self.width() - 8:
                tx = self.width() - tw - 8
            pill = QRect(tx, ty, tw, th)
            p.setBrush(QColor(15, 23, 42, 215))
            p.setPen(QPen(QColor(148, 163, 184, 90), 1))
            p.drawRoundedRect(pill, 5, 5)
            p.setPen(QColor("#f8fafc"))
            p.drawText(pill, Qt.AlignCenter, dim_text)

        # 顶部居中操作提示（当选区靠近顶部时自动避让）
        if sel.isEmpty() or sel.top() > 54:
            tip = "左键拖动框选要翻译的区域  ·  右键或 Esc 取消"
            f = QFont("Microsoft YaHei UI", 10)
            p.setFont(f)
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(tip) + 28
            th = fm.height() + 12
            tip_rect = QRect((self.width() - tw) // 2, 16, tw, th)
            p.setBrush(QColor(15, 23, 42, 215))
            p.setPen(QPen(QColor(148, 163, 184, 90), 1))
            p.drawRoundedRect(tip_rect, 7, 7)
            p.setPen(QColor("#f8fafc"))
            p.drawText(tip_rect, Qt.AlignCenter, tip)

        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self._finish_cancel()
            return
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._origin = event.position().toPoint()
            self._current = self._origin
            self._selection = QRect(self._origin, self._origin)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._current = event.position().toPoint()
            self._selection = QRect(self._origin, self._current).normalized()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            sel = QRect(self._origin, event.position().toPoint()).normalized().intersected(self.rect())
            if sel.width() < 8 or sel.height() < 8:
                # 误触极小点击：清空选区允许重新框选
                self._selection = QRect()
                self.update()
                return
            img = self._crop_selection(sel)
            global_rect = QRect(
                self._screen_geo.topLeft() + sel.topLeft(),
                sel.size(),
            )
            self._finished = True
            self.hide()
            if img.isNull():
                self.cancelled.emit()
            else:
                self.captured.emit(img, global_rect)
            self.close()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._finish_cancel()
            return
        super().keyPressEvent(event)


class SnipTranslateWorker(QThread):
    """截图浮窗专用异步管线：离线 OCR 识别 → 流式翻译 → 写入历史。"""

    ocr_done = Signal(list, float)  # 识别文本行, OCR 耗时秒
    pair_switched = Signal(tuple, object)  # 自动切换后的 (src, tgt), Translator
    chunk = Signal(list)  # 新完成译文行块
    finished_ok = Signal(str, str, float, int)  # 原文, 译文, 总耗时, 失败段数
    fail = Signal(str)

    def __init__(
        self,
        image_bytes: bytes,
        translator: Translator | None,
        glossary_applier=None,
        *,
        auto_detect: bool = False,
        glossary_enabled: bool = True,
    ) -> None:
        super().__init__()
        self.image_bytes = image_bytes
        self.translator = translator
        self.glossary_applier = glossary_applier
        self.auto_detect = auto_detect
        self.glossary_enabled = glossary_enabled
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def _should_stop(self) -> bool:
        return self._cancelled

    def run(self) -> None:
        try:
            t0 = time.perf_counter()
            lines = ocr.recognize_bytes(self.image_bytes)
            t_ocr = time.perf_counter() - t0
            if self._cancelled:
                return
            self.ocr_done.emit(lines, t_ocr)
            if not lines:
                self.finished_ok.emit("", "", time.perf_counter() - t0, 0)
                return

            src_text = "\n".join(lines)
            translator = self.translator
            applier = self.glossary_applier

            # 自动识别 OCR 文本语种并切换到本机已下载的对应引擎
            if self.auto_detect and translator is not None:
                new_pair = resolve_auto_pair(
                    src_text, translator.pair, downloaded_only=True
                )
                if new_pair is not None and new_pair != translator.pair:
                    try:
                        new_tr = Translator.for_pair(*new_pair)
                        if self._cancelled:
                            return
                        translator = new_tr
                        gkey = f"{new_pair[0].split('_')[0]}>{new_pair[1].split('_')[0]}"
                        applier = glossary.build_applier(gkey) if self.glossary_enabled else None
                        self.pair_switched.emit(new_pair, new_tr)
                    except Exception:
                        pass

            if translator is None:
                self.fail.emit("当前语言引擎仍在加载中，可点下方「主窗编辑」稍后翻译")
                return

            out_lines: list[str] = []
            errors: list[tuple[int, str]] = []
            gen = translator.translate_stream(
                lines,
                chunk_size=12,
                passthrough=make_passthrough(translator.pair[1]),
                should_stop=self._should_stop,
                sentence_split=True,
                join_sep=translator.join_sep,
                split_lang=translator.split_lang,
                errors=errors,
                glossary=applier,
            )
            for block, _d, _t in gen:
                if self._cancelled:
                    return
                out_lines.extend(block)
                self.chunk.emit(block)

            if self._cancelled:
                return

            tgt_text = "\n".join(out_lines)
            total_elapsed = time.perf_counter() - t0
            failed = len({li for li, _ in errors})
            if tgt_text.strip():
                try:
                    history.add(
                        direction=translator.label,
                        source=src_text,
                        target=tgt_text,
                        segments=len(lines),
                        elapsed=total_elapsed,
                        status="完成" if not failed else f"部分完成（{failed} 段失败）",
                    )
                except Exception:
                    pass
            self.finished_ok.emit(src_text, tgt_text, total_elapsed, failed)
        except Exception as exc:
            if not self._cancelled:
                self.fail.emit(str(exc))


class SnipResultPopup(QFrame):
    """选区旁轻量贴边翻译浮窗：默认只展示译文，支持展开原文、复制、钉住、重截与一键送主窗。"""

    open_in_main_requested = Signal(object, str, str)  # QImage, source_text, target_text
    resnip_requested = Signal()

    def __init__(
        self,
        qimg: QImage,
        pair: tuple[str, str] | None,
        anchor_rect: QRect,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("snipPopup")
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        self._qimg = qimg
        self._pair = pair
        self._source_text = ""
        self._target_text = ""
        self._out_lines: list[str] = []
        self._drag_pos: QPoint | None = None
        self._closing_guard = False

        self.resize(420, 230)
        self.setMinimumSize(340, 170)
        self.setMaximumSize(560, 460)

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)

        # ---- 顶部栏（可按住拖动浮窗） ----
        top = QHBoxLayout()
        top.setSpacing(6)

        pair_label = MODEL_CATALOG[pair]["label"] if (pair and pair in MODEL_CATALOG) else "截图翻译"
        self.dir_badge = QLabel(pair_label)
        self.dir_badge.setObjectName("engineBadge")
        top.addWidget(self.dir_badge)

        self.status_label = QLabel("正在识别文字…")
        self.status_label.setObjectName("mutedHint")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top.addWidget(self.status_label, 1)

        self.src_toggle_btn = QPushButton("原文")
        self.src_toggle_btn.setObjectName("miniBtn")
        self.src_toggle_btn.setCheckable(True)
        self.src_toggle_btn.setToolTip("展开或收起 OCR 识别出的原文，便于对照核验")
        self.src_toggle_btn.toggled.connect(self._toggle_source_box)
        top.addWidget(self.src_toggle_btn)

        self.pin_btn = QPushButton("钉住")
        self.pin_btn.setObjectName("miniBtn")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setToolTip("钉住浮窗（未钉住时点击外部自动关闭）")
        top.addWidget(self.pin_btn)

        self.close_btn = QPushButton("关闭")
        self.close_btn.setObjectName("miniBtn")
        self.close_btn.clicked.connect(self.close)
        top.addWidget(self.close_btn)
        v.addLayout(top)

        # ---- 可折叠原文框 ----
        self.src_edit = QPlainTextEdit()
        self.src_edit.setReadOnly(True)
        self.src_edit.setMaximumHeight(86)
        self.src_edit.setPlaceholderText("OCR 识别原文将显示在这里")
        self.src_edit.hide()
        v.addWidget(self.src_edit)

        # ---- 主译文框 ----
        self.tgt_edit = QPlainTextEdit()
        self.tgt_edit.setReadOnly(True)
        self.tgt_edit.setPlaceholderText("正在离线识别并翻译…")
        v.addWidget(self.tgt_edit, 1)

        # ---- 底部操作栏 ----
        bot = QHBoxLayout()
        bot.setSpacing(6)

        self.copy_btn = QPushButton("复制译文")
        self.copy_btn.setObjectName("primaryBtn")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy_target)
        bot.addWidget(self.copy_btn)

        self.copy_img_btn = QPushButton("复制原图")
        self.copy_img_btn.setObjectName("miniBtn")
        self.copy_img_btn.setToolTip("将本次截取的图片复制到系统剪贴板")
        self.copy_img_btn.setEnabled(not self._qimg.isNull())
        self.copy_img_btn.clicked.connect(self._copy_image)
        bot.addWidget(self.copy_img_btn)

        self.resnip_btn = QPushButton("重截")
        self.resnip_btn.setObjectName("miniBtn")
        self.resnip_btn.setToolTip("重新框选屏幕区域进行翻译")
        self.resnip_btn.clicked.connect(self._on_resnip)
        bot.addWidget(self.resnip_btn)

        self.open_main_btn = QPushButton("主窗编辑")
        self.open_main_btn.setObjectName("miniBtn")
        self.open_main_btn.setToolTip("将原图与结果送入主窗口（可查看大图、回译核对与编辑）")
        self.open_main_btn.clicked.connect(self._on_open_main)
        bot.addWidget(self.open_main_btn)

        bot.addStretch(1)
        esc_hint = QLabel("Esc 关闭")
        esc_hint.setObjectName("mutedHint")
        bot.addWidget(esc_hint)
        v.addLayout(bot)

        self.position_near(anchor_rect)

    def position_near(self, anchor_rect: QRect) -> None:
        """把浮窗优先贴在选区下方；空间不足则贴上方，并始终保持在屏幕可用区内。"""
        center = anchor_rect.center() if not anchor_rect.isEmpty() else QCursor.pos()
        screen = QApplication.screenAt(center) or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 720)
        w, h = self.width(), self.height()
        gap = 10

        x = anchor_rect.left()
        y = anchor_rect.bottom() + gap
        if y + h > avail.bottom():
            above_y = anchor_rect.top() - h - gap
            if above_y >= avail.top():
                y = above_y
            else:
                y = max(avail.top(), avail.bottom() - h)

        if x + w > avail.right():
            x = avail.right() - w
        if x < avail.left():
            x = avail.left()
        self.move(x, y)

    # ---- 识别与翻译状态更新 ----

    def on_ocr_done(self, lines: list[str], elapsed: float) -> None:
        self._source_text = "\n".join(lines)
        self.src_edit.setPlainText(self._source_text)
        if not lines:
            self.status_label.setText(f"未识别到文字（{elapsed:.2f}s）")
            self.tgt_edit.setPlainText("未在选区内识别到可翻译的文字，可点「重截」放大框选重试。")
            return
        self.status_label.setText(f"识别 {len(lines)} 行，翻译中…")

    def on_pair_switched(self, pair: tuple[str, str]) -> None:
        self._pair = pair
        if pair in MODEL_CATALOG:
            self.dir_badge.setText(MODEL_CATALOG[pair]["label"])

    def on_chunk(self, block: list[str]) -> None:
        self._out_lines.extend(block)
        self._target_text = "\n".join(self._out_lines)
        self.tgt_edit.setPlainText(self._target_text)
        if self._target_text.strip():
            self.copy_btn.setEnabled(True)

    def on_done(self, src: str, tgt: str, elapsed: float, failed: int) -> None:
        self._source_text = src
        self._target_text = tgt
        if src:
            self.src_edit.setPlainText(src)
        if tgt:
            self.tgt_edit.setPlainText(tgt)
            self.copy_btn.setEnabled(True)
            tail = f" · {failed} 段保留原文" if failed else ""
            self.status_label.setText(f"完成（{elapsed:.2f}s{tail}）")
            # 根据译文长度略微自适应高度（不超过上限）
            doc_lines = max(3, min(11, tgt.count("\n") + 2 + len(tgt) // 36))
            extra = 94 if self.src_toggle_btn.isChecked() else 0
            target_h = max(210, min(420, 128 + doc_lines * 22 + extra))
            if target_h > self.height():
                self.resize(self.width(), target_h)
        elif not src:
            self.status_label.setText(f"未识别到文字（{elapsed:.2f}s）")

    def on_fail(self, msg: str) -> None:
        self.status_label.setText("处理失败")
        self.tgt_edit.setPlainText(f"翻译未完成：{msg}")

    # ---- 交互操作 ----

    def _toggle_source_box(self, checked: bool) -> None:
        self.src_edit.setVisible(checked)
        delta = 92 if checked else -92
        new_h = max(self.minimumHeight(), min(self.maximumHeight(), self.height() + delta))
        self.resize(self.width(), new_h)

    def _copy_target(self) -> None:
        text = self.tgt_edit.toPlainText().strip()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.copy_btn.setText("已复制 ✓")
        QTimer.singleShot(1200, lambda: self.copy_btn.setText("复制译文"))

    def _copy_image(self) -> None:
        if self._qimg.isNull():
            return
        QApplication.clipboard().setImage(self._qimg)
        self.copy_img_btn.setText("已复制 ✓")
        QTimer.singleShot(1200, lambda: self.copy_img_btn.setText("复制原图"))

    def _on_resnip(self) -> None:
        self._closing_guard = True
        self.close()
        self.resnip_requested.emit()

    def _on_open_main(self) -> None:
        self._closing_guard = True
        self.open_in_main_requested.emit(self._qimg, self._source_text, self._target_text)
        self.close()

    # ---- 拖动标题栏、Esc 与点击外部自动关闭 ----

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            if not self.isActiveWindow() and not self.pin_btn.isChecked() and not self._closing_guard:
                QTimer.singleShot(90, self._close_if_inactive)

    def _close_if_inactive(self) -> None:
        if self.isVisible() and not self.isActiveWindow() and not self.pin_btn.isChecked():
            self.close()
