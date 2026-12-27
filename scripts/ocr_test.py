"""M3-4 离线图片 OCR 端到端测试：中文路径图片文件翻译 + 截图粘贴自动 OCR 翻译链路。

全程使用临时目录，不污染真实 data/。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw, ImageFont

import formats
import ocr
from engine import Translator, is_mostly_cjk, make_passthrough


def make_test_image(path: Path) -> None:
    img = Image.new("RGB", (680, 180), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 28)
    except Exception:
        font = ImageFont.load_default()
    draw.text((30, 30), "The empire must pay its debts.", fill="black", font=font)
    draw.text((30, 100), "这是已有的中文标题", fill="black", font=font)
    img.save(str(path), format="PNG")


with tempfile.TemporaryDirectory() as td:
    td_p = Path(td)
    # 故意用中文文件名，验证不踩 OpenCV 中文路径坑
    img_path = td_p / "测试图片_截图.png"
    make_test_image(img_path)

    # ---- 1. formats.load(图片) → 翻译 → .translated.txt ----
    sf = formats.load(img_path)
    assert sf.kind == "image" and len(sf.units) >= 2, sf.units
    assert any("empire" in u.text.lower() for u in sf.units), sf.units

    engine = Translator.for_pair("en", "zh")
    passthrough = make_passthrough("zh")
    trans: list[str] = []
    for block, _d, _t in engine.translate_stream(
        [u.text for u in sf.units],
        passthrough=passthrough,
        sentence_split=True,
        join_sep=engine.join_sep,
        split_lang=engine.split_lang,
    ):
        trans.extend(block)
    out_img = formats.rebuild(sf, trans, formats.resolve_out_path(img_path), bilingual=True)
    assert out_img.suffix == ".png", out_img
    assert out_img.exists() and out_img.stat().st_size > 1000
    # 再次对输出双语对比图执行 OCR 核验译文确实清晰嵌回原图
    re_ocr = "\n".join(ocr.recognize_file(out_img))
    assert ("债务" in re_ocr or "债" in re_ocr) and "中文标题" in re_ocr, re_ocr
    pv_img = formats.preview_text(out_img)
    assert "保真译图" in pv_img
    print(f"[1] 中文路径图片文件 OCR → 原图嵌字回写 → {out_img.name} OK:\n{re_ocr}")

    # ---- 2. GUI 离屏测试：剪贴板/粘贴截图 → 自动 OCR → 自动翻译上屏 ----
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    import app as app_mod
    import glossary
    import history
    import settings
    import theme

    history.DB_PATH = td_p / "h.db"
    theme.SETTINGS_PATH = td_p / "s.json"
    settings.SETTINGS_PATH = theme.SETTINGS_PATH
    glossary.GLOSSARY_PATH = td_p / "g.json"

    qapp = QApplication([])
    qapp.setStyle("Fusion")
    win = app_mod.MainWindow()
    win.show()

    state = {"step": 0, "ok": False}

    def tick():
        try:
            if state["step"] == 0 and win.translator is not None and win.pair_worker is None:
                qimg = QImage(str(img_path))
                assert not qimg.isNull()
                win._start_ocr_qimage(qimg)
                state["step"] = 1
            elif (
                state["step"] == 1
                and win.ocr_worker is None
                and win.worker is None
                and win.target.toPlainText().strip()
            ):
                src_out = win.source.toPlainText()
                tgt_out = win.target.toPlainText()
                assert "empire" in src_out.lower(), src_out
                assert is_mostly_cjk(tgt_out) and ("债务" in tgt_out or "债" in tgt_out), tgt_out
                print(f"[2] GUI 截图 OCR → 自动填充原文 → 自动翻译上屏 OK: {tgt_out.splitlines()!r}")
                state["ok"] = True
                qapp.quit()
        except Exception as exc:
            print("OCR GUI TEST FAILED:", exc)
            os._exit(1)

    t = QTimer()
    t.timeout.connect(tick)
    t.start(150)
    QTimer.singleShot(30_000, lambda: (print("TIMEOUT"), os._exit(1)))
    qapp.exec()
    assert state["ok"]

print("\nM3-4 离线图片 OCR 端到端测试全部通过 [OK]")
