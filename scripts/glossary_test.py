"""M2-1 术语表专项测试：JSON 持久化 + TSV/CSV/TXT 导入导出 + 锚点规则 + 真实 Opus-MT/NLLB 翻译 + GUI 联动。

全程使用临时目录，不污染真实 data/glossary.json。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import glossary
from engine import Translator, make_passthrough

with tempfile.TemporaryDirectory() as td:
    td_p = Path(td)
    glossary.GLOSSARY_PATH = td_p / "glossary.json"

    # ---- 1. JSON 持久化 & CRUD ----
    assert glossary.is_global_enabled() is True
    assert glossary.upsert_term("en>zh", glossary.Term("Isaure", "伊索尔")) is True
    assert glossary.upsert_term("en>zh", glossary.Term("Isaure", "伊索尔·德恩")) is False  # 覆盖更新
    assert glossary.upsert_term("en>zh", glossary.Term("Isaure", "伊索尔")) is False
    assert glossary.upsert_term("en>zh", glossary.Term("Seventh Ward", "第七区")) is True
    assert glossary.upsert_term("en>zh", glossary.Term("Ward", "区署")) is True
    assert glossary.upsert_term("en>zh", glossary.Term("Bureau", "事务局")) is True
    assert glossary.count_active("en>zh") == 4
    print("[1] JSON 持久化与新增/更新去重 OK")

    # ---- 2. 导入导出（TSV / TXT / CSV / GB18030） ----
    txt_imp = td_p / "terms.txt"
    txt_imp.write_bytes(
        "# 注释行\n"
        "Dorn = 多恩\n"
        "Memory Tithe -> 记忆什一税\n"
        "Bureau\t收税事务局\n".encode("gb18030")
    )
    added, updated = glossary.import_file(txt_imp, "en>zh")
    assert added == 2 and updated == 1, (added, updated)

    tsv_out = td_p / "exported.tsv"
    exported_n = glossary.export_tsv(tsv_out, "en>zh")
    assert exported_n == 6
    assert "Dorn\t多恩" in tsv_out.read_text(encoding="utf-8-sig")

    csv_imp = td_p / "ja.csv"
    csv_imp.write_text("source,target\n机,书桌\n第六区,第六区\n", encoding="utf-8")
    ja_added, _ = glossary.import_file(csv_imp, "ja>zh")
    assert ja_added == 2
    print("[2] TSV/TXT/CSV 导入导出（含 GB18030）OK")

    # ---- 3. 匹配规则（长词优先、词边界防误伤、大小写、精确直出、防泄漏回退） ----
    applier = glossary.build_applier("en>zh")
    assert applier is not None
    # 精确词条直出
    _, _, exact = applier.protect("Isaure")
    assert exact == "伊索尔", exact
    # 长词优先 + 词边界防误伤 ("Award" 不应被 "Ward" 误伤)
    prot, mp, _ = applier.protect("Isaure won an Award in the Seventh Ward.")
    assert "Award" in prot, f"词边界误伤 Award: {prot!r}"
    assert "Seventh Ward" not in prot and "Isaure" not in prot, prot
    assert set(mp.values()) == {"伊索尔", "第七区"}, mp

    # 大小写敏感测试
    cs_app = glossary.GlossaryApplier([glossary.Term("AI", "人工智能", case_sensitive=True)])
    p_hit, m_hit, _ = cs_app.protect("Use AI here.")
    p_miss, m_miss, _ = cs_app.protect("Use ai here.")
    assert m_hit and not m_miss, (p_hit, p_miss)
    print("[3] 匹配规则（长词优先/词边界/大小写/精确直出）OK")

    # ---- 4. 真实 Opus-MT (en→zh) + NLLB (ja→zh) 端到端术语生效 ----
    en_zh = Translator.for_pair("en", "zh")
    s_en = "Isaure worked at the Bureau in the Seventh Ward."
    out_en = en_zh.translate(s_en, glossary=applier)
    assert "伊索尔" in out_en and "收税事务局" in out_en and "第七区" in out_en, out_en
    assert "ZTRM" not in out_en, out_en

    # 流式接口也生效
    stream_outs = [
        ln
        for block, _d, _t in en_zh.translate_stream(
            ["Isaure", s_en],
            passthrough=make_passthrough("zh"),
            sentence_split=True,
            glossary=applier,
        )
        for ln in block
    ]
    assert stream_outs[0] == "伊索尔" and "第七区" in stream_outs[1], stream_outs

    # NLLB 日→中 经典“机→飞机”纠偏
    ja_zh = Translator.for_pair("ja", "zh")
    ja_app = glossary.build_applier("ja>zh")
    out_ja = ja_zh.translate("塔の影が机に落ちていた。", glossary=ja_app)
    assert "书桌" in out_ja and "飞机" not in out_ja and "ZTRM" not in out_ja, out_ja
    print(f"[4] 真实翻译术语生效 OK:\n    en->zh: {out_en}\n    ja->zh: {out_ja}")

    # ---- 5. 模拟锚点丢失时安全回退，不泄漏 ZTRM ----
    orig_raw = en_zh._translate_texts_raw

    def drop_anchor_once(batch_texts: list[str], max_batch_size: int = 32) -> list[str]:
        if any("ZTRM" in s for s in batch_texts):
            return ["模型把锚点吞掉了"] * len(batch_texts)
        return orig_raw(batch_texts, max_batch_size=max_batch_size)

    en_zh._translate_texts_raw = drop_anchor_once  # type: ignore[method-assign]
    try:
        safe_out = en_zh.translate("Mr. Dorn arrived.", glossary=applier)
    finally:
        en_zh._translate_texts_raw = orig_raw  # type: ignore[method-assign]
    assert "ZTRM" not in safe_out and safe_out != "模型把锚点吞掉了", safe_out
    print(f"[5] 锚点异常丢失自动回退重译 OK: {safe_out!r}")

    # ---- 6. GUI 术语表页联动验证 ----
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    import app as app_mod
    import history
    import settings
    import theme

    history.DB_PATH = td_p / "hist.db"
    settings.SETTINGS_PATH = td_p / "settings.json"
    theme.SETTINGS_PATH = td_p / "settings.json"

    qapp = QApplication([])
    qapp.setStyle("Fusion")
    win = app_mod.MainWindow()
    win.show()

    done = {"ok": False}

    def check_gui():
        if win.translator is None or win.pair_worker is not None:
            QTimer.singleShot(150, check_gui)
            return
        try:
            # 进入术语表页（index 3）
            win.nav_buttons["术语表"].click()
            assert win.stack.currentIndex() == 3
            assert win.glossary_page.table.rowCount() == 6
            assert "(6)" in win.glossary_chk.text()
            assert "(6)" in win.file_page.glossary_chk.text()

            # 通过界面新增一条术语
            win.glossary_page.src_edit.setText("Scales")
            win.glossary_page.tgt_edit.setText("天平月")
            win.glossary_page.add_btn.click()
            assert win.glossary_page.table.rowCount() == 7
            assert "(7)" in win.glossary_chk.text()

            # 全局开关同步
            win.glossary_chk.setChecked(False)
            assert not win.file_page.glossary_chk.isChecked()
            assert not win.glossary_page.enable_chk.isChecked()
            assert glossary.is_global_enabled() is False

            win.glossary_page.enable_chk.setChecked(True)
            assert win.glossary_chk.isChecked()
            assert win.file_page.glossary_chk.isChecked()
            print("[6] GUI 术语表页 CRUD 与三页开关双向同步 OK")
            done["ok"] = True
            qapp.quit()
        except Exception:
            import traceback
            traceback.print_exc()
            os._exit(1)

    QTimer.singleShot(150, check_gui)
    QTimer.singleShot(30_000, lambda: (print("TIMEOUT"), os._exit(1)))
    qapp.exec()
    assert done["ok"]

print("\nM2-1 术语表专项测试全部通过 [OK]")
