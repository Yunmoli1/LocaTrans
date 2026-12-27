"""M1.13 冒烟测试：离屏验证主流程（使用临时历史库与设置文件，不污染真实数据）。

链路: 引擎就绪 → 混合文本翻译（中文行透传）→ 同文重翻验证去重（只留一条）
      → 2000 行翻译中途停止 → 中断记录 → 置顶切换 → 导航侧边栏/记录页/主题切换
      → 语言对双向同步与切换
"""
import atexit
import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import app as app_mod
import glossary
import history
import settings
import theme
from engine import is_mostly_cjk

_TMP_DIR = tempfile.TemporaryDirectory()
atexit.register(_TMP_DIR.cleanup)
history.DB_PATH = Path(_TMP_DIR.name) / "smoke_history.db"
theme.SETTINGS_PATH = Path(_TMP_DIR.name) / "smoke_settings.json"
settings.SETTINGS_PATH = theme.SETTINGS_PATH
glossary.GLOSSARY_PATH = Path(_TMP_DIR.name) / "smoke_glossary.json"

app = QApplication([])
win = app_mod.MainWindow()
win.show()

state = {"step": 0}
SAMPLE = (
    "The empire must pay its debts.\n"
    "这是已经存在的中文句子。\n"
    "------------------------------ ==================\n"
    "Somebody had to knock on the doors.\n"
    "It was the third day of Scales."
)


def fail(msg: str) -> None:
    print(f"测试失败: {msg}")
    print("状态栏 =", win.statusBar().currentMessage())
    os._exit(1)


def check() -> None:
    try:
        step = state["step"]

        if step == 0:
            if win.translator is not None:  # 引擎就绪
                print("[1] 引擎就绪")
                win.source.setPlainText(SAMPLE)
                win._start_translate()
                state["step"] = 1

        elif step == 1:
            if win.worker is None:  # 第一次翻译结束
                out = win.target.toPlainText()
                if "这是已经存在的中文句子。" not in out:
                    fail(f"中文行未被透传: {out!r}")
                if "------------------------------ ==================" not in out:
                    fail(f"纯符号分隔线未被透传: {out!r}")
                recs = history.search("knock on the doors")
                if not recs or recs[0]["status"] != "完成":
                    fail(f"完成记录未落库: {recs[:1]}")
                print("[2] 流式+透传(中文/分隔线)+历史落库 OK |", win.statusBar().currentMessage())
                # 同文重翻 → 验证去重
                win._start_translate()
                state["step"] = 2

        elif step == 2:
            if win.worker is None:  # 第二次（同内容）翻译结束
                # 用本样例独有的分隔线做指纹：同文重翻后应仍只有 1 条
                recs = history.search("------------------------------ ==================")
                if len(recs) != 1:
                    fail(f"去重失败: 相同内容存在 {len(recs)} 条记录")
                print("[3] 同文重翻去重 OK: 记录仍为 1 条")
                # 中断测试（2000 行足够长，确保有中断窗口）
                win.source.setPlainText(
                    "\n".join(f"Test line number {i}." for i in range(2000))
                )
                win._start_translate()
                state["step"] = 3

        elif step == 3:
            if win.worker is not None and win.target.toPlainText().strip():
                win._on_btn()  # 第一块已上屏 → 立即停止
                state["step"] = 4

        elif step == 4:
            if win.worker is None:  # 停止完成
                out_lines = [l for l in win.target.toPlainText().splitlines() if l.strip()]
                msg = win.statusBar().currentMessage()
                if "已中断" not in msg:
                    fail(f"状态栏未显示中断: {msg}")
                # 中断后未翻译的行保留英文原文，统计还剩多少行未翻
                untranslated = [l for l in out_lines if not is_mostly_cjk(l)]
                if not untranslated:
                    fail("全部行都已翻译, 停止无效")
                recs = history.search("Test line number")
                if not recs or recs[0]["status"] != "已中断":
                    fail(f"中断记录未落库: {recs[:1]}")
                print(
                    f"[4] 中断 OK: 译出 {len(out_lines) - len(untranslated)}/2000 行,"
                    f" {len(untranslated)} 行保留原文 | {msg}"
                )

                win.pin_btn.setChecked(True)
                if win.pin_btn.text() != "已置顶":
                    fail("置顶按钮状态未更新")

                # 导航式侧边栏：文件翻译页 + 翻译记录页
                win.nav_buttons["文件翻译"].click()
                if win.stack.currentIndex() != 1:
                    fail("导航未切换到文件翻译页")
                win.nav_buttons["翻译记录"].click()
                if win.stack.currentIndex() != 2:
                    fail("导航未切换到记录页")
                if win.history_view.listw.count() < 2:
                    fail("记录页列表记录数不足")
                # 载入源文 → 应回到翻译页
                win.history_view.load_src_btn.click()
                if win.stack.currentIndex() != 0:
                    fail("载入后未跳回翻译页")
                print("[5] 置顶切换 + 侧边栏导航/记录页/回填跳转 OK")

                # NLLB 语言对应在目录中，后缀与实际下载状态一致
                nllb_idx = win.pair_combo.findData("ja>zh")
                if nllb_idx < 0:
                    fail("下拉框缺少 NLLB 日→中 语言对")
                from engine import Translator as _T
                expected = "" if _T.is_downloaded("ja", "zh") else "（未下载）"
                if win.pair_combo.itemText(nllb_idx) != "日文 → 中文 (NLLB)" + expected:
                    fail(f"NLLB 条目后缀与实际状态不符: {win.pair_combo.itemText(nllb_idx)!r}")
                print(f"[5.5] NLLB 语言对条目 OK（状态标注一致: {expected or '已下载'}）")

                # 语言对切换：切到 中文→英文（权重应已下载）
                idx = win.pair_combo.findData("zh>en")
                if idx < 0:
                    fail("下拉框缺少 zh→en 语言对")
                win.pair_combo.setCurrentIndex(idx)
                state["step"] = 6

        elif step == 6:
            if ("zh", "en") in win.translators and win.pair_worker is None:
                if win.translator.pair != ("zh", "en"):
                    fail(f"当前引擎不是 zh→en: {win.translator.pair}")
                if not win.pair_combo.isEnabled():
                    fail("切换完成后下拉框未恢复可用")
                print(f"[6] 语言对切换 OK: 当前引擎 = {win.translator.label}")
                print("M1.10 冒烟测试通过 [OK]")
                app.quit()
    except Exception as exc:
        fail(f"异常: {exc}")


timer = QTimer()
timer.timeout.connect(check)
timer.start(100)
QTimer.singleShot(90_000, lambda: fail("超时"))
app.exec()
