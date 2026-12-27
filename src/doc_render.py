"""文档与图片原位保真渲染引擎（零新增依赖：基于 PyMuPDF + OpenCV + Pillow）。

能力:
  1. PDF 原位保真回写:
     - 原生文本页：提取文本块精确坐标/字号/主色调/粗细，以 fill=False 无痕移除原文字层
       （绝对保留所有图片、矢量插图、表格线与彩色底板），再用系统矢量中文字体在原框内自动折行与缩放回填；
     - 扫描版纯图页：200 DPI 自动离线 RapidOCR 获取分块坐标，按边缘采样背景色平滑覆盖并回填；
     - 双语对照模式：自动生成左原页、右译页的左右并排双语对照 PDF，保留原书签目录，并子集化字体控体积。
  2. 图片原图抹底与自适应嵌字:
     - 均匀底色用外围边缘像素中位数平滑覆盖，复杂渐变/纹理背景用 OpenCV TELEA 修复；
     - 自动采样原文字主色（含对比度兜底），二分搜索最佳字号智能断行居中回填；
     - 双语对照模式：生成左右/上下并排原译对比图。
"""
from __future__ import annotations

import html
import io
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

import ocr

_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


@dataclass
class PdfTextBlock:
    page_index: int  # 0-based
    bbox: tuple[float, float, float, float]  # (x0, y0, x1, y1) PDF 点坐标
    text: str
    font_size: float = 11.0
    fg_rgb: tuple[int, int, int] = (17, 24, 39)
    is_bold: bool = False
    is_ocr: bool = False
    in_table: bool = False


def find_cjk_fonts() -> tuple[Path | None, str, str]:
    """定位系统支持中英多语种的常规与粗体字体，返回 (字体目录, 常规文件名, 粗体文件名)。"""
    fonts_dir = Path(r"C:\Windows\Fonts")
    reg_candidates = ["msyh.ttc", "simhei.ttf", "simsun.ttc", "Deng.ttf", "arial.ttf"]
    bold_candidates = ["msyhbd.ttc", "simhei.ttf", "msyh.ttc", "Dengb.ttf", "arialbd.ttf"]

    reg = next((f for f in reg_candidates if (fonts_dir / f).exists()), "")
    bold = next((f for f in bold_candidates if (fonts_dir / f).exists()), reg)
    if reg:
        return fonts_dir, reg, bold
    return None, "", ""


def _clean_pdf_lines(raw_lines: list[str]) -> str:
    """合并 PDF 文本块内的硬换行与连字符断词。"""
    lines = [ln.strip() for ln in raw_lines if ln.strip()]
    if not lines:
        return ""
    merged = lines[0]
    for nxt in lines[1:]:
        if merged.endswith("-") and nxt and nxt[0].isalpha():
            merged = merged[:-1] + nxt
        elif _CJK_CHAR_RE.search(merged[-1]) and _CJK_CHAR_RE.search(nxt[0]):
            merged += nxt
        else:
            merged += " " + nxt
    return merged.strip()


def _int_color_to_rgb(color_int: int) -> tuple[int, int, int]:
    return ((color_int >> 16) & 0xFF, (color_int >> 8) & 0xFF, color_int & 0xFF)


def _luminance(rgb: tuple[int, int, int]) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _ensure_contrast(
    fg: tuple[int, int, int], bg: tuple[int, int, int], min_diff: float = 70.0
) -> tuple[int, int, int]:
    """若前景色与背景色亮度过于接近，自动翻为高对比度深灰黑或纯白。"""
    if abs(_luminance(fg) - _luminance(bg)) >= min_diff:
        return fg
    return (17, 24, 39) if _luminance(bg) >= 130.0 else (248, 250, 252)


def _sample_border_bg(
    arr_rgb: np.ndarray,
    bbox: tuple[float, float, float, float],
    pad: int = 3,
) -> tuple[tuple[int, int, int], float]:
    """在图像 RGB 数组上采样框外围一圈边缘像素的中位数背景色与标准差。"""
    h, w = arr_rgb.shape[:2]
    x0 = max(0, min(w - 1, int(round(bbox[0]))))
    y0 = max(0, min(h - 1, int(round(bbox[1]))))
    x1 = max(x0 + 1, min(w, int(round(bbox[2]))))
    y1 = max(y0 + 1, min(h, int(round(bbox[3]))))

    strips: list[np.ndarray] = []
    ox0 = max(0, x0 - pad)
    oy0 = max(0, y0 - pad)
    ox1 = min(w, x1 + pad)
    oy1 = min(h, y1 + pad)

    if oy0 < y0:
        strips.append(arr_rgb[oy0:y0, ox0:ox1].reshape(-1, 3))
    if y1 < oy1:
        strips.append(arr_rgb[y1:oy1, ox0:ox1].reshape(-1, 3))
    if ox0 < x0:
        strips.append(arr_rgb[y0:y1, ox0:x0].reshape(-1, 3))
    if x1 < ox1:
        strips.append(arr_rgb[y0:y1, x1:ox1].reshape(-1, 3))

    if strips:
        ring = np.concatenate(strips, axis=0)
    else:
        ring = arr_rgb[y0:y1, x0:x1].reshape(-1, 3)

    if ring.size == 0:
        return (255, 255, 255), 0.0
    med = np.median(ring, axis=0)
    std = float(np.mean(np.std(ring.astype(np.float32), axis=0)))
    return (int(round(med[0])), int(round(med[1])), int(round(med[2]))), std


def _sample_fg_color(
    arr_rgb: np.ndarray,
    bbox: tuple[float, float, float, float],
    bg_rgb: tuple[int, int, int],
) -> tuple[int, int, int]:
    """在框内寻找偏离背景色最显著的前景文字像素中位数，自动做高对比度兜底。"""
    h, w = arr_rgb.shape[:2]
    x0 = max(0, min(w - 1, int(round(bbox[0]))))
    y0 = max(0, min(h - 1, int(round(bbox[1]))))
    x1 = max(x0 + 1, min(w, int(round(bbox[2]))))
    y1 = max(y0 + 1, min(h, int(round(bbox[3]))))
    patch = arr_rgb[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
    if patch.size == 0:
        return _ensure_contrast((17, 24, 39), bg_rgb)
    bg_v = np.array(bg_rgb, dtype=np.float32)
    dist = np.linalg.norm(patch - bg_v, axis=1)
    k = max(1, int(len(dist) * 0.14))
    top_idx = np.argpartition(dist, -k)[-k:]
    top_px = patch[top_idx]
    med = np.median(top_px, axis=0)
    fg = (int(round(med[0])), int(round(med[1])), int(round(med[2])))
    return _ensure_contrast(fg, bg_rgb)


# ============================================================================
# 1. PDF 表格检测 / 数学公式跳过 / 原位保真提取 & 回写 & 左右双语对照 PDF
# ============================================================================

_ALPHA_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_NON_LATIN_TEXT_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]"
)
_NUMERIC_OR_SYMBOL_RE = re.compile(
    r"^[\s\d.,:%+\-−–—±×÷*/=<>≤≥≈~^()\[\]{}|/\\·•°#$_'\"`]+[KMBGTkmgt%s]?$"
)
_MATH_SYM_RE = re.compile(
    r"[=<>≤≥≈±×÷∑∏∫√∞∂∇∈∉⊂⊃∪∩∀∃ℝℤℕℚℂα-ωΑ-Ωϵεθλμσφψω]"
)
_INDEX_TAG_RE = re.compile(r"^\s*[\(\[]?[A-Za-z0-9]{1,3}[\)\].:]?\s*$")
_MATH_FONT_RE = re.compile(
    r"(?:CMMI|CMSY|CMEX|MSBM|MSAM|EUFM|EUSM|LMMath|CambriaMath|STIX.*Math|MT-?Extra|Symbol|MathJax|TeXGyre.*Math)",
    re.IGNORECASE,
)
_FORMULA_CALL_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*\s*\([^()]{1,40}\)")


def _is_math_font(font_name: str) -> bool:
    return bool(font_name and _MATH_FONT_RE.search(font_name))


def _is_display_math_block(blk: dict, text: str) -> bool:
    """识别独立数学公式块（如 MultiHead(Q,K,V)=Concat(...) / where head_i=Attention(...)）。

    判定依据（任一满足即视为独立公式块，整块保留原 PDF 矢量公式不翻译）：
      1. LaTeX 数学字体（CMMI/CMSY/CMEX/MSBM 等）字符占比 >= 28%，且含等号/关系符或上下标；
      2. 块内含等号 '=' 或 '∈'，且函数调用/单字母数学变量/上下标特征密集、自然英文长词极少。
    """
    spans = [
        sp
        for ln in blk.get("lines", [])
        for sp in ln.get("spans", [])
        if sp.get("text", "").strip()
    ]
    if not spans:
        return False

    total_chars = 0
    math_font_chars = 0
    sizes: list[float] = []
    for sp in spans:
        s = re.sub(r"\s+", "", sp.get("text", ""))
        if not s:
            continue
        n = len(s)
        total_chars += n
        if _is_math_font(str(sp.get("font", ""))):
            math_font_chars += n
        sizes.append(float(sp.get("size", 10.0)))

    if total_chars == 0:
        return False

    math_font_ratio = math_font_chars / total_chars
    max_sz = max(sizes)
    sub_spans = sum(1 for sz in sizes if sz < max_sz * 0.82)
    has_eq_or_rel = bool(re.search(r"[=∈≤≥≈<>∑∏∫]", text))

    # 1. 强 LaTeX 数学字体特征：数学字体占大头，直接保留原公式
    if math_font_ratio >= 0.40:
        return True
    if math_font_ratio >= 0.22 and has_eq_or_rel and (sub_spans >= 1 or _FORMULA_CALL_RE.search(text)):
        return True

    # 2. 结构特征兜底（即使 PDF 使用了非标准数学字体名）：
    #    例如 "MultiHead(Q, K, V) = Concat(head1, ..., headh)W O" / "where headi = Attention(...)"
    if has_eq_or_rel:
        # 提取不在函数调用名里的常规英文单词（排除驼峰标识符与带数字的 head1）
        tokens = re.findall(r"[A-Za-z0-9_]+", text)
        single_vars = sum(1 for tok in tokens if len(tok) == 1 and tok.isalpha())
        normal_words = [
            tok for tok in tokens
            if tok.isalpha() and tok.islower() and len(tok) >= 3
        ]
        # 如果几乎没有普通小写英文句子词汇（<= 2 个，如只有 "where"），且含函数调用/单字母变量/上下标
        if len(normal_words) <= 2 and (
            _FORMULA_CALL_RE.search(text) or single_vars >= 3 or sub_spans >= 2
        ):
            return True
    return False


def _should_translate_pdf_text(text: str, *, in_table: bool = False) -> bool:
    """判断一个 PDF 块或表格单元格是否值得翻译；纯数字/编号/数学公式/缩写指标原样保留。"""
    s = text.strip()
    if not s:
        return False
    if _NUMERIC_OR_SYMBOL_RE.match(s) or _INDEX_TAG_RE.match(s):
        return False

    # 含中日韩俄等非拉丁自然语言文字 -> 需要翻译（除非极短纯符号）
    if _NON_LATIN_TEXT_RE.search(s):
        return True

    # 数学符号占比过高（如独立公式行 / d_model / ×10^6）-> 原样保留矢量公式
    non_space = re.sub(r"\s+", "", s)
    if non_space:
        math_cnt = len(_MATH_SYM_RE.findall(non_space))
        digit_cnt = sum(ch.isdigit() for ch in non_space)
        if math_cnt >= 2 and (math_cnt / len(non_space)) >= 0.12:
            return False
        if digit_cnt / len(non_space) >= 0.55:
            return False

    words = _ALPHA_WORD_RE.findall(s)
    if not words:
        return False

    # 去掉全大写缩写（如 PPL / BLEU / GPU / CPU）与带下划线变量名（如 d_model）后统计自然语言单词
    plain_words = [
        w for w in words
        if not (w.isupper() and len(w) <= 5) and len(w) >= 3
    ]
    # 含下划线且只有极少词（如 d_model / P_drop / train_loss）视作变量名保留
    if "_" in s and len(plain_words) <= 1:
        return False

    if in_table:
        # 表格内严格保护：至少 2 个常规英文词（如 "positional embedding..." / "train steps"），
        # 或单个较长常规英文词（如 "Description" / "Summary" / "Method"），避免误翻 base/big/dev/PPL
        if len(plain_words) >= 2:
            return True
        if len(plain_words) == 1 and len(plain_words[0]) >= 6 and plain_words[0].isalpha() and not plain_words[0].isupper():
            # 若旁边混着数学符号或数字（如 "params ×10^6"），仍保留原样不破坏上下标
            if _MATH_SYM_RE.search(s) or any(ch.isdigit() for ch in s):
                return False
            return True
        return False

    # 普通正文块：只要含至少 1 个常规词且不全是公式符号即可翻译
    return len(plain_words) >= 1 or len(words) >= 2


def _detect_table_rects(page) -> list[tuple[float, float, float, float]]:
    """综合 PyMuPDF find_tables() 与三线表水平线聚类，检测页面内所有表格区域。"""
    rects: list[tuple[float, float, float, float]] = []
    try:
        finder = page.find_tables()
        for tb in getattr(finder, "tables", []) or []:
            x0, y0, x1, y1 = [float(v) for v in tb.bbox]
            if (x1 - x0) > 40 and (y1 - y0) > 20:
                rects.append((x0 - 3.0, y0 - 3.0, x1 + 3.0, y1 + 3.0))
    except Exception:
        pass

    # 补充检测学术论文常见无竖线「三线表」：至少 3 条水平线段共享相近左右范围
    try:
        pw = float(page.rect.width)
        h_lines: list[tuple[float, float, float]] = []  # (y, x0, x1)
        for d in page.get_drawings():
            r = d.get("rect")
            if r is None:
                continue
            x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
            if (y1 - y0) <= 2.5 and (x1 - x0) >= pw * 0.32:
                h_lines.append(((y0 + y1) / 2.0, x0, x1))
        h_lines.sort(key=lambda t: t[0])
        # 按左右边界近似分组
        groups: list[list[tuple[float, float, float]]] = []
        for ln in h_lines:
            placed = False
            for grp in groups:
                ref = grp[0]
                if abs(ln[1] - ref[1]) <= 18.0 and abs(ln[2] - ref[2]) <= 18.0:
                    # 同一张表的相邻横线间距不会太大（< 页面高度 55%）
                    if ln[0] - grp[-1][0] <= float(page.rect.height) * 0.55:
                        grp.append(ln)
                        placed = True
                        break
            if not placed:
                groups.append([ln])
        for grp in groups:
            if len(grp) >= 3:
                tx0 = min(g[1] for g in grp) - 3.0
                tx1 = max(g[2] for g in grp) + 3.0
                ty0 = grp[0][0] - 3.0
                ty1 = grp[-1][0] + 3.0
                if (ty1 - ty0) >= 25.0:
                    rects.append((tx0, ty0, tx1, ty1))
    except Exception:
        pass
    return rects


def _rect_overlap_ratio(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    area_a = max(1e-3, (a[2] - a[0]) * (a[3] - a[1]))
    return ((ix1 - ix0) * (iy1 - iy0)) / area_a


def _is_tabular_block(blk: dict, table_rects: list[tuple[float, float, float, float]]) -> bool:
    """判断一个 dict 文本块是否位于表格内，或其内部存在真正的多行多列对齐结构。"""
    bx = tuple(float(v) for v in blk["bbox"])
    for tr in table_rects:
        if _rect_overlap_ratio(bx, tr) >= 0.35:
            return True

    # 不在显式表格边框内时，要求至少 2 个水平行呈现多列分离（避免单行行内公式空格被误切为表格）
    line_boxes: list[tuple[float, float, float, float, float]] = []
    wide_gap_lines = 0
    for ln in blk.get("lines", []):
        spans = [sp for sp in ln.get("spans", []) if sp.get("text", "").strip()]
        if not spans:
            continue
        spans_sorted = sorted(spans, key=lambda sp: float(sp["bbox"][0]))
        has_wide_gap = False
        for prev_sp, cur_sp in zip(spans_sorted, spans_sorted[1:]):
            gap = float(cur_sp["bbox"][0]) - float(prev_sp["bbox"][2])
            sz = max(float(prev_sp.get("size", 10.0)), float(cur_sp.get("size", 10.0)))
            if gap > sz * 2.2:
                has_wide_gap = True
                break
        if has_wide_gap:
            wide_gap_lines += 1
        lx0, ly0, lx1, ly1 = [float(v) for v in ln["bbox"]]
        sz0 = max(float(sp.get("size", 10.0)) for sp in spans)
        line_boxes.append(((ly0 + ly1) / 2.0, lx0, lx1, max(6.0, ly1 - ly0), sz0))

    if wide_gap_lines >= 2:
        return True

    # 检查是否存在至少 2 个不同高度行均包含水平分离的多个 line 对象
    split_row_ys: list[float] = []
    for i in range(len(line_boxes)):
        yc1, x10, x11, h1, sz1 = line_boxes[i]
        for j in range(i + 1, len(line_boxes)):
            yc2, x20, x21, h2, sz2 = line_boxes[j]
            if abs(yc1 - yc2) <= max(h1, h2) * 0.55:
                gap = max(x20 - x11, x10 - x21)
                if gap > max(sz1, sz2) * 1.4:
                    yc_mid = (yc1 + yc2) / 2.0
                    if not any(abs(yc_mid - ry) <= max(h1, h2) for ry in split_row_ys):
                        split_row_ys.append(yc_mid)
    return len(split_row_ys) >= 2


def _extract_cells_from_tabular_block(pno: int, blk: dict) -> list[PdfTextBlock]:
    """将表格/多列块按真实行列间距拆分为独立单元格，只保留真正需要翻译的自然语言单元格。"""
    raw_spans: list[dict] = []
    for ln in blk.get("lines", []):
        for sp in ln.get("spans", []):
            txt = sp.get("text", "")
            if not txt or not txt.strip():
                continue
            x0, y0, x1, y1 = [float(v) for v in sp["bbox"]]
            raw_spans.append(
                {
                    "x0": x0,
                    "y0": y0,
                    "x1": x1,
                    "y1": y1,
                    "yc": (y0 + y1) / 2.0,
                    "h": max(6.0, y1 - y0),
                    "size": float(sp.get("size", 10.0)),
                    "color": int(sp.get("color", 0)),
                    "flags": int(sp.get("flags", 0)),
                    "text": txt,
                }
            )
    if not raw_spans:
        return []

    # 1. 按垂直中心归为水平行（兼顾上下标略偏的 span）
    raw_spans.sort(key=lambda s: (s["yc"], s["x0"]))
    rows: list[list[dict]] = []
    for sp in raw_spans:
        if not rows:
            rows.append([sp])
            continue
        cur_row = rows[-1]
        avg_yc = sum(r["yc"] for r in cur_row) / len(cur_row)
        max_h = max(max(r["h"] for r in cur_row), sp["h"])
        if abs(sp["yc"] - avg_yc) <= max_h * 0.65:
            cur_row.append(sp)
        else:
            rows.append([sp])

    # 2. 行内按水平间距切分成独立单元格（紧凑词合并，跨列间距严格断开）
    cells: list[PdfTextBlock] = []
    for row in rows:
        row.sort(key=lambda s: s["x0"])
        groups: list[list[dict]] = []
        for sp in row:
            if not groups:
                groups.append([sp])
                continue
            prev = groups[-1][-1]
            gap = sp["x0"] - prev["x1"]
            ref_sz = max(prev["size"], sp["size"], 8.0)
            if gap <= ref_sz * 1.1:
                groups[-1].append(sp)
            else:
                groups.append([sp])

        for grp in groups:
            # 拼接单元格内相邻 span（若存在词间空白补空格）
            pieces: list[str] = []
            for idx_s, sp in enumerate(grp):
                t = sp["text"]
                if idx_s > 0:
                    prev_s = grp[idx_s - 1]
                    gap = sp["x0"] - prev_s["x1"]
                    if (
                        gap > sp["size"] * 0.16
                        and pieces
                        and not pieces[-1].endswith(" ")
                        and not t.startswith(" ")
                    ):
                        pieces.append(" ")
                pieces.append(t)
            cell_text = re.sub(r"\s+", " ", "".join(pieces)).strip()
            # 检测 LaTeX 数学上下标组合（如 d + 小字号 model -> "dmodel"、×10^6）或短斜体数学变量
            max_sz = max(s["size"] for s in grp)
            has_script = len(grp) >= 2 and any(s["size"] < max_sz * 0.82 for s in grp)
            has_italic = any(bool(s["flags"] & 2) for s in grp)
            word_cnt = len(_ALPHA_WORD_RE.findall(cell_text))
            if has_script and word_cnt <= 2:
                continue
            if has_italic and word_cnt <= 1 and len(cell_text) <= 12:
                continue
            if not _should_translate_pdf_text(cell_text, in_table=True):
                continue

            total_w = sum(max(1, len(s["text"].strip())) for s in grp)
            avg_sz = sum(s["size"] * max(1, len(s["text"].strip())) for s in grp) / total_w
            avg_sz = max(6.5, min(36.0, avg_sz))
            bold_w = sum(max(1, len(s["text"].strip())) for s in grp if s["flags"] & 16)
            col_w: dict[int, int] = {}
            for s in grp:
                col_w[s["color"]] = col_w.get(s["color"], 0) + max(1, len(s["text"].strip()))
            dom_col = max(col_w.items(), key=lambda kv: kv[1])[0]

            cx0 = min(s["x0"] for s in grp)
            cy0 = min(s["y0"] for s in grp)
            cx1 = max(s["x1"] for s in grp)
            cy1 = max(s["y1"] for s in grp)
            cells.append(
                PdfTextBlock(
                    page_index=pno,
                    bbox=(cx0, cy0, cx1, cy1),
                    text=cell_text,
                    font_size=avg_sz,
                    fg_rgb=_int_color_to_rgb(dom_col),
                    is_bold=(bold_w / total_w) >= 0.5,
                    is_ocr=False,
                    in_table=True,
                )
            )
    return cells


def extract_pdf_blocks(path: Path, on_progress=None) -> list[PdfTextBlock]:
    """提取 PDF 每页的可翻译文本块：
    - 表格与多列数据自动下钻到单元格级，跳过纯数字/公式/变量以 100% 保护表格结构；
    - 正文段落合并软换行并保留精确坐标/字号/主色调/粗细；
    - 扫描版纯图页自动 200 DPI 回退离线 RapidOCR。
    """
    import pymupdf

    result: list[PdfTextBlock] = []
    with pymupdf.open(str(path)) as doc:
        total_pages = len(doc)
        for pno, page in enumerate(doc):
            if on_progress is not None:
                on_progress(f"解析版面与表格 第 {pno + 1}/{total_pages} 页", pno, total_pages)
            table_rects = _detect_table_rects(page)
            raw_dict = page.get_text("dict")
            page_blocks: list[PdfTextBlock] = []
            has_any_native_text = False

            for blk in raw_dict.get("blocks", []):
                if blk.get("type") != 0:
                    continue  # 跳过图片块 (type == 1)

                # 快速确认是否包含任何非空文本
                has_txt = any(
                    sp.get("text", "").strip()
                    for ln in blk.get("lines", [])
                    for sp in ln.get("spans", [])
                )
                if not has_txt:
                    continue
                has_any_native_text = True

                # 表格 / 多列块：按单元格拆分并严格过滤纯数字/符号，绝不合并破坏列对齐
                if _is_tabular_block(blk, table_rects):
                    page_blocks.extend(_extract_cells_from_tabular_block(pno, blk))
                    continue

                raw_lines: list[str] = []
                size_w = 0.0
                bold_w = 0.0
                total_w = 0.0
                color_weights: dict[int, float] = {}

                for ln in blk.get("lines", []):
                    ln_parts: list[str] = []
                    for sp in ln.get("spans", []):
                        txt = sp.get("text", "")
                        if not txt:
                            continue
                        ln_parts.append(txt)
                        n = len(txt.strip())
                        if n > 0:
                            sz = float(sp.get("size", 11.0))
                            size_w += sz * n
                            total_w += n
                            if int(sp.get("flags", 0)) & 16:
                                bold_w += n
                            col = int(sp.get("color", 0))
                            color_weights[col] = color_weights.get(col, 0.0) + n
                    joined = "".join(ln_parts).strip()
                    if joined:
                        raw_lines.append(joined)

                text = _clean_pdf_lines(raw_lines)
                if _is_display_math_block(blk, text):
                    continue
                if not _should_translate_pdf_text(text, in_table=False):
                    continue

                avg_sz = (size_w / total_w) if total_w > 0 else 11.0
                avg_sz = max(6.5, min(42.0, avg_sz))
                dom_col = max(color_weights.items(), key=lambda kv: kv[1])[0] if color_weights else 0
                is_bold = (bold_w / total_w) >= 0.5 if total_w > 0 else False
                x0, y0, x1, y1 = [float(v) for v in blk["bbox"]]
                page_blocks.append(
                    PdfTextBlock(
                        page_index=pno,
                        bbox=(x0, y0, x1, y1),
                        text=text,
                        font_size=avg_sz,
                        fg_rgb=_int_color_to_rgb(dom_col),
                        is_bold=is_bold,
                        is_ocr=False,
                        in_table=False,
                    )
                )

            if has_any_native_text:
                page_blocks.sort(key=lambda b: (round(b.bbox[1] / 6.0), b.bbox[0]))
                result.extend(page_blocks)
            else:
                # 扫描版纯图页：200 DPI 渲染并回退离线 RapidOCR（保留分块精确坐标）
                if on_progress is not None:
                    on_progress(f"扫描页 OCR 识别 第 {pno + 1}/{total_pages} 页", pno, total_pages)
                dpi = 200
                pix = page.get_pixmap(dpi=dpi)
                ocr_blocks = ocr.recognize_blocks_bytes(pix.tobytes("png"))
                scale = 72.0 / dpi
                for ob in ocr_blocks:
                    if not _should_translate_pdf_text(ob["text"], in_table=False):
                        continue
                    ox0, oy0, ox1, oy1 = ob["bbox"]
                    px0, py0, px1, py1 = ox0 * scale, oy0 * scale, ox1 * scale, oy1 * scale
                    est_sz = max(7.5, min(28.0, (py1 - py0) * 0.72))
                    result.append(
                        PdfTextBlock(
                            page_index=pno,
                            bbox=(px0, py0, px1, py1),
                            text=ob["text"],
                            font_size=est_sz,
                            fg_rgb=(17, 24, 39),
                            is_bold=False,
                            is_ocr=True,
                            in_table=False,
                        )
                    )
            if on_progress is not None:
                on_progress(f"解析完成 第 {pno + 1}/{total_pages} 页", pno + 1, total_pages)
    return result


def _expand_pdf_rect_safely(
    idx: int,
    blocks: list[PdfTextBlock],
    page_rect,
):
    """在不碰撞同页其它文本块的前提下，略微释放下方空白行距；表格单元格严格限制在原框内不压线。"""
    import pymupdf

    cur = blocks[idx]
    x0, y0, x1, y1 = cur.bbox
    if cur.in_table:
        # 表格单元格绝不跨行向下扩展，防止盖住横线或压到下一行数据
        return pymupdf.Rect(
            max(float(page_rect.x0) + 1.0, x0 - 1.0),
            max(float(page_rect.y0) + 1.0, y0 - 0.5),
            min(float(page_rect.x1) - 1.0, x1 + 2.0),
            min(float(page_rect.y1) - 1.0, y1 + 1.5),
        )

    orig_h = max(8.0, y1 - y0)

    # 查找正下方（水平有交集）最近的文本块顶边
    next_top = float(page_rect.y1) - 10.0
    for j, other in enumerate(blocks):
        if j == idx:
            continue
        ox0, oy0, ox1, _oy1 = other.bbox
        if oy0 >= y1 - 1.0 and min(x1, ox1) - max(x0, ox0) > 4.0:
            next_top = min(next_top, oy0 - 2.5)

    extra_h = max(0.0, min(next_top - y1, max(orig_h * 0.35, 10.0), 22.0))
    return pymupdf.Rect(
        max(float(page_rect.x0) + 1.0, x0 - 1.0),
        max(float(page_rect.y0) + 1.0, y0 - 0.5),
        min(float(page_rect.x1) - 1.0, x1 + 2.0),
        min(float(page_rect.y1) - 1.0, y1 + extra_h),
    )


def _build_pdf_css(reg_font: str, bold_font: str) -> str:
    rules = []
    if reg_font:
        rules.append(
            f"@font-face {{ font-family: ZtrFont; src: url({reg_font}); font-weight: normal; }}"
        )
    if bold_font:
        rules.append(
            f"@font-face {{ font-family: ZtrFont; src: url({bold_font}); font-weight: bold; }}"
        )
    fam = "ZtrFont, sans-serif" if reg_font else "sans-serif"
    rules.append(
        f"* {{ font-family: {fam}; margin: 0; padding: 0; line-height: 1.22; }}"
    )
    return "\n".join(rules)


def rebuild_pdf(
    src_path: Path,
    blocks: list[PdfTextBlock],
    translations: list[str],
    out_path: Path,
    bilingual: bool = False,
    on_progress=None,
) -> Path:
    """原位保真回写 PDF（保留图片/线条/版式）；bilingual=True 时生成左右并排双语对照 PDF。"""
    import pymupdf

    src_path = Path(src_path)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    font_dir, reg_font, bold_font = find_cjk_fonts()
    archive = pymupdf.Archive(str(font_dir)) if font_dir else None
    css = _build_pdf_css(reg_font, bold_font)

    # 按页分组（保持与 translations 对齐）
    by_page: dict[int, list[tuple[PdfTextBlock, str]]] = {}
    for blk, t in zip(blocks, translations):
        by_page.setdefault(blk.page_index, []).append((blk, t))

    trans_doc = pymupdf.open(str(src_path))
    try:
        total_pages = len(trans_doc)
        render_pages = sorted(by_page.keys())
        n_render = max(1, len(render_pages))
        for step_i, pno in enumerate(render_pages, 1):
            items = by_page[pno]
            if pno < 0 or pno >= total_pages:
                continue
            if on_progress is not None:
                on_progress(
                    f"正在保真回写译文 第 {pno + 1}/{total_pages} 页",
                    step_i - 1,
                    n_render,
                )
            page = trans_doc[pno]
            page_rect = page.rect

            # 轻量 72 DPI（1px = 1pt）采样每块精确背景色与扫描页文字色
            pix = page.get_pixmap(dpi=72, alpha=False)
            arr_rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                pix.height, pix.width, 3
            )

            page_blocks = [b for b, _ in items]
            sampled_bg: list[tuple[int, int, int]] = []
            sampled_fg: list[tuple[int, int, int]] = []
            has_native_redact = False

            for blk, t in items:
                bg_rgb, _std = _sample_border_bg(arr_rgb, blk.bbox, pad=2)
                fg_rgb = (
                    _sample_fg_color(arr_rgb, blk.bbox, bg_rgb)
                    if blk.is_ocr
                    else _ensure_contrast(blk.fg_rgb, bg_rgb)
                )
                sampled_bg.append(bg_rgb)
                sampled_fg.append(fg_rgb)

                if not blk.is_ocr:
                    # 原生 PDF 文字：fill=False 无痕删除文字对象，完全保留底图/色块/表格线
                    r = pymupdf.Rect(blk.bbox)
                    page.add_redact_annot(r, fill=False)
                    has_native_redact = True

            if has_native_redact:
                page.apply_redactions(
                    images=pymupdf.PDF_REDACT_IMAGE_NONE,
                    graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                )

            # 对扫描页 OCR 块：用采样背景色平滑盖住光栅原字
            for (blk, _t), bg_rgb in zip(items, sampled_bg):
                if blk.is_ocr:
                    r = pymupdf.Rect(blk.bbox).irect
                    r_pad = pymupdf.Rect(
                        max(page_rect.x0, r.x0 - 1),
                        max(page_rect.y0, r.y0 - 1),
                        min(page_rect.x1, r.x1 + 1),
                        min(page_rect.y1, r.y1 + 1),
                    )
                    bg01 = (bg_rgb[0] / 255.0, bg_rgb[1] / 255.0, bg_rgb[2] / 255.0)
                    page.draw_rect(r_pad, color=None, fill=bg01)

            # 逐块写入译文（支持自动换行、自动微缩字号与安全向下借用行距）
            for idx, ((blk, t), fg_rgb) in enumerate(zip(items, sampled_fg)):
                text_out = (t or "").strip() or blk.text
                draw_rect = _expand_pdf_rect_safely(idx, page_blocks, page_rect)
                if draw_rect.width < 6 or draw_rect.height < 6:
                    continue
                hex_col = f"#{fg_rgb[0]:02x}{fg_rgb[1]:02x}{fg_rgb[2]:02x}"
                weight = "bold" if blk.is_bold else "normal"
                escaped = html.escape(text_out).replace("\n", "<br/>")
                snippet = (
                    f'<div style="font-size:{blk.font_size:.1f}pt;'
                    f'font-weight:{weight};color:{hex_col};">{escaped}</div>'
                )
                page.insert_htmlbox(draw_rect, snippet, css=css, archive=archive)

            if on_progress is not None:
                on_progress(
                    f"已完成保真回写 第 {pno + 1}/{total_pages} 页",
                    step_i,
                    n_render,
                )

        if bilingual:
            # 生成左右并排双语对照 PDF（左原版、右译版，保留书签目录）
            orig_doc = pymupdf.open(str(src_path))
            bi_doc = pymupdf.open()
            try:
                gap = 12.0
                for pno in range(len(orig_doc)):
                    if on_progress is not None:
                        on_progress(
                            f"正在拼接左右双语对照 第 {pno + 1}/{len(orig_doc)} 页",
                            pno + 1,
                            len(orig_doc),
                        )
                    r_orig = orig_doc[pno].rect
                    r_trans = trans_doc[pno].rect
                    w_total = r_orig.width + gap + r_trans.width
                    h_total = max(r_orig.height, r_trans.height)
                    bi_page = bi_doc.new_page(width=w_total, height=h_total)
                    bi_page.show_pdf_page(
                        pymupdf.Rect(0, 0, r_orig.width, r_orig.height),
                        orig_doc,
                        pno,
                    )
                    mid_x = r_orig.width + gap / 2.0
                    bi_page.draw_line(
                        pymupdf.Point(mid_x, 12),
                        pymupdf.Point(mid_x, h_total - 12),
                        color=(0.78, 0.82, 0.88),
                        width=0.8,
                    )
                    bi_page.show_pdf_page(
                        pymupdf.Rect(
                            r_orig.width + gap,
                            0,
                            r_orig.width + gap + r_trans.width,
                            r_trans.height,
                        ),
                        trans_doc,
                        pno,
                    )
                toc = orig_doc.get_toc()
                if toc:
                    bi_doc.set_toc(toc)
                if on_progress is not None:
                    on_progress("正在压缩嵌入字体并写入双语 PDF 文件…", 0, 0)
                try:
                    bi_doc.subset_fonts()
                except Exception:
                    pass
                bi_doc.save(str(out_path), garbage=3, deflate=True)
            finally:
                bi_doc.close()
                orig_doc.close()
        else:
            if on_progress is not None:
                on_progress("正在压缩嵌入字体并写入 PDF 文件…", 0, 0)
            try:
                trans_doc.subset_fonts()
            except Exception:
                pass
            trans_doc.save(str(out_path), garbage=3, deflate=True)
    finally:
        trans_doc.close()

    return out_path


def render_pdf_first_page_png(path: Path, dpi: int = 120) -> bytes:
    """将 PDF 第一页渲染为 PNG 字节流，供文件翻译页缩略图/大图预览使用。"""
    import pymupdf

    with pymupdf.open(str(path)) as doc:
        if len(doc) == 0:
            return b""
        pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
        return pix.tobytes("png")


# ============================================================================
# 2. 图片原图抹底 & 自适应嵌字回写
# ============================================================================


def _wrap_text_to_width(text: str, font, max_w: int, draw) -> list[str]:
    """智能按宽度折行：中文按字断开，英文尽量按词断开，过长单词硬切。"""
    max_w = max(12, max_w)
    out_lines: list[str] = []
    for raw_para in text.splitlines() or [""]:
        para = raw_para.strip()
        if not para:
            continue
        # 按「英文词+尾随空格」或「单个字符」切分为原子 token
        tokens = re.findall(r"[A-Za-z0-9_'-]+\s*|\S\s*|\s+", para)
        cur = ""
        for tok in tokens:
            cand = cur + tok
            if draw.textlength(cand.rstrip(), font=font) <= max_w:
                cur = cand
                continue
            if cur.strip():
                out_lines.append(cur.rstrip())
                cur = tok.lstrip()
            else:
                # 单个超长英文词超出框宽，按字符拆
                buf = ""
                for ch in tok:
                    if buf and draw.textlength(buf + ch, font=font) > max_w:
                        out_lines.append(buf)
                        buf = ch
                    else:
                        buf += ch
                cur = buf
        if cur.strip():
            out_lines.append(cur.rstrip())
    return out_lines or [text]


def _fit_font_and_lines(
    text: str,
    font_path: Path | None,
    box_w: int,
    box_h: int,
    draw,
):
    """二分搜索在 (box_w, box_h) 内能完整放下译文的最大清晰字号。"""
    from PIL import ImageFont

    def _load(sz: int):
        if font_path and font_path.exists():
            return ImageFont.truetype(str(font_path), sz)
        return ImageFont.load_default()

    min_sz = 10
    max_sz = max(min_sz, min(72, int(box_h * 0.92)))
    best = (min_sz, _load(min_sz), [text], 14)

    lo, hi = min_sz, max_sz
    while lo <= hi:
        mid = (lo + hi) // 2
        fnt = _load(mid)
        lines = _wrap_text_to_width(text, fnt, box_w, draw)
        bbox_sample = draw.textbbox((0, 0), "国Ag", font=fnt)
        line_h = max(mid, bbox_sample[3] - bbox_sample[1])
        step_h = int(round(line_h * 1.18))
        total_h = line_h + step_h * (len(lines) - 1)
        max_lw = max((draw.textlength(ln, font=fnt) for ln in lines), default=0.0)
        if total_h <= box_h + 2 and max_lw <= box_w + 2:
            best = (mid, fnt, lines, step_h)
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def rebuild_image(
    src_path: Path,
    ocr_blocks: list[dict],
    translations: list[str],
    out_path: Path,
    bilingual: bool = False,
    on_progress=None,
) -> Path:
    """在原图上智能抹除原文字并自适应嵌字回填译文；bilingual=True 时拼接原译对比图。"""
    import cv2
    from PIL import Image, ImageDraw

    src_path = Path(src_path)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if on_progress is not None:
        on_progress(f"正在智能抹底并回填译文（共 {len(ocr_blocks)} 处文字）…", 0, 0)

    orig_im = Image.open(io.BytesIO(src_path.read_bytes()))
    has_alpha = orig_im.mode in ("RGBA", "LA") or (
        orig_im.mode == "P" and "transparency" in orig_im.info
    )
    alpha_band = orig_im.convert("RGBA").getchannel("A") if has_alpha else None
    orig_rgb = orig_im.convert("RGB")
    arr_rgb = np.array(orig_rgb, dtype=np.uint8)
    work_rgb = arr_rgb.copy()
    h_img, w_img = work_rgb.shape[:2]

    inpaint_mask = np.zeros((h_img, w_img), dtype=np.uint8)
    has_inpaint = False
    draw_jobs: list[tuple[tuple[int, int, int, int], str, tuple[int, int, int]]] = []

    for blk, trans in zip(ocr_blocks, translations):
        text_out = (trans or "").strip() or blk["text"]
        x0, y0, x1, y1 = blk["bbox"]
        ix0 = max(0, int(round(x0)) - 2)
        iy0 = max(0, int(round(y0)) - 2)
        ix1 = min(w_img, int(round(x1)) + 2)
        iy1 = min(h_img, int(round(y1)) + 2)
        if ix1 - ix0 < 4 or iy1 - iy0 < 4:
            continue

        bg_rgb, bg_std = _sample_border_bg(arr_rgb, (ix0, iy0, ix1, iy1), pad=3)
        fg_rgb = _sample_fg_color(arr_rgb, (x0, y0, x1, y1), bg_rgb)

        if bg_std < 6.0:
            # 真正均匀纯色底（白底/纯色卡片/漫画气泡）：中位数精准平涂，零伪影
            work_rgb[iy0:iy1, ix0:ix1] = bg_rgb
        else:
            # 渐变或纹理背景：纳入 OpenCV TELEA 轻量修复掩码，消除色块边界
            inpaint_mask[iy0:iy1, ix0:ix1] = 255
            has_inpaint = True

        draw_jobs.append(((ix0, iy0, ix1, iy1), text_out, fg_rgb))

    if has_inpaint:
        bgr = cv2.cvtColor(work_rgb, cv2.COLOR_RGB2BGR)
        repaired = cv2.inpaint(bgr, inpaint_mask, inpaintRadius=3, flags=cv2.INPAINT_TELEA)
        work_rgb = cv2.cvtColor(repaired, cv2.COLOR_BGR2RGB)

    trans_im = Image.fromarray(work_rgb, mode="RGB")
    draw = ImageDraw.Draw(trans_im)
    font_dir, reg_font, _bold = find_cjk_fonts()
    font_path = (font_dir / reg_font) if (font_dir and reg_font) else None

    for (ix0, iy0, ix1, iy1), text_out, fg_rgb in draw_jobs:
        pad_x = max(2, min(6, (ix1 - ix0) // 20))
        pad_y = max(1, min(4, (iy1 - iy0) // 16))
        box_w = max(10, (ix1 - ix0) - pad_x * 2)
        box_h = max(10, (iy1 - iy0) - pad_y * 2)
        _sz, fnt, lines, step_h = _fit_font_and_lines(text_out, font_path, box_w, box_h, draw)

        sample_bb = draw.textbbox((0, 0), "国Ag", font=fnt)
        line_h = max(8, sample_bb[3] - sample_bb[1])
        total_h = line_h + step_h * (len(lines) - 1)
        cur_y = iy0 + pad_y + max(0, (box_h - total_h) // 2) - sample_bb[1]
        for ln in lines:
            lw = draw.textlength(ln, font=fnt)
            cur_x = ix0 + pad_x + max(0, (box_w - lw) / 2.0)
            draw.text((cur_x, cur_y), ln, fill=fg_rgb, font=fnt)
            cur_y += step_h

    if bilingual:
        sep = 6
        sep_col = (203, 213, 225)
        if w_img > h_img * 1.6:
            # 宽横图：上下拼接对比
            canvas = Image.new("RGB", (w_img, h_img * 2 + sep), sep_col)
            canvas.paste(orig_rgb, (0, 0))
            canvas.paste(trans_im, (0, h_img + sep))
        else:
            # 常规/竖图：左右拼接对比
            canvas = Image.new("RGB", (w_img * 2 + sep, h_img), sep_col)
            canvas.paste(orig_rgb, (0, 0))
            canvas.paste(trans_im, (w_img + sep, 0))
        final_im = canvas
    else:
        if has_alpha and alpha_band is not None and out_path.suffix.lower() in (".png", ".webp"):
            final_im = trans_im.convert("RGBA")
            final_im.putalpha(alpha_band)
        else:
            final_im = trans_im

    ext = out_path.suffix.lower()
    save_kwargs: dict = {}
    if ext in (".jpg", ".jpeg"):
        final_im = final_im.convert("RGB")
        save_kwargs = {"quality": 93, "subsampling": 0}
    elif ext == ".webp":
        save_kwargs = {"quality": 92}
    final_im.save(str(out_path), **save_kwargs)
    return out_path
