"""全局屏幕框选截图翻译端到端测试（隔离临时 data 目录，不污染真实配置与历史）。"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

import app as zapp
import glossary
import history
import settings
import snipper
import theme


def wait_until(qt_app: QApplication, cond, timeout: float = 25.0) -> bool:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        qt_app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return bool(cond())


def make_hidpi_desktop_pixmap() -> tuple[QPixmap, QRect]:
    """用 Pillow + 系统字体构造 2400x1440 物理像素底图（模拟 150% DPI 的 1600x960 逻辑屏幕）。"""
    import io
    from PIL import Image, ImageDraw, ImageFont

    log_geo = QRect(0, 0, 1600, 960)
    im = Image.new("RGB", (2400, 1440), (15, 23, 42))
    draw = ImageDraw.Draw(im)
    # 在逻辑区域 (200, 200, 520, 180) -> 物理区域 (300, 300, 780, 270) 绘制清晰英文白底卡片
    draw.rectangle([300, 300, 1080, 570], fill=(255, 255, 255))
    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 44)
    draw.text((335, 405), "The empire must pay its debts.", fill=(17, 24, 39), font=font)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    pm = QPixmap()
    pm.loadFromData(buf.getvalue(), "PNG")
    return pm, log_geo


def main() -> None:
    shot_env = os.environ.get("ZTRANSLATE_SHOT_DIR", "").strip()
    shot_dir = Path(shot_env) if shot_env else Path(tempfile.gettempdir()) / "ztranslate_ui_shots"
    shot_dir.mkdir(parents=True, exist_ok=True)

    qt_app = QApplication.instance() or QApplication(sys.argv)
    theme.apply_theme(qt_app, "dark")

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        history.DB_PATH = td_p / "history.db"
        settings.SETTINGS_PATH = td_p / "settings.json"
        glossary.GLOSSARY_PATH = td_p / "glossary.json"

        # 1. 高 DPI 框选遮罩裁剪 & 取消测试
        desktop_pm, log_geo = make_hidpi_desktop_pixmap()
        got_cap: list[tuple] = []
        got_cancel: list[bool] = []

        ov = snipper.ScreenSnipperOverlay(
            override_pixmap=desktop_pm, override_geometry=log_geo
        )
        ov.captured.connect(lambda img, rect: got_cap.append((img, rect)))
        ov.cancelled.connect(lambda: got_cancel.append(True))
        ov.start()
        qt_app.processEvents()

        # 误触极小点击 (< 8px) 不应触发截取或关闭
        p_small1 = QPointF(100, 100)
        p_small2 = QPointF(103, 102)
        QApplication.sendEvent(ov, QMouseEvent(QEvent.MouseButtonPress, p_small1, p_small1, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        QApplication.sendEvent(ov, QMouseEvent(QEvent.MouseMove, p_small2, p_small2, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        QApplication.sendEvent(ov, QMouseEvent(QEvent.MouseButtonRelease, p_small2, p_small2, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
        qt_app.processEvents()
        assert not got_cap and not got_cancel, "tiny click should not finish overlay"

        # 正常拖拽框选逻辑区域 (200, 200) -> (720, 380)
        p1 = QPointF(200, 200)
        p2 = QPointF(720, 380)
        QApplication.sendEvent(ov, QMouseEvent(QEvent.MouseButtonPress, p1, p1, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        QApplication.sendEvent(ov, QMouseEvent(QEvent.MouseMove, p2, p2, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        qt_app.processEvents()
        ov.grab().save(str(shot_dir / "snip_overlay_dark.png"))
        QApplication.sendEvent(ov, QMouseEvent(QEvent.MouseButtonRelease, p2, p2, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
        qt_app.processEvents()

        assert len(got_cap) == 1, "expected captured signal"
        cap_img, cap_rect = got_cap[0]
        assert abs(cap_img.width() - 780) <= 4 and abs(cap_img.height() - 270) <= 4, (
            f"HiDPI physical crop mismatch: {cap_img.width()}x{cap_img.height()}"
        )
        assert cap_rect == QRect(200, 200, 521, 181) or abs(cap_rect.width() - 520) <= 2
        print(f"[1] 高 DPI 框选裁剪 OK: {cap_img.width()}x{cap_img.height()} px (逻辑 {cap_rect.width()}x{cap_rect.height()})")

        # 2. 启动 MainWindow 并等待 en->zh 引擎就绪
        win = zapp.MainWindow()
        win.show()
        assert wait_until(qt_app, lambda: win.translator is not None and win.pair_worker is None), "engine load timeout"
        print("[2] 主窗口与翻译引擎就绪 OK")

        # 3. 测试默认 popup 模式：选区旁浮窗 OCR -> 翻译 -> 写历史 -> 展开原文 -> 送主窗
        QApplication.clipboard().clear()
        win._on_snip_captured(cap_img, cap_rect)
        # 默认开启「截图完成后自动放入系统剪贴板」
        clip_img = QApplication.clipboard().image()
        assert not clip_img.isNull() and clip_img.size() == cap_img.size(), (
            f"expected captured image in clipboard, got {clip_img.size()}"
        )
        assert win._snip_popup is not None, "popup should open in default popup mode"
        pop = win._snip_popup
        assert wait_until(qt_app, lambda: win._snip_worker is None and bool(pop.tgt_edit.toPlainText().strip()), timeout=30.0), (
            "popup OCR+translate timeout"
        )
        tgt_out = pop.tgt_edit.toPlainText().strip()
        src_out = pop.src_edit.toPlainText().strip()
        assert "empire" in src_out.lower(), f"unexpected OCR source: {src_out!r}"
        assert "帝国" in tgt_out or "债务" in tgt_out, f"unexpected popup target: {tgt_out!r}"
        assert len(history.search()) >= 1, "snip translation should be recorded in history"

        # 展开原文并截图检查浮窗样式
        pop.src_toggle_btn.click()
        pop.pin_btn.setChecked(True)
        qt_app.processEvents()
        assert pop.src_edit.isVisible()
        pop.grab().save(str(shot_dir / "snip_popup_dark.png"))

        # 测试复制译文 -> 再点「复制原图」恢复图片到剪贴板
        pop.copy_btn.click()
        qt_app.processEvents()
        assert QApplication.clipboard().text().strip() == tgt_out
        pop.copy_img_btn.click()
        qt_app.processEvents()
        clip_img2 = QApplication.clipboard().image()
        assert not clip_img2.isNull() and clip_img2.size() == cap_img.size(), (
            "copy_img_btn should copy captured image to clipboard"
        )
        print(f"[3] 轻量浮窗 自动写剪贴板+OCR+翻译+复制译文/原图+写历史 OK: {src_out!r} -> {tgt_out!r}")

        # 测试「主窗编辑」一键交接
        pop.open_main_btn.click()
        qt_app.processEvents()
        assert win.ocr_preview.isVisible() and win.ocr_preview.has_image()
        assert "empire" in win.source.toPlainText().lower()
        assert win.target.toPlainText().strip() == tgt_out
        print("[4] 浮窗一键「主窗编辑」交接 OK（带原图预览，零重复耗时）")

        # 4. 在设置页切换为 main 模式 + 关闭自动写入剪贴板并验证
        win._on_nav(4)
        qt_app.processEvents()
        win.settings_page.grab().save(str(shot_dir / "settings_snip_dark.png"))
        idx_main = win.settings_page.snip_mode_combo.findData("main")
        assert idx_main >= 0
        win.settings_page.snip_mode_combo.setCurrentIndex(idx_main)
        win.settings_page.snip_copy_img_chk.setChecked(False)
        win.settings_page.save_hk_btn.click()
        qt_app.processEvents()
        assert settings.load().get("snip_mode") == "main"
        assert settings.load().get("snip_copy_image") is False

        QApplication.clipboard().setText("KEEP_ME")
        win.source.setPlainText("")
        win.target.setPlainText("")
        win.ocr_preview.clear_image()
        win._on_snip_captured(cap_img, cap_rect)
        assert QApplication.clipboard().text() == "KEEP_ME", (
            "clipboard should stay untouched when snip_copy_image is False"
        )
        assert win._snip_popup is None or not win._snip_popup.isVisible()
        assert wait_until(
            qt_app,
            lambda: win.ocr_worker is None and win.worker is None and bool(win.target.toPlainText().strip()),
            timeout=30.0,
        ), "main mode OCR+translate timeout"
        assert win.ocr_preview.isVisible() and "截屏区域" in win.ocr_preview.title_label.text()
        assert "帝国" in win.target.toPlainText() or "债务" in win.target.toPlainText()
        print(f"[5] 设置页切换 main 模式直接送主窗翻译 OK: {win.target.toPlainText().strip()!r}")

        win._quit_app()
        qt_app.processEvents()

    print("\n截图框选翻译端到端测试全部通过 [OK]")


if __name__ == "__main__":
    main()
