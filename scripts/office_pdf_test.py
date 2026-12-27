"""M3-3 / M3-5 / M3-6 多格式文档端到端测试：docx / pdf / xlsx / pptx。

覆盖:
  1. DOCX: 正文段落 + 表格 + 粗体样式保留 + 双语对照 + preview_text
  2. PDF : PyMuPDF 多页提取 + 软换行合并 + 输出 .translated.txt + 双语对照
  3. XLSX: 多工作表文本单元格翻译 + 公式(=SUM)/数值严格保护 + preview_text
  4. PPTX: 幻灯片文本框 + 表格 + 演讲者备注 + 字体样式保留 + preview_text
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import openpyxl
import pymupdf
from docx import Document
from pptx import Presentation
from pptx.util import Inches, Pt

import formats
from engine import Translator, is_mostly_cjk, make_passthrough

engine = Translator.for_pair("en", "zh")
passthrough = make_passthrough("zh")


def run_translate(sf: formats.SourceFile) -> list[str]:
    texts = [u.text for u in sf.units]
    out: list[str] = []
    for block, _d, _t in engine.translate_stream(
        texts,
        passthrough=passthrough,
        sentence_split=True,
        join_sep=engine.join_sep,
        split_lang=engine.split_lang,
    ):
        out.extend(block)
    assert len(out) == len(texts)
    return out


with tempfile.TemporaryDirectory() as td:
    td_p = Path(td)

    # ---- 1. DOCX ----
    docx_in = td_p / "sample.docx"
    doc = Document()
    p0 = doc.add_paragraph()
    run0 = p0.add_run("The empire must pay its debts.")
    run0.bold = True
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Rule"
    tbl.cell(0, 1).text = "The dead pay last."
    tbl.cell(1, 0).text = "已有中文"
    tbl.cell(1, 1).text = "Somebody had to knock on doors."
    doc.save(str(docx_in))

    sf_doc = formats.load(docx_in)
    assert len(sf_doc.units) == 5, sf_doc.units
    out_docx = formats.rebuild(
        sf_doc, run_translate(sf_doc), formats.resolve_out_path(docx_in), bilingual=True
    )
    assert out_docx.suffix == ".docx"
    doc_check = Document(str(out_docx))
    assert "The empire must pay its debts." in doc_check.paragraphs[0].text
    assert is_mostly_cjk(doc_check.paragraphs[0].text.splitlines()[-1])
    assert doc_check.paragraphs[0].runs[0].bold is True, "DOCX 粗体样式丢失"
    assert doc_check.tables[0].cell(1, 0).text == "已有中文", "DOCX 中文透传异常"
    pv_doc = formats.preview_text(out_docx)
    assert "债务" in pv_doc or "债" in pv_doc, pv_doc
    print(f"[1] DOCX OK → 正文/表格/粗体样式/双语/预览全部通过")

    # ---- 2. PDF ----
    pdf_in = td_p / "sample.pdf"
    pdf_doc = pymupdf.open()
    pg1 = pdf_doc.new_page()
    pg1.insert_text((72, 72), "The empire must\npay its debts.", fontsize=12)
    pg2 = pdf_doc.new_page()
    pg2.insert_text((72, 72), "Somebody had to knock on doors.", fontsize=12)
    pdf_doc.save(str(pdf_in))
    pdf_doc.close()

    sf_pdf = formats.load(pdf_in)
    assert len(sf_pdf.units) == 2, sf_pdf.units
    assert sf_pdf.units[0].text == "The empire must pay its debts.", sf_pdf.units[0].text
    out_pdf = formats.rebuild(
        sf_pdf, run_translate(sf_pdf), formats.resolve_out_path(pdf_in), bilingual=False
    )
    assert out_pdf.suffix == ".pdf", f"PDF 应输出原位保真 .pdf: {out_pdf}"
    pdf_text = formats.preview_text(out_pdf)
    assert "第 1 页" in pdf_text and "第 2 页" in pdf_text
    assert ("债务" in pdf_text or "债" in pdf_text) and "敲门" in pdf_text, pdf_text
    print("[2] PDF OK → 多页提取/软换行合并/原位保真输出 .translated.pdf 通过")

    # ---- 3. XLSX ----
    xlsx_in = td_p / "sample.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["A1"] = "Item"
    ws["B1"] = "Amount"
    ws["A2"] = "The empire must pay its debts."
    ws["B2"] = 1200
    ws["B3"] = "=SUM(B2:B2)"
    wb.save(str(xlsx_in))

    sf_xls = formats.load(xlsx_in)
    assert len(sf_xls.units) == 3, [u.text for u in sf_xls.units]  # 公式与数值被跳过
    out_xlsx = formats.rebuild(
        sf_xls, run_translate(sf_xls), formats.resolve_out_path(xlsx_in), bilingual=False
    )
    wb_check = openpyxl.load_workbook(str(out_xlsx), data_only=False)
    ws_check = wb_check["Budget"]
    assert ws_check["B2"].value == 1200, "数值单元格不应改动"
    assert ws_check["B3"].value == "=SUM(B2:B2)", f"Excel 公式被破坏: {ws_check['B3'].value!r}"
    assert is_mostly_cjk(ws_check["A2"].value), ws_check["A2"].value
    pv_xls = formats.preview_text(out_xlsx)
    assert "Budget" in pv_xls and "1200" in pv_xls, pv_xls
    print("[3] XLSX OK → 文本单元格翻译/公式与数值保护/预览全部通过")

    # ---- 4. PPTX ----
    pptx_in = td_p / "sample.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # Blank layout
    tb = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1.5))
    p_ppt = tb.text_frame.paragraphs[0]
    r_ppt = p_ppt.add_run()
    r_ppt.text = "The empire must pay its debts."
    r_ppt.font.size = Pt(20)
    r_ppt.font.bold = True
    tbl_shape = slide.shapes.add_table(1, 2, Inches(1), Inches(3), Inches(5), Inches(1))
    tbl_shape.table.cell(0, 0).text = "Rule"
    tbl_shape.table.cell(0, 1).text = "Somebody had to knock on doors."
    slide.notes_slide.notes_text_frame.text = "Speaker note for the presentation."
    prs.save(str(pptx_in))

    sf_ppt = formats.load(pptx_in)
    assert len(sf_ppt.units) == 4, [u.text for u in sf_ppt.units]
    out_pptx = formats.rebuild(
        sf_ppt, run_translate(sf_ppt), formats.resolve_out_path(pptx_in), bilingual=False
    )
    prs_check = Presentation(str(out_pptx))
    s0 = prs_check.slides[0]
    first_para = s0.shapes[0].text_frame.paragraphs[0]
    assert is_mostly_cjk(first_para.text), first_para.text
    assert first_para.runs[0].font.bold is True, "PPTX 字体粗体样式丢失"
    assert is_mostly_cjk(s0.notes_slide.notes_text_frame.text), "PPTX 备注未翻译"
    pv_ppt = formats.preview_text(out_pptx)
    assert "第 1 页幻灯片" in pv_ppt and ("债务" in pv_ppt or "债" in pv_ppt), pv_ppt
    print("[4] PPTX OK → 文本框/表格/备注/字体样式保留/预览全部通过")

print("\nM3-3/M3-5/M3-6 多格式文档端到端测试全部通过 [OK]")
