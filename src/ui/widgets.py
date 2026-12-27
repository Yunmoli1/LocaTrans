"""可复用界面控件：图片粘贴原文框、拖拽缩放看图器、原图预览条、文件拖拽列表。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import formats
import ocr
import theme


class SourcePlainTextEdit(QPlainTextEdit):
    """支持直接 Ctrl+V 粘贴截图或拖入图片触发 OCR 翻译的原文输入框。"""

    image_pasted = Signal(object)  # QImage
    image_file_dropped = Signal(object)  # Path

    def canInsertFromMimeData(self, source) -> bool:
        if source.hasImage():
            return True
        if source.hasUrls():
            for url in source.urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in ocr.IMAGE_EXTS:
                    return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source) -> None:
        if source.hasImage():
            img_data = source.imageData()
            qimg = img_data if isinstance(img_data, QImage) else QImage(img_data)
            if not qimg.isNull():
                self.image_pasted.emit(qimg)
                return
        if source.hasUrls():
            for url in source.urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.suffix.lower() in ocr.IMAGE_EXTS:
                        self.image_file_dropped.emit(p)
                        return
        super().insertFromMimeData(source)


def _load_pixmap_safe(path: Path) -> QPixmap:
    """通过字节流加载图片为 QPixmap，兼容任意中文路径与常见格式。"""
    try:
        qimg = QImage.fromData(Path(path).read_bytes())
        if not qimg.isNull():
            return QPixmap.fromImage(qimg)
    except Exception:
        pass
    return QPixmap()


class _ClickableThumb(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class _PanScrollArea(QScrollArea):
    """支持鼠标左键拖拽平移、滚轮缩放信号与双击切换的图片滚动视口。"""

    wheel_zoom = Signal(int, object)  # angleDelta().y(), viewport QPointF
    double_clicked = Signal(object)  # viewport QPointF

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dragging = False
        self._drag_origin = QPointF()
        self._scroll_origin = (0, 0)

    def _can_pan(self) -> bool:
        return (
            self.horizontalScrollBar().maximum() > 0
            or self.verticalScrollBar().maximum() > 0
        )

    def update_pan_cursor(self) -> None:
        if self._dragging:
            self.viewport().setCursor(Qt.ClosedHandCursor)
        elif self._can_pan():
            self.viewport().setCursor(Qt.OpenHandCursor)
        else:
            self.viewport().unsetCursor()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_pan_cursor()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._can_pan():
            self._dragging = True
            self._drag_origin = event.position()
            self._scroll_origin = (
                self.horizontalScrollBar().value(),
                self.verticalScrollBar().value(),
            )
            self.update_pan_cursor()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            delta = event.position() - self._drag_origin
            self.horizontalScrollBar().setValue(self._scroll_origin[0] - int(delta.x()))
            self.verticalScrollBar().setValue(self._scroll_origin[1] - int(delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.update_pan_cursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit(QPointF(event.position()))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta != 0 and not (event.modifiers() & Qt.ShiftModifier):
            self.wheel_zoom.emit(delta, QPointF(event.position()))
            event.accept()
            return
        super().wheelEvent(event)


class ImageViewerDialog(QDialog):
    """独立高清原图查看窗：支持左键拖拽平移、以鼠标为中心滚轮缩放、1:1/适应宽度/适应窗口与双击切换。"""

    def __init__(self, pixmap: QPixmap, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap = pixmap
        self._title = title
        self._scale = 1.0

        self.setWindowTitle(f"原图预览 - {title} ({pixmap.width()}×{pixmap.height()})")
        self.resize(920, 660)
        self.setMinimumSize(480, 340)

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 12)
        v.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("topBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 6, 10, 6)
        bl.setSpacing(6)

        self.info_label = QLabel("")
        self.info_label.setObjectName("mutedHint")
        self.info_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.info_label.setToolTip(f"{title} ({pixmap.width()} × {pixmap.height()} px)")
        bl.addWidget(self.info_label, 1)

        zoom_out = QPushButton("缩小")
        zoom_out.setObjectName("miniBtn")
        zoom_out.clicked.connect(lambda: self._set_scale(self._scale / 1.25))
        zoom_in = QPushButton("放大")
        zoom_in.setObjectName("miniBtn")
        zoom_in.clicked.connect(lambda: self._set_scale(self._scale * 1.25))
        actual_btn = QPushButton("1:1 原尺寸")
        actual_btn.setObjectName("miniBtn")
        actual_btn.clicked.connect(lambda: self._set_scale(1.0))
        fit_w_btn = QPushButton("适应宽度")
        fit_w_btn.setObjectName("miniBtn")
        fit_w_btn.setToolTip("按窗口宽度缩放，适合上下拖动浏览长图")
        fit_w_btn.clicked.connect(self._fit_width)
        fit_btn = QPushButton("适应窗口")
        fit_btn.setObjectName("miniBtn")
        fit_btn.clicked.connect(self._fit_window)
        for b in (zoom_out, zoom_in, actual_btn, fit_w_btn, fit_btn):
            bl.addWidget(b)
        v.addWidget(bar)

        self.scroll = _PanScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignCenter)
        self.scroll.wheel_zoom.connect(self._on_wheel_zoom)
        self.scroll.double_clicked.connect(self._on_double_click)
        self.img_label = QLabel()
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.scroll.setWidget(self.img_label)
        v.addWidget(self.scroll, 1)

        QTimer.singleShot(0, self._fit_window)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        win = self.parent()
        is_dark = getattr(win, "current_theme", theme.load_saved_theme()) == "dark"
        theme.set_windows_titlebar_dark(self, is_dark)

    def _fit_scale_value(self) -> float:
        if self._pixmap.isNull():
            return 1.0
        vw = max(200, self.scroll.viewport().width() - 16)
        vh = max(200, self.scroll.viewport().height() - 16)
        return min(vw / self._pixmap.width(), vh / self._pixmap.height(), 1.0)

    def _fit_window(self) -> None:
        if self._pixmap.isNull():
            return
        self._set_scale(self._fit_scale_value())

    def _fit_width(self) -> None:
        if self._pixmap.isNull():
            return
        vw = max(200, self.scroll.viewport().width() - 24)
        self._set_scale(vw / self._pixmap.width())
        self.scroll.verticalScrollBar().setValue(0)

    def _set_scale(self, factor: float, anchor_vp: QPointF | None = None) -> None:
        if self._pixmap.isNull():
            return
        old_w = max(1, self.img_label.width())
        old_h = max(1, self.img_label.height())
        hbar = self.scroll.horizontalScrollBar()
        vbar = self.scroll.verticalScrollBar()

        # 记录缩放前锚点在图片上的相对比例（默认以视口中心为锚点）
        # 注意：img_label.pos() 已包含滚动偏移（滚动时为负值，居中时为正值）
        vp = self.scroll.viewport()
        if anchor_vp is None:
            anchor_vp = QPointF(vp.width() / 2.0, vp.height() / 2.0)
        rel_x = (anchor_vp.x() - self.img_label.x()) / old_w
        rel_y = (anchor_vp.y() - self.img_label.y()) / old_h
        rel_x = max(0.0, min(1.0, rel_x))
        rel_y = max(0.0, min(1.0, rel_y))

        self._scale = max(0.15, min(5.0, factor))
        w = max(1, int(self._pixmap.width() * self._scale))
        h = max(1, int(self._pixmap.height() * self._scale))
        scaled = self._pixmap.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.img_label.setPixmap(scaled)
        self.img_label.resize(scaled.size())

        # 让滚动条重新计算范围后，尽量把原锚点固定在鼠标原位
        QApplication.processEvents()
        hbar.setValue(int(round(rel_x * scaled.width() - anchor_vp.x())))
        vbar.setValue(int(round(rel_y * scaled.height() - anchor_vp.y())))
        self.scroll.update_pan_cursor()

        short_title = (
            self._title if len(self._title) <= 24 else f"{self._title[:21]}..."
        )
        self.info_label.setText(
            f"{short_title} · {self._pixmap.width()}×{self._pixmap.height()}"
            f" · {int(round(self._scale * 100))}%（滚轮缩放 · 拖动浏览 · 双击切换）"
        )

    def _on_wheel_zoom(self, delta: int, vp_pos: QPointF) -> None:
        factor = self._scale * 1.15 if delta > 0 else self._scale / 1.15
        self._set_scale(factor, anchor_vp=vp_pos)

    def _on_double_click(self, vp_pos: QPointF) -> None:
        fit = self._fit_scale_value()
        if abs(self._scale - fit) < 0.05 and fit < 0.98:
            self._set_scale(1.0, anchor_vp=vp_pos)
        else:
            self._fit_window()


class ImagePreviewStrip(QFrame):
    """紧凑原图预览栏：平时隐藏零干扰，支持收起/重新展开与独立关闭。"""

    def __init__(self, *, closable: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("topBar")
        self._pixmap = QPixmap()
        self._title = ""
        self._collapsed = False

        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(8, 6, 8, 6)
        self._lay.setSpacing(10)

        self.thumb = _ClickableThumb()
        self.thumb.setObjectName("imgThumb")
        self.thumb.setFixedSize(116, 66)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setCursor(Qt.PointingHandCursor)
        self.thumb.setToolTip("点击查看高清原图")
        self.thumb.clicked.connect(self.open_viewer)
        self._lay.addWidget(self.thumb)

        info_v = QVBoxLayout()
        info_v.setContentsMargins(0, 0, 0, 0)
        info_v.setSpacing(3)
        info_v.setAlignment(Qt.AlignVCenter)
        self.title_label = QLabel("原图预览")
        self.title_label.setObjectName("paneTitle")
        self.title_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        info_v.addWidget(self.title_label)
        self.sub_label = QLabel("")
        self.sub_label.setObjectName("mutedHint")
        self.sub_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        info_v.addWidget(self.sub_label)
        self._lay.addLayout(info_v, 1)

        self.view_btn = QPushButton("查看大图")
        self.view_btn.setObjectName("miniBtn")
        self.view_btn.clicked.connect(self.open_viewer)
        self._lay.addWidget(self.view_btn)

        self.toggle_btn = QPushButton("收起")
        self.toggle_btn.setObjectName("miniBtn")
        self.toggle_btn.setToolTip("收起缩略图以节省空间（可随时重新展开）")
        self.toggle_btn.clicked.connect(self.toggle_collapsed)
        self._lay.addWidget(self.toggle_btn)

        self.close_btn: QPushButton | None = None
        if closable:
            self.close_btn = QPushButton("关闭")
            self.close_btn.setObjectName("miniBtn")
            self.close_btn.setToolTip("关闭并移除当前原图预览")
            self.close_btn.clicked.connect(self.clear_image)
            self._lay.addWidget(self.close_btn)

        self.hide()

    def has_image(self) -> bool:
        return not self._pixmap.isNull()

    def is_collapsed(self) -> bool:
        return self._collapsed

    def _refresh_labels(self) -> None:
        if self._pixmap.isNull():
            return
        w, h = self._pixmap.width(), self._pixmap.height()
        if self._collapsed:
            self.title_label.setText(f"原图：{self._title}  ({w} × {h} px)")
        else:
            self.title_label.setText(f"原图：{self._title}")
            self.sub_label.setText(
                f"{w} × {h} px · 点击缩略图或右侧按钮放大核对"
            )

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.thumb.setVisible(not self._collapsed)
        self.sub_label.setVisible(not self._collapsed)
        if self._collapsed:
            self._lay.setContentsMargins(10, 4, 8, 4)
            self.toggle_btn.setText("展开")
            self.toggle_btn.setToolTip("重新展开原图缩略图")
        else:
            self._lay.setContentsMargins(8, 6, 8, 6)
            self.toggle_btn.setText("收起")
            self.toggle_btn.setToolTip("收起缩略图以节省空间（可随时重新展开）")
        self._refresh_labels()

    def toggle_collapsed(self) -> None:
        if self._pixmap.isNull():
            return
        self.set_collapsed(not self._collapsed)

    def set_image(self, pixmap: QPixmap, title: str) -> None:
        if pixmap.isNull():
            self.clear_image()
            return
        self._pixmap = pixmap
        self._title = title
        scaled = pixmap.scaled(
            self.thumb.width() - 6,
            self.thumb.height() - 6,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        self.thumb.setPixmap(scaled)
        self.set_collapsed(False)
        self.show()

    def clear_image(self) -> None:
        self._pixmap = QPixmap()
        self._title = ""
        self._collapsed = False
        self.thumb.clear()
        self.hide()

    def open_viewer(self) -> None:
        if self._pixmap.isNull():
            return
        dlg = ImageViewerDialog(self._pixmap, self._title, self.window())
        dlg.exec()


class DropList(QListWidget):
    """支持拖拽文件与文件夹的列表。"""

    files_dropped = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            paths: list[Path] = []
            for url in event.mimeData().urls():
                if not url.isLocalFile():
                    continue
                p = Path(url.toLocalFile())
                if p.is_dir():
                    for child in sorted(p.rglob("*")):
                        if (
                            child.is_file()
                            and child.suffix.lower() in formats.SUPPORTED_EXTS
                            and not child.stem.endswith(".translated")
                        ):
                            paths.append(child)
                elif p.suffix.lower() in formats.SUPPORTED_EXTS:
                    paths.append(p)
            if paths:
                self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)
