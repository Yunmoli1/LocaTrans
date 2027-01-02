"""自动识别语种并切换引擎专项端到端测试（全隔离临时 data 目录，不污染真实配置与历史）。"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import app as zapp
from engine import Translator, detect_language, resolve_auto_pair
import glossary
import history
import settings
import theme


def wait_until(qt_app: QApplication, cond, timeout: float = 25.0) -> bool:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        qt_app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return bool(cond())


def make_english_card_qimage() -> QImage:
    im = Image.new("RGB", (760, 220), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 40)
    draw.text((30, 80), "The empire must pay its debts.", fill=(17, 24, 39), font=font)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    qimg = QImage()
    qimg.loadFromData(buf.getvalue(), "PNG")
    return qimg


def test_detection_and_policy() -> None:
    cases = [
        ("帝国必须偿还债务。", "zh"),
        ("请问 Transformer 的 self-attention 是什么意思？", "zh"),
        ("打开 https://github.com/Yunmoli1/LocaTrans 看一下说明", "zh"),
        ("The empire must pay its debts.", "en"),
        ("softmax", "en"),
        ("Hello world 你", "en"),
        ("東京タワーは午前九時に開門します。", "ja"),
        ("안녕하세요, 오늘 날씨가 정말 좋습니다.", "ko"),
        ("Привет, это полностью офлайн переводчик.", "ru"),
        ("Bonjour, comment allez-vous ? Je suis très heureux de vous voir.", "fr"),
        ("Das ist ein sehr gutes Buch über künstliche Intelligenz.", "de"),
        ("¿Cómo estás? Este es un proyecto muy útil para todos.", "es"),
        ("1234567890 --- === !!!", None),
        ("   ", None),
    ]
    for txt, expected in cases:
        got = detect_language(txt)
        assert got == expected, f"detect_language({txt!r}) = {got!r}, expected {expected!r}"
    print(f"[1] 8 语种 + 混排 + URL + 符号检测全部命中 ({len(cases)}/{len(cases)}) OK")

    # 策略测试（不依赖本地是否下齐全部模型）
    assert resolve_auto_pair("你好世界", ("en", "zh"), downloaded_only=False) == ("zh", "en")
    assert resolve_auto_pair("Hello world", ("en", "zh"), downloaded_only=False) is None
    assert resolve_auto_pair("你好世界", ("en_nllb", "zh_nllb"), downloaded_only=False) == ("zh_nllb", "en_nllb")
    assert resolve_auto_pair("Hello world", ("en_nllb", "zh_nllb"), downloaded_only=False) is None
    assert resolve_auto_pair("東京タワーです。", ("en", "zh"), downloaded_only=False) == ("ja", "zh")
    assert resolve_auto_pair("你好世界", ("ja", "zh"), downloaded_only=False) == ("zh", "ja")
    assert resolve_auto_pair("Привет мир", ("en", "zh"), downloaded_only=False) == ("ru", "zh")
    assert resolve_auto_pair("Bonjour, je suis étudiant.", ("en", "zh"), downloaded_only=False) == ("fr", "zh")
    assert resolve_auto_pair("Das ist ein großes Haus.", ("en", "zh"), downloaded_only=False) == ("de", "zh")
    assert resolve_auto_pair("Ich liebe dich.", ("en", "zh"), downloaded_only=False) == ("de", "zh")
    assert resolve_auto_pair("Ich liebe dich.", ("de", "zh"), downloaded_only=False) is None
    assert resolve_auto_pair("Hallo", ("de", "zh"), downloaded_only=False) is None
    assert resolve_auto_pair("Merci beaucoup", ("fr", "zh"), downloaded_only=False) is None
    assert resolve_auto_pair("The empire must pay its debts.", ("de", "zh"), downloaded_only=False) == ("en", "zh")
    assert resolve_auto_pair("¿Cómo estás hoy?", ("en", "zh"), downloaded_only=False) == ("es", "zh")

    # 未下载时绝不强行切到未下载模型
    orig_is_dl = Translator.is_downloaded
    try:
        Translator.is_downloaded = classmethod(lambda cls, s, t: (s, t) in {("en", "zh"), ("zh", "en")})
        assert resolve_auto_pair("Привет мир", ("en", "zh"), downloaded_only=True) is None
        assert resolve_auto_pair("你好世界", ("en", "zh"), downloaded_only=True) == ("zh", "en")
    finally:
        Translator.is_downloaded = orig_is_dl
    print("[2] 目标方向决策（双向同族保留 / 外语切中文 / 仅切已下载）OK")


def test_gui_and_snip() -> None:
    qt_app = QApplication.instance() or QApplication(sys.argv)
    theme.apply_theme(qt_app, "dark")

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        history.DB_PATH = td_p / "history.db"
        settings.SETTINGS_PATH = td_p / "settings.json"
        theme.SETTINGS_PATH = settings.SETTINGS_PATH
        glossary.GLOSSARY_PATH = td_p / "glossary.json"

        win = zapp.MainWindow()
        win.show()
        assert wait_until(qt_app, lambda: win.translator is not None and win.pair_worker is None), "engine timeout"
        assert win.current_pair == ("en", "zh")
        assert win.auto_detect_chk.isChecked() is True
        assert win.file_page.auto_detect_chk.isChecked() is True
        # 验证默认窗口宽度下顶部工具栏最右端的「翻 译」按钮完全在窗口内不裁切
        qt_app.processEvents()
        btn_right = win.btn.mapTo(win, win.btn.rect().bottomRight()).x()
        assert btn_right <= win.width(), f"translate button clipped: {btn_right} > {win.width()}"

        # 3. 当前 en->zh，直接输入中文翻译 → 自动切换为 zh->en 并翻出英文
        win.source.setPlainText("帝国必须偿还债务。")
        win._start_translate()
        assert wait_until(
            qt_app,
            lambda: win.pair_worker is None and win.worker is None and bool(win.target.toPlainText().strip()),
            timeout=30.0,
        ), "auto switch zh->en timeout"
        assert win.current_pair == ("zh", "en"), f"expected zh->en, got {win.current_pair}"
        out_en = win.target.toPlainText().strip()
        assert "debt" in out_en.lower() or "empire" in out_en.lower(), out_en
        assert win.file_page.pair_combo.currentData() == "zh>en"
        print(f"[3] 主窗 en->zh 输入中文自动切 zh->en OK: {out_en!r}")

        # 4. 此时在 zh->en，再直接截图一张英文卡片 → 浮窗自动识别切换回 en->zh 并翻出中文
        en_qimg = make_english_card_qimage()
        win._on_snip_captured(en_qimg, QRect(100, 100, 400, 120))
        pop = win._snip_popup
        assert pop is not None
        assert wait_until(
            qt_app,
            lambda: win._snip_worker is None and bool(pop.tgt_edit.toPlainText().strip()),
            timeout=30.0,
        ), "snip auto switch en->zh timeout"
        out_zh = pop.tgt_edit.toPlainText().strip()
        assert "帝国" in out_zh or "债务" in out_zh, out_zh
        assert "英文 → 中文" in pop.dir_badge.text(), pop.dir_badge.text()
        assert win.current_pair == ("en", "zh")
        print(f"[4] 截图浮窗在 zh->en 下截英文自动切回 en->zh OK: {out_zh!r}")

        # 5. 关闭「自动切换」开关 → 双向同步 + 不再自动切换
        win.auto_detect_chk.setChecked(False)
        qt_app.processEvents()
        assert win.file_page.auto_detect_chk.isChecked() is False
        assert settings.load().get("auto_detect_lang") is False
        win.source.setPlainText("这是一段中文文本。")
        win._start_translate()
        assert wait_until(qt_app, lambda: win.worker is None, timeout=20.0)
        assert win.current_pair == ("en", "zh"), "should NOT switch when auto_detect_lang is False"
        print("[5] 关闭「自动切换」双向同步与锁定方向 OK")

        win._quit_app()
        qt_app.processEvents()


def main() -> None:
    test_detection_and_policy()
    test_gui_and_snip()
    print("\n自动识别语种并切换引擎专项测试全部通过 [OK]")


if __name__ == "__main__":
    main()
