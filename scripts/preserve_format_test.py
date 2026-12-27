"""原格式保真回写专项验收测试：
  1. DOCX 行内图片保护（文字与内嵌图片在同一段落内，翻译回写后图片完好无损）
  2. 原生 PDF 保真回写（嵌入真实图片 + 彩色标题栏 + 表格线 + 正文），同时验证单语与左右并排双语对照 PDF
  3. 扫描版纯图 PDF 回写（无文本层，自动 OCR 定位并采样背景色覆盖回填）
  4. 图片原图嵌字回写（纯色底 + 渐变复杂底混合场景，单语译图 + 左右双语对比图）
  同时输出渲染样张到 scratch 目录供视觉核验。
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pymupdf
from PIL import Image, ImageDraw, ImageFont
from docx import Document
from docx.shared import Inches

from engine import Translator, make_passthrough
import formats
import ocr

_SHOT_ENV = os.environ.get("ZTRANSLATE_SHOT_DIR", "").strip()
SHOT_DIR = Path(_SHOT_ENV) if _SHOT_ENV else Path(tempfile.gettempdir()) / "ztranslate_ui_shots"
SHOT_DIR.mkdir(parents=True, exist_ok=True)


def make_badge_png_bytes() -> bytes:
    im = Image.new("RGB", (240, 140), (37, 99, 235))
    d = ImageDraw.Draw(im)
    d.ellipse([20, 20, 120, 120], fill=(250, 204, 21))
    d.rectangle([140, 35, 220, 105], fill=(16, 185, 129))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def translate_sf(tr: Translator, sf: formats.SourceFile) -> list[str]:
    out: list[str] = []
    for block, _d, _t in tr.translate_stream(
        [u.text for u in sf.units],
        passthrough=make_passthrough("zh"),
        sentence_split=True,
        join_sep=tr.join_sep,
        split_lang=tr.split_lang,
    ):
        out.extend(block)
    return out


def main() -> None:
    tr = Translator.for_pair("en", "zh")
    badge_bytes = make_badge_png_bytes()

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        badge_path = td_p / "badge.png"
        badge_path.write_bytes(badge_bytes)

        # ---- 1. DOCX 段落内行内图零误删保护 ----
        docx_in = td_p / "inline_img.docx"
        doc = Document()
        p = doc.add_paragraph()
        r1 = p.add_run("The empire must pay its debts. ")
        r1.bold = True
        r_pic = p.add_run()
        r_pic.add_picture(str(badge_path), width=Inches(1.2))
        p.add_run(" More details follow.")
        doc.save(str(docx_in))

        sf_d = formats.load(docx_in)
        out_d = formats.rebuild(sf_d, translate_sf(tr, sf_d), formats.resolve_out_path(docx_in), bilingual=False)
        d2 = Document(str(out_d))
        assert len(d2.inline_shapes) == 1, f"行内图片丢失! inline_shapes={len(d2.inline_shapes)}"
        p2_txt = d2.paragraphs[0].text
        assert "帝国" in p2_txt or "债务" in p2_txt, p2_txt
        assert any(r.bold for r in d2.paragraphs[0].runs if r.text.strip()), "粗体样式应保留"
        print(f"[1] DOCX 行内图保护 OK: inline_shapes=1, text={p2_txt!r}")

        # ---- 2. 原生 PDF（含彩色标题栏 + 嵌入图片 + 矢量表格线 + 双栏段落） ----
        pdf_in = td_p / "rich_report.pdf"
        pdoc = pymupdf.open()
        pg = pdoc.new_page(width=595, height=440)
        # 顶部深蓝底板 + 白字标题
        pg.draw_rect(pymupdf.Rect(30, 24, 565, 76), color=None, fill=(0.12, 0.25, 0.55))
        pg.insert_text((46, 56), "Quarterly Financial Report", fontsize=20, color=(1, 1, 1))
        # 左侧段落 + 矢量框线
        pg.draw_rect(pymupdf.Rect(30, 96, 320, 250), color=(0.75, 0.80, 0.88), width=1.2)
        pg.insert_textbox(
            pymupdf.Rect(42, 108, 308, 240),
            "The empire must pay its debts on time.\nAll local processing runs offline without uploading private files.",
            fontsize=11,
            color=(0.08, 0.12, 0.20),
        )
        # 右侧嵌入真实彩色图片
        pg.insert_image(pymupdf.Rect(345, 96, 565, 224), stream=badge_bytes)
        pg.insert_textbox(
            pymupdf.Rect(345, 232, 565, 270),
            "Figure 1: System architecture overview.",
            fontsize=10,
            color=(0.30, 0.36, 0.45),
        )
        pdoc.save(str(pdf_in))
        pdoc.close()

        sf_p = formats.load(pdf_in)
        trans_p = translate_sf(tr, sf_p)

        # 单语原位回写 PDF
        out_pdf_mono = formats.rebuild(sf_p, trans_p, formats.resolve_out_path(pdf_in), bilingual=False)
        assert out_pdf_mono.suffix == ".pdf"
        with pymupdf.open(str(out_pdf_mono)) as d_mono:
            assert len(d_mono) == 1
            imgs = d_mono[0].get_images()
            assert len(imgs) == 1, f"PDF 嵌入图片应完好保留，实际={len(imgs)}"
            pix = d_mono[0].get_pixmap(dpi=150)
            pix.save(str(SHOT_DIR / "pdf_preserved_mono.png"))
            # 检查标题栏蓝底是否完好无白块
            r, g, b = d_mono[0].get_pixmap(dpi=72).pixel(40, 40)[:3]
            assert b > 100 and r < 80, f"标题栏蓝底被涂白了: {(r,g,b)}"
            txt_mono = d_mono[0].get_text()
            assert "帝国" in txt_mono or "债务" in txt_mono, txt_mono
        print(f"[2a] 原生 PDF 单语保真回写 OK: 图片保留=1, 蓝底完好, 体积={out_pdf_mono.stat().st_size//1024}KB")

        # 左右双语对照 PDF
        out_pdf_bi = formats.rebuild(sf_p, trans_p, td_p / "rich_report.bilingual.pdf", bilingual=True)
        with pymupdf.open(str(out_pdf_bi)) as d_bi:
            bi_w = int(d_bi[0].rect.width)
            assert bi_w > 1180, f"双语宽页宽度异常: {bi_w}"
            d_bi[0].get_pixmap(dpi=120).save(str(SHOT_DIR / "pdf_preserved_bilingual.png"))
        print(f"[2b] 原生 PDF 左右双语对照 OK: 页宽={bi_w}pt")

        # ---- 3. 扫描版纯图 PDF 回写 ----
        scan_pdf = td_p / "scanned.pdf"
        scan_img = Image.new("RGB", (800, 320), (248, 250, 252))
        sd = ImageDraw.Draw(scan_img)
        sd.rectangle([40, 40, 220, 220], fill=(16, 185, 129))
        fnt = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 30)
        sd.text((250, 100), "The empire must pay its debts.", fill=(15, 23, 42), font=fnt)
        sbuf = io.BytesIO()
        scan_img.save(sbuf, format="PNG")
        sdoc = pymupdf.open()
        spg = sdoc.new_page(width=400, height=160)
        spg.insert_image(spg.rect, stream=sbuf.getvalue())
        sdoc.save(str(scan_pdf))
        sdoc.close()

        sf_scan = formats.load(scan_pdf)
        assert len(sf_scan.units) >= 1 and sf_scan.payload[0].is_ocr
        out_scan = formats.rebuild(sf_scan, translate_sf(tr, sf_scan), formats.resolve_out_path(scan_pdf), bilingual=False)
        with pymupdf.open(str(out_scan)) as d_sc:
            assert "帝国" in d_sc[0].get_text() or "债务" in d_sc[0].get_text()
            d_sc[0].get_pixmap(dpi=150).save(str(SHOT_DIR / "pdf_scanned_preserved.png"))
        print("[3] 扫描版纯图 PDF OCR 定位 + 背景采样覆盖回写 OK")

        # ---- 4. 图片原图嵌字（纯色卡片 + 渐变底板 + 插图） ----
        poster_in = td_p / "poster.png"
        pim = Image.new("RGB", (760, 420), (255, 255, 255))
        pd = ImageDraw.Draw(pim)
        # 顶部渐变横幅（测试 OpenCV TELEA 修复）
        for y in range(0, 110):
            c_r = int(30 + y * 0.4)
            c_g = int(64 + y * 0.5)
            c_b = int(175 - y * 0.2)
            pd.line([(0, y), (760, y)], fill=(c_r, c_g, c_b))
        f_title = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 34)
        f_body = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 28)
        pd.text((36, 36), "Local Offline Translation", fill=(255, 255, 255), font=f_title)
        # 左侧白底正文（测试纯色中位数填充）
        pd.text((36, 170), "The empire must pay its debts.", fill=(17, 24, 39), font=f_body)
        # 右侧插图（绝不能被误伤）
        pim.paste(Image.open(io.BytesIO(badge_bytes)), (480, 150))
        pim.save(str(poster_in))

        sf_im = formats.load(poster_in)
        trans_im = translate_sf(tr, sf_im)
        out_im_mono = formats.rebuild(sf_im, trans_im, formats.resolve_out_path(poster_in), bilingual=False)
        out_im_bi = formats.rebuild(sf_im, trans_im, td_p / "poster.bilingual.png", bilingual=True)
        # 保存样张供肉眼验收
        Image.open(str(out_im_mono)).save(str(SHOT_DIR / "img_preserved_mono.png"))
        Image.open(str(out_im_bi)).save(str(SHOT_DIR / "img_preserved_bilingual.png"))

        # 验证右侧插图像素完好无损
        after_im = Image.open(str(out_im_mono)).convert("RGB")
        assert after_im.getpixel((550, 220))[0] > 200, "右侧插图黄色圆点应完好无损"
        ocr_check = "\n".join(ocr.recognize_file(out_im_mono))
        assert "帝国" in ocr_check or "债务" in ocr_check, ocr_check
        print(f"[4] 图片原图智能抹底 + 自适应嵌字 + 双语对比图 OK: {ocr_check.splitlines()}")

        # ---- 5. 学术论文复杂多列表格保护（复刻 Transformer Table 3） ----
        tbl_pdf = td_p / "transformer_table3.pdf"
        tdoc = pymupdf.open()
        tpg = tdoc.new_page(width=595, height=340)
        # 表格上方正文段落（应正常翻译）
        tpg.insert_textbox(
            pymupdf.Rect(30, 14, 560, 44),
            "Table 3: Variations on the Transformer architecture evaluated on the development set.",
            fontsize=10,
        )
        # 三线表横线 + 两根竖线
        for y in (54, 86, 108, 174, 200, 226, 252):
            tpg.draw_line((30, y), (560, y), color=(0, 0, 0), width=0.6)
        for x in (75, 420):
            tpg.draw_line((x, 54), (x, 252), color=(0, 0, 0), width=0.6)
        rows = [
            (72, [(88, "N"), (125, "d_model"), (185, "d_ff"), (235, "h"), (265, "d_k"), (300, "d_v"), (345, "train steps"), (435, "PPL (dev)"), (498, "BLEU (dev)")]),
            (100, [(40, "base"), (88, "6"), (125, "512"), (185, "2048"), (235, "8"), (265, "64"), (300, "64"), (345, "100K"), (435, "4.92"), (498, "25.8")]),
            (124, [(40, "(A)"), (235, "1"), (265, "512"), (300, "512"), (435, "5.29"), (498, "24.9")]),
            (140, [(235, "4"), (265, "128"), (300, "128"), (435, "5.00"), (498, "25.5")]),
            (156, [(235, "16"), (265, "32"), (300, "32"), (435, "4.91"), (498, "25.8")]),
            (190, [(40, "(B)"), (265, "16"), (435, "5.16"), (498, "25.1")]),
            (216, [(40, "(E)"), (115, "positional embedding instead of sinusoids"), (435, "4.92"), (498, "25.7")]),
            (242, [(40, "big"), (88, "6"), (125, "1024"), (185, "4096"), (235, "16"), (345, "300K"), (435, "4.33"), (498, "26.4")]),
        ]
        for y, cols in rows:
            for x, txt in cols:
                tpg.insert_text((x, y), txt, fontsize=9.5)
        # 表格下方正文段落（应正常翻译）
        tpg.insert_textbox(
            pymupdf.Rect(30, 268, 560, 315),
            "All models were trained on the same dataset and evaluated without extra tuning.",
            fontsize=10,
        )
        tdoc.save(str(tbl_pdf))
        tdoc.close()

        sf_tbl = formats.load(tbl_pdf)
        extracted_texts = [u.text for u in sf_tbl.units]
        print("[5] 表格页提取的可翻译单元:", extracted_texts)
        # 纯数字与数学变量绝不能进入待翻译单元，自然语言单元格与正文段落应正常提取
        assert not any("512" in t or "2048" in t or "4.92" in t for t in extracted_texts), extracted_texts
        assert any("positional embedding" in t for t in extracted_texts), extracted_texts
        assert any("Table 3" in t for t in extracted_texts), extracted_texts
        assert any("All models were trained" in t for t in extracted_texts), extracted_texts

        out_tbl = formats.rebuild(sf_tbl, translate_sf(tr, sf_tbl), formats.resolve_out_path(tbl_pdf), bilingual=False)
        with pymupdf.open(str(out_tbl)) as d_tbl:
            d_tbl[0].get_pixmap(dpi=160).save(str(SHOT_DIR / "pdf_table_preserved.png"))
            t_after = d_tbl[0].get_text()
            # 原表头与所有实验数值必须原封不动保留！
            for keep in ("d_model", "d_ff", "2048", "4.92", "25.8", "4.33", "26.4", "(A)", "(E)", "big"):
                assert keep in t_after, f"表格关键数据丢失: {keep}"
        print("[5] 学术复杂多列表格结构保护 + 自然语言单元格精准原位翻译 OK")

    print("\n原格式保真回写专项验收全部通过 [OK]")


if __name__ == "__main__":
    main()
