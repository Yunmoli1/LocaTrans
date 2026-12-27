"""离线图片 OCR：基于 RapidOCR (ONNXRuntime, 内置 PP-OCRv4 权重，完全离线)。

特点:
  - 懒加载线程安全单例：未触发 OCR 时零启动耗时、零内存占用
  - 通过字节流传入图片，完全规避 OpenCV 在 Windows 中文路径下的读取失败问题
  - 自动按视觉阅读顺序排序，并将同一水平行被拆开的文本框合并为完整行
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

_ENGINE = None
_ENGINE_LOCK = threading.Lock()
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


def _get_engine():
    global _ENGINE
    if _ENGINE is None:
        with _ENGINE_LOCK:
            if _ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR

                _ENGINE = RapidOCR()
    return _ENGINE


def _join_same_line(parts: list[str]) -> str:
    if not parts:
        return ""
    out = parts[0]
    for nxt in parts[1:]:
        if not nxt:
            continue
        if out and _CJK_RE.search(out[-1]) and _CJK_RE.search(nxt[0]):
            out += nxt
        else:
            out += " " + nxt
    return out.strip()


def _merge_row_blocks(
    items: list[tuple[list, str, float]],
    *,
    split_wide_gaps: bool = False,
) -> list[dict]:
    """把 OCR 检测框按从上到下排序，并将垂直中心接近的同行框从左到右拼接。

    返回 [{"bbox": (x0, y0, x1, y1), "text": str, "boxes": [...]}, ...]。
    split_wide_gaps=True 时，同一行中水平间距过大的两列会保持独立（避免双栏/图表被连成一块）。
    """
    boxes: list[tuple[float, float, float, float, float, float, str]] = []
    for box, text, _score in items:
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        yc = (y0 + y1) / 2.0
        h = max(8.0, y1 - y0)
        boxes.append((yc, x0, y0, x1, y1, h, text))

    boxes.sort(key=lambda b: (b[0], b[1]))
    rows: list[list[tuple[float, float, float, float, float, float, str]]] = []
    for b in boxes:
        if not rows:
            rows.append([b])
            continue
        cur_row = rows[-1]
        avg_yc = sum(r[0] for r in cur_row) / len(cur_row)
        avg_h = sum(r[5] for r in cur_row) / len(cur_row)
        if abs(b[0] - avg_yc) <= max(avg_h, b[5]) * 0.55:
            cur_row.append(b)
        else:
            rows.append([b])

    result: list[dict] = []
    for row in rows:
        row.sort(key=lambda r: r[1])
        groups: list[list[tuple[float, float, float, float, float, float, str]]] = []
        for item in row:
            if not groups:
                groups.append([item])
                continue
            prev = groups[-1][-1]
            gap = item[1] - prev[3]
            max_h = max(prev[5], item[5])
            if split_wide_gaps and gap > max_h * 2.4:
                groups.append([item])
            else:
                groups[-1].append(item)

        for grp in groups:
            merged = _join_same_line([r[6] for r in grp])
            if not merged:
                continue
            gx0 = min(r[1] for r in grp)
            gy0 = min(r[2] for r in grp)
            gx1 = max(r[3] for r in grp)
            gy1 = max(r[4] for r in grp)
            result.append(
                {
                    "bbox": (gx0, gy0, gx1, gy1),
                    "text": merged,
                    "boxes": [(r[1], r[2], r[3], r[4]) for r in grp],
                }
            )
    return result


def _raw_detect(image_bytes: bytes, min_score: float = 0.5) -> list[tuple[list, str, float]]:
    if not image_bytes:
        return []
    engine = _get_engine()
    res, _elapse = engine(image_bytes)
    if not res:
        return []
    filtered: list[tuple[list, str, float]] = []
    for item in res:
        if len(item) < 3:
            continue
        box, text, raw_score = item[0], str(item[1]).strip(), item[2]
        try:
            score = float(raw_score)
        except Exception:
            score = 1.0
        if text and score >= min_score:
            filtered.append((box, text, score))
    return filtered


def recognize_blocks_bytes(image_bytes: bytes, min_score: float = 0.5) -> list[dict]:
    """从图片字节流识别带坐标的文本块（双栏/宽间距自动拆块，供原图嵌字与扫描 PDF 回写使用）。"""
    filtered = _raw_detect(image_bytes, min_score=min_score)
    if not filtered:
        return []
    return _merge_row_blocks(filtered, split_wide_gaps=True)


def recognize_blocks_file(path: Path, min_score: float = 0.5) -> list[dict]:
    """从本地图片文件识别带坐标的文本块（支持中文路径）。"""
    return recognize_blocks_bytes(Path(path).read_bytes(), min_score=min_score)


def recognize_bytes(image_bytes: bytes, min_score: float = 0.5) -> list[str]:
    """从图片字节流识别文字行，返回按阅读顺序排好的文本行列表。"""
    filtered = _raw_detect(image_bytes, min_score=min_score)
    if not filtered:
        return []
    return [b["text"] for b in _merge_row_blocks(filtered, split_wide_gaps=False)]


def recognize_file(path: Path, min_score: float = 0.5) -> list[str]:
    """从本地图片文件识别文字（支持中文路径）。"""
    return recognize_bytes(Path(path).read_bytes(), min_score=min_score)


def qimage_to_png_bytes(qimage) -> bytes:
    """将 PySide6 QImage 编码为内存 PNG 字节流，无需落盘临时文件。"""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    qimage.save(buf, "PNG")
    buf.close()
    return bytes(ba.data())
