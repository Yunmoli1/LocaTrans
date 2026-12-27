"""M1 冒烟测试：离屏运行 GUI，自动验证完整翻译链路。

QT_QPA_PLATFORM=offscreen 下跑通:
  窗口构造 → 引擎后台加载 → 触发翻译 → 译文输出到右侧文本框
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import app as app_mod

SOURCE = "Hello world.\nOffline translation keeps your data private."

app = QApplication([])
win = app_mod.MainWindow()
win.show()

state = {"triggered": False}


def poll() -> None:
    if state["triggered"]:
        text = win.target.toPlainText().strip()
        if text:
            print("译文输出:")
            print(text)
            print("\nM1 冒烟测试通过 [OK]")
            app.quit()
        return
    if win.translator is not None:  # 引擎就绪，注入文本并触发
        win.source.setPlainText(SOURCE)
        win.on_translate_called = None
        win._on_translate()
        state["triggered"] = True


def timeout() -> None:
    print("超时失败: 状态 =", {
        "translator_ready": win.translator is not None,
        "triggered": state["triggered"],
        "output": win.target.toPlainText()[:100],
        "status": win.statusBar().currentMessage(),
    })
    app.quit()
    os._exit(1)


timer = QTimer()
timer.timeout.connect(poll)
timer.start(200)
QTimer.singleShot(60_000, timeout)
app.exec()
