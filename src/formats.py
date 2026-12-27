"""文件格式适配器：提取可翻译单元 + 重建译文文件 + 统一预览。

统一模型:
    SourceFile.lines     原始行列表（纯文本/PDF）
    SourceFile.units     待翻译单元（Unit：行号 / 表格列号 / 需还原前缀 / 文本）
    SourceFile.assembly  行重组模板（Markdown）
    SourceFile.payload   二进制文档句柄与节点引用（docx / xlsx / pptx）
    rebuild()            用与 units 等长的译文列表按模板/原位节点重建输出文件
    preview_text()       读取任意已生成译本的可读文本预览（避免二进制文件显示乱码）

支持格式:
    - 文本/字幕: .txt / .md / .markdown / .srt / .vtt
    - Office 文档: .docx（段落/表格/页眉页脚，保留字体样式与行内图片）、
                   .xlsx（全部工作表文本单元格，跳过公式/数字）、
                   .pptx（文本框/表格/组合形状/备注，保留字体样式）
    - PDF 文档:   .pdf（PyMuPDF 原位保真回写 .translated.pdf，保留图片/线条/版式；双语模式输出左右并排对照 PDF）
    - 图片文档:   .png/.jpg/.webp/.bmp（RapidOCR 定位 + 智能抹底 + 自适应字号嵌字，输出原格式译图）
"""
from __future__ import annotations

import copy
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

import doc_render
from engine import collapse_repeats
import ocr

SUPPORTED_EXTS = {
    ".txt",
    ".md",
    ".markdown",
    ".srt",
    ".vtt",
    ".docx",
    ".pdf",
    ".xlsx",
    ".pptx",
    *ocr.IMAGE_EXTS,
}


@dataclass
class Unit:
    line: int  # 行号或逻辑序号（0-based）
    text: str  # 待翻译文本
    prefix: str = ""  # 需还原在译文前的前缀（markdown 标记）
    cell: int | None = None  # 表格列号（None = 整行/行内分段/对象单元）


@dataclass
class SourceFile:
    path: Path
    lines: list[str]
    units: list[Unit]
    kind: str  # txt / md / srt / pdf / docx / xlsx / pptx
    assembly: dict[int, list[tuple[str, object]]] = field(default_factory=dict)
    payload: object = None


# ---- Markdown / 字幕行内解析 ----

_MD_PREFIX_RE = re.compile(r"^(\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s?))")
_HR_RE = re.compile(r"^\s*([-*_]\s*){3,}$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}.*\|\s*:?[-:]*\s*\|?\s*$")
_SRT_TS_RE = re.compile(r"^\s*\d{1,2}:\d{2}:\d{2}[.,]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[.,]\d{3}")
# 行内保护片段：代码 spans、链接/图片的 URL 括号（"](...)" 整体）
_PROTECT_RE = re.compile(r"`[^`]+`|\]\([^)]+\)")
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

# 保留内部别名，兼容外部脚本直接引用
_collapse_repeats = collapse_repeats


def _read_text(path: Path) -> str:
    """稳健读取文本：优先 UTF-8（自动去 BOM），其次 GB18030，最后容错 UTF-8。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _split_protected(text: str) -> list[tuple[str, str]]:
    """把一行切成 [("raw", 保护片段) / ("t", 待翻译文本)] 的交替序列。"""
    segments: list[tuple[str, str]] = []
    pos = 0
    for m in _PROTECT_RE.finditer(text):
        if m.start() > pos:
            segments.append(("t", text[pos:m.start()]))
        segments.append(("raw", m.group(0)))
        pos = m.end()
    if pos < len(text):
        segments.append(("t", text[pos:]))
    return segments


def _load_md(lines: list[str]) -> tuple[list[Unit], dict[int, list[tuple[str, object]]]]:
    units: list[Unit] = []
    assembly: dict[int, list[tuple[str, object]]] = {}
    in_fence = False
    in_front = bool(lines) and lines[0].strip() == "---"
    fence_marker = ""
    for i, raw in enumerate(lines):
        stripped = raw.strip()
        if in_front:
            if i > 0 and stripped in ("---", "..."):
                in_front = False
            continue
        if stripped.startswith(("```", "~~~")):
            if not in_fence:
                in_fence, fence_marker = True, stripped[:3]
            elif stripped.startswith(fence_marker):
                in_fence = False
            continue
        if in_fence or _HR_RE.match(raw) or _TABLE_SEP_RE.match(raw):
            continue
        m = _MD_PREFIX_RE.match(raw)
        prefix, rest = (m.group(1), raw[m.end():]) if m else ("", raw)
        if "|" in rest and rest.count("|") >= 2:  # 表格数据行 → 按单元格
            for ci, cell in enumerate(rest.split("|")):
                if cell.strip():
                    units.append(Unit(line=i, text=cell.strip(), cell=ci))
            continue
        if not rest.strip():
            continue
        parts: list[tuple[str, object]] = [("raw", prefix)] if prefix else []
        for kind, seg in _split_protected(rest):
            if kind == "raw":
                parts.append(("raw", seg))
            else:
                core = seg.strip()
                if not core:
                    if seg:
                        parts.append(("raw", seg))
                    continue
                lead = seg[: len(seg) - len(seg.lstrip())]
                trail = seg[len(seg.rstrip()) :]
                if lead:
                    parts.append(("raw", lead))
                unit = Unit(line=i, text=core)
                units.append(unit)
                parts.append(("unit", unit))
                if trail:
                    parts.append(("raw", trail))
        assembly[i] = parts
    return units, assembly


def _load_srt(lines: list[str]) -> list[Unit]:
    units: list[Unit] = []
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s or _SRT_TS_RE.match(raw) or s.startswith(("WEBVTT", "NOTE")):
            continue
        if s.isdigit() and i + 1 < len(lines) and _SRT_TS_RE.match(lines[i + 1]):
            continue  # 序号行
        units.append(Unit(line=i, text=raw))
    return units


# ---- PDF 提取（PyMuPDF） ----


def _clean_pdf_block(raw_text: str) -> str:
    """把 PDF 文本块内的软换行合并为自然段落，提升 NMT 翻译完整度。"""
    raw_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if not raw_lines:
        return ""
    merged = raw_lines[0]
    for nxt in raw_lines[1:]:
        if merged.endswith("-") and len(merged) >= 2 and merged[-2].isalpha() and nxt[0].isalpha():
            merged = merged[:-1] + nxt  # 英文行尾连字符断词合并
        elif _CJK_CHAR_RE.search(merged[-1]) and _CJK_CHAR_RE.search(nxt[0]):
            merged = merged + nxt  # CJK 软换行直接拼接
        else:
            merged = merged + " " + nxt
    return re.sub(r"[ \t]{2,}", " ", merged).strip()


def _load_pdf(path: Path, on_progress=None) -> tuple[list[Unit], list[doc_render.PdfTextBlock]]:
    blocks = doc_render.extract_pdf_blocks(path, on_progress=on_progress)
    units = [Unit(line=i, text=b.text) for i, b in enumerate(blocks)]
    return units, blocks


# ---- DOCX 适配器（python-docx，保留字体/段落样式与行内图片） ----


_DOCX_MEDIA_TAGS = ("drawing", "pict", "object", "AlternateContent")


def _run_has_media(run) -> bool:
    """检测 python-docx Run 是否包含内嵌图片、图形或对象，防止写回文本时误删。"""
    elem = getattr(run, "_r", None)
    if elem is None:
        return False
    for child in elem.iter():
        tag = str(getattr(child, "tag", ""))
        local = tag.rsplit("}", 1)[-1]
        if local in _DOCX_MEDIA_TAGS:
            return True
    return False


def _clear_run_text_preserve_media(run) -> None:
    """只清空含媒体 run 内部的 <w:t> 文字节点，绝不删除其 <w:drawing>/<w:pict> 子元素。"""
    elem = getattr(run, "_r", None)
    if elem is None:
        return
    for child in list(elem):
        tag = str(getattr(child, "tag", "")).rsplit("}", 1)[-1]
        if tag == "t":
            child.text = ""


def _set_para_text_keep_style(para, new_text: str) -> None:
    """将文本写回段落的首个有效非媒体 run，保留原字体/字号/颜色/加粗与所有行内图片。"""
    runs = list(para.runs)
    if not runs:
        para.text = new_text
        return

    media_flags = [_run_has_media(r) for r in runs]
    target_idx: int | None = None
    for i, (r, has_m) in enumerate(zip(runs, media_flags)):
        if not has_m and r.text and r.text.strip():
            target_idx = i
            break
    if target_idx is None:
        for i, has_m in enumerate(media_flags):
            if not has_m:
                target_idx = i
                break

    if target_idx is None:
        # 罕见情况：所有 run 都附带媒体元素，先清空原有 <w:t> 再追加一个纯文本 run
        for r in runs:
            _clear_run_text_preserve_media(r)
        if hasattr(para, "add_run"):
            para.add_run(new_text)
        return

    for i, (r, has_m) in enumerate(zip(runs, media_flags)):
        if i == target_idx:
            r.text = new_text
        elif has_m:
            _clear_run_text_preserve_media(r)
        else:
            r.text = ""


def _collect_docx_tables(tables, units: list[Unit], refs: list, seen_tc: set[int], seen_p: set[int]) -> None:
    for table in tables:
        for row in table.rows:
            for cell in row.cells:
                tc_id = id(cell._tc)
                if tc_id in seen_tc:
                    continue
                seen_tc.add(tc_id)
                for p in cell.paragraphs:
                    pid = id(p._p)
                    if pid not in seen_p and p.text.strip():
                        seen_p.add(pid)
                        units.append(Unit(line=len(units), text=p.text.strip()))
                        refs.append(p)
                if cell.tables:
                    _collect_docx_tables(cell.tables, units, refs, seen_tc, seen_p)


def _load_docx(path: Path) -> tuple[list[Unit], object]:
    from docx import Document

    doc = Document(str(path))
    units: list[Unit] = []
    refs: list = []
    seen_p: set[int] = set()
    seen_tc: set[int] = set()

    for p in doc.paragraphs:
        pid = id(p._p)
        if pid not in seen_p and p.text.strip():
            seen_p.add(pid)
            units.append(Unit(line=len(units), text=p.text.strip()))
            refs.append(p)

    _collect_docx_tables(doc.tables, units, refs, seen_tc, seen_p)

    for sec in doc.sections:
        for hf in (sec.header, sec.footer):
            if hf is None:
                continue
            for p in hf.paragraphs:
                pid = id(p._p)
                if pid not in seen_p and p.text.strip():
                    seen_p.add(pid)
                    units.append(Unit(line=len(units), text=p.text.strip()))
                    refs.append(p)
            if hf.tables:
                _collect_docx_tables(hf.tables, units, refs, seen_tc, seen_p)

    return units, (doc, refs)


# ---- XLSX 适配器（openpyxl，原位回写文本单元格，保护公式与数值） ----


def _load_xlsx(path: Path) -> tuple[list[Unit], object]:
    import openpyxl
    from openpyxl.cell.cell import MergedCell

    wb = openpyxl.load_workbook(str(path))
    units: list[Unit] = []
    refs: list = []

    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell, MergedCell):
                    continue
                val = cell.value
                if not isinstance(val, str):
                    continue
                stripped = val.strip()
                if not stripped or stripped.startswith("="):
                    continue  # 空串与 Excel 公式绝不翻译
                units.append(Unit(line=len(units), text=val))
                refs.append(cell)

    return units, (wb, refs)


# ---- PPTX 适配器（python-pptx，文本框/表格/组合形状/备注，保留样式） ----


def _collect_pptx_shapes(shapes, units: list[Unit], refs: list) -> None:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            _collect_pptx_shapes(shape.shapes, units, refs)
            continue
        if shape.has_text_frame:
            for p in shape.text_frame.paragraphs:
                if p.text.strip():
                    units.append(Unit(line=len(units), text=p.text.strip()))
                    refs.append(p)
        if shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    for p in cell.text_frame.paragraphs:
                        if p.text.strip():
                            units.append(Unit(line=len(units), text=p.text.strip()))
                            refs.append(p)


def _load_pptx(path: Path) -> tuple[list[Unit], object]:
    from pptx import Presentation

    prs = Presentation(str(path))
    units: list[Unit] = []
    refs: list = []

    for slide in prs.slides:
        _collect_pptx_shapes(slide.shapes, units, refs)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            for p in slide.notes_slide.notes_text_frame.paragraphs:
                if p.text.strip():
                    units.append(Unit(line=len(units), text=p.text.strip()))
                    refs.append(p)

    return units, (prs, refs)


# ---- 统一对外接口 ----


def load(path: Path, on_progress=None) -> SourceFile:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTS:
        raise ValueError(f"暂不支持的格式: {suffix}（支持 {sorted(SUPPORTED_EXTS)}）")

    if suffix == ".docx":
        if on_progress is not None:
            on_progress("正在解析 Word 文档结构…", 0, 0)
        units, payload = _load_docx(path)
        return SourceFile(path=path, lines=[], units=units, kind="docx", payload=payload)
    if suffix == ".xlsx":
        if on_progress is not None:
            on_progress("正在解析 Excel 工作表…", 0, 0)
        units, payload = _load_xlsx(path)
        return SourceFile(path=path, lines=[], units=units, kind="xlsx", payload=payload)
    if suffix == ".pptx":
        if on_progress is not None:
            on_progress("正在解析 PPT 幻灯片…", 0, 0)
        units, payload = _load_pptx(path)
        return SourceFile(path=path, lines=[], units=units, kind="pptx", payload=payload)
    if suffix == ".pdf":
        units, blocks = _load_pdf(path, on_progress=on_progress)
        return SourceFile(path=path, lines=[], units=units, kind="pdf", payload=blocks)
    if suffix in ocr.IMAGE_EXTS:
        if on_progress is not None:
            on_progress("正在离线 OCR 识别图片文字…", 0, 0)
        ocr_blocks = ocr.recognize_blocks_file(path)
        units = [Unit(line=i, text=b["text"]) for i, b in enumerate(ocr_blocks)]
        return SourceFile(
            path=path,
            lines=[b["text"] for b in ocr_blocks],
            units=units,
            kind="image",
            payload=ocr_blocks,
        )

    kind = {
        ".txt": "txt",
        ".md": "md",
        ".markdown": "md",
        ".srt": "srt",
        ".vtt": "srt",
    }[suffix]
    lines = _read_text(path).splitlines()
    if kind == "md":
        units, assembly = _load_md(lines)
    elif kind == "srt":
        units, assembly = _load_srt(lines), {}
    else:
        units = [Unit(line=i, text=ln) for i, ln in enumerate(lines) if ln.strip()]
        assembly = {}
    return SourceFile(path=path, lines=lines, units=units, kind=kind, assembly=assembly)


def rebuild(
    sf: SourceFile,
    translations: list[str],
    out_path: Path,
    bilingual: bool = False,
    on_progress=None,
) -> Path:
    """用与 sf.units 等长的译文列表重建文件。bilingual=原文/译文对照。"""
    assert len(translations) == len(sf.units), "译文数量与单元数不一致"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if sf.kind == "docx":
        if on_progress is not None:
            on_progress("正在回写 Word 文档样式并保存…", 0, 0)
        doc, refs = sf.payload  # type: ignore[misc]
        for para, unit, t in zip(refs, sf.units, translations):
            t_clean = _collapse_repeats(t.strip())
            final = f"{unit.text}\n{t_clean}" if (bilingual and t_clean != unit.text) else t_clean
            _set_para_text_keep_style(para, final)
        doc.save(str(out_path))
        return out_path

    if sf.kind == "xlsx":
        if on_progress is not None:
            on_progress("正在回写 Excel 单元格并保存…", 0, 0)
        wb, refs = sf.payload  # type: ignore[misc]
        for cell, unit, t in zip(refs, sf.units, translations):
            t_clean = _collapse_repeats(t.strip())
            final = f"{unit.text}\n{t_clean}" if (bilingual and t_clean != unit.text) else t_clean
            cell.value = final
            if "\n" in final and cell.alignment is not None:
                al = copy.copy(cell.alignment)
                al.wrap_text = True
                cell.alignment = al
        wb.save(str(out_path))
        return out_path

    if sf.kind == "pptx":
        if on_progress is not None:
            on_progress("正在回写 PPT 幻灯片并保存…", 0, 0)
        prs, refs = sf.payload  # type: ignore[misc]
        for para, unit, t in zip(refs, sf.units, translations):
            t_clean = _collapse_repeats(t.strip())
            final = f"{unit.text}\n{t_clean}" if (bilingual and t_clean != unit.text) else t_clean
            _set_para_text_keep_style(para, final)
        prs.save(str(out_path))
        return out_path

    if sf.kind == "pdf":
        blocks = sf.payload  # type: ignore[assignment]
        cleaned = [_collapse_repeats(t.strip()) for t in translations]
        if out_path.suffix.lower() == ".txt":
            # 兼容显式要求输出纯文本的调用场景
            out_lines: list[str] = []
            for unit, tc in zip(sf.units, cleaned):
                out_lines.append(
                    f"{unit.text}\n{tc}" if (bilingual and tc != unit.text) else tc
                )
            out_path.write_text("\n\n".join(out_lines) + "\n", encoding="utf-8")
            return out_path
        return doc_render.rebuild_pdf(
            sf.path, blocks, cleaned, out_path, bilingual=bilingual, on_progress=on_progress
        )

    if sf.kind == "image":
        ocr_blocks = sf.payload  # type: ignore[assignment]
        cleaned = [_collapse_repeats(t.strip()) for t in translations]
        if out_path.suffix.lower() == ".txt":
            out_lines = [
                f"{unit.text}\n{tc}" if (bilingual and tc != unit.text) else tc
                for unit, tc in zip(sf.units, cleaned)
            ]
            out_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
            return out_path
        return doc_render.rebuild_image(
            sf.path, ocr_blocks, cleaned, out_path, bilingual=bilingual, on_progress=on_progress
        )

    trans_map = {id(u): t.strip() for u, t in zip(sf.units, translations)}
    lines = list(sf.lines)

    if sf.kind == "md":
        new_lines: dict[int, str] = {}
        cell_fix: dict[int, dict[int, str]] = {}
        for unit, t in zip(sf.units, translations):
            if unit.cell is not None:
                cell_fix.setdefault(unit.line, {})[unit.cell] = _collapse_repeats(t)
        for line_no, parts in sf.assembly.items():
            pieces = [
                val if kind == "raw" else _collapse_repeats(trans_map[id(val)])
                for kind, val in parts
            ]
            new_lines[line_no] = "".join(pieces)
        for line_no, cells in cell_fix.items():
            parts = lines[line_no].split("|")
            for ci, text in cells.items():
                if 0 <= ci < len(parts) and text:
                    parts[ci] = f" {text} "
            new_lines[line_no] = "|".join(parts)
        for line_no, new in new_lines.items():
            if bilingual and new != lines[line_no]:
                lines[line_no] = f"{new}\n{lines[line_no]}"
            else:
                lines[line_no] = new
    else:
        for unit, t in zip(sf.units, translations):
            t_clean = _collapse_repeats(t.strip())
            lines[unit.line] = (
                f"{unit.text}\n{t_clean}"
                if (bilingual and t_clean != unit.text)
                else t_clean
            )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def resolve_out_path(path: Path, central_root: Path | None = None) -> Path:
    """计算译本输出路径：所有格式统一保留原扩展名（<stem>.translated<ext>）。

    - central_root 为 None：输出到原文件旁（字幕场景需要与视频同目录），重翻覆盖
    - central_root 给定：集中管理，按来源文件夹名分子目录，重翻覆盖
    """
    name = f"{path.stem}.translated{path.suffix}"
    if central_root is None:
        return path.with_name(name)
    d = central_root / path.parent.name
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def preview_text(path: Path, max_chars: int = 200_000) -> str:
    """生成译本的可读文本预览（Office 二进制格式自动提取可读文本，超长安全截断）。"""
    path = Path(path)
    suffix = path.suffix.lower()
    chunks: list[str] = []
    length = 0
    truncated = False

    def push(line: str) -> bool:
        nonlocal length, truncated
        if length + len(line) + 1 > max_chars:
            remain = max(0, max_chars - length)
            if remain > 0:
                chunks.append(line[:remain])
            truncated = True
            return False
        chunks.append(line)
        length += len(line) + 1
        return True

    if suffix == ".docx":
        from docx import Document

        doc = Document(str(path))
        for p in doc.paragraphs:
            if p.text.strip():
                if not push(p.text):
                    break
        if not truncated:
            for tbl in doc.tables:
                for row in tbl.rows:
                    vals = [c.text.strip().replace("\n", " / ") for c in row.cells]
                    if any(vals):
                        if not push(" | ".join(vals)):
                            break
                if truncated:
                    break
        text = "\n\n".join(chunks)
    elif suffix == ".xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(str(path), data_only=False)
        for ws in wb.worksheets:
            if not push(f"=== 工作表: {ws.title} ==="):
                break
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).replace("\n", " / ") for v in row]
                if any(v.strip() for v in vals):
                    if not push(" | ".join(vals)):
                        break
            if truncated:
                break
        text = "\n".join(chunks)
    elif suffix == ".pptx":
        from pptx import Presentation

        prs = Presentation(str(path))
        for idx, slide in enumerate(prs.slides, 1):
            if not push(f"=== 第 {idx} 页幻灯片 ==="):
                break
            units_tmp: list[Unit] = []
            refs_tmp: list = []
            _collect_pptx_shapes(slide.shapes, units_tmp, refs_tmp)
            for u in units_tmp:
                if not push(u.text):
                    break
            if truncated:
                break
        text = "\n".join(chunks)
    elif suffix == ".pdf":
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            total = len(doc)
            for idx, page in enumerate(doc, 1):
                if total > 1 and not push(f"=== 第 {idx} 页 / 共 {total} 页 ==="):
                    break
                page_txt = page.get_text("text").strip()
                if page_txt and not push(page_txt):
                    break
        text = "\n\n".join(chunks) or "（PDF 已原位保真回写完成；请点击上方缩略图或「打开文件」查看完整排版）"
    elif suffix in ocr.IMAGE_EXTS:
        from PIL import Image

        with Image.open(io.BytesIO(path.read_bytes())) as im:
            w, h = im.size
        text = (
            f"已生成保真译图：{path.name}（{w} × {h} px）\n\n"
            "• 上方预览条已展示译后成品图，点击缩略图或「查看大图」可缩放并鼠标拖动细看；\n"
            "• 点击「打开文件」可用系统看图器查看，点击「打开文件夹」可定位译图。"
        )
    else:
        raw = path.read_text(encoding="utf-8", errors="replace")
        if len(raw) > max_chars:
            text = raw[:max_chars]
            truncated = True
        else:
            text = raw

    if truncated:
        text += (
            f"\n\n……（内容较大，预览已截断至前 {max_chars:,} 字符；"
            "点击上方「打开文件」查看完整译本）"
        )
    return text
