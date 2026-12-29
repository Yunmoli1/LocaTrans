"""后台工作线程：语言对加载、流式文本翻译、离线 OCR 识别、文件队列翻译。"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from engine import MODEL_CATALOG, Translator, make_passthrough, resolve_auto_pair
import formats
import glossary
import model_manager
import ocr


class PairWorker(QThread):
    """后台准备一个语言对：权重缺失时先从镜像下载，再加载引擎。"""

    ok = Signal(tuple, object)  # (源, 目标), Translator
    fail = Signal(str)

    def __init__(self, pair: tuple[str, str]) -> None:
        super().__init__()
        self.pair = pair

    def run(self) -> None:
        try:
            cat = MODEL_CATALOG[self.pair]
            if not Translator.is_downloaded(*self.pair):
                model_manager.download_model(cat["repo"], cat["model"])
            if cat.get("family") == "nllb":
                model_manager.ensure_nllb_tokenizer()
            translator = Translator.for_pair(*self.pair)
            self.ok.emit(self.pair, translator)
        except Exception as exc:
            self.fail.emit(str(exc))


class TranslateWorker(QThread):
    """流式翻译线程：每翻完一小块就发一块，可随时取消；异常段自动原文兜底。"""

    chunk = Signal(list, int, int)  # 新完成的译文行列表, 已翻译数, 需翻译总数
    finished_ok = Signal(float, int, int, bool, int)  # 耗时秒, 已翻译数, 总数, 是否中断, 失败段数
    fail = Signal(str)

    def __init__(
        self,
        translator: Translator,
        sentences: list[str],
        glossary_applier=None,
    ) -> None:
        super().__init__()
        self.translator = translator
        self.sentences = sentences
        self.glossary_applier = glossary_applier
        self._cancelled = False
        self._stopped = False

    def cancel(self) -> None:
        self._cancelled = True

    def _should_stop(self) -> bool:
        if self._cancelled:
            self._stopped = True
            return True
        return False

    def run(self) -> None:
        try:
            t0 = time.perf_counter()
            done = 0
            total = 0
            errors: list[tuple[int, str]] = []
            gen = self.translator.translate_stream(
                self.sentences,
                chunk_size=16,
                passthrough=make_passthrough(self.translator.pair[1]),
                should_stop=self._should_stop,
                sentence_split=True,
                join_sep=self.translator.join_sep,
                split_lang=self.translator.split_lang,
                errors=errors,
                glossary=self.glossary_applier,
            )
            for block, d, t in gen:
                self.chunk.emit(block, d, t)
                done, total = d, t
            failed_lines = len({li for li, _ in errors})
            self.finished_ok.emit(
                time.perf_counter() - t0, done, total, self._stopped, failed_lines
            )
        except Exception as exc:
            self.fail.emit(str(exc))


class OcrWorker(QThread):
    """后台图片 OCR 识别线程，避免 RapidOCR 首次加载或推理阻塞界面。"""

    ok = Signal(list, float)  # 识别出的文本行列表, 耗时秒
    fail = Signal(str)

    def __init__(
        self,
        *,
        image_bytes: bytes | None = None,
        image_path: Path | None = None,
    ) -> None:
        super().__init__()
        self.image_bytes = image_bytes
        self.image_path = image_path

    def run(self) -> None:
        try:
            t0 = time.perf_counter()
            if self.image_bytes is not None:
                lines = ocr.recognize_bytes(self.image_bytes)
            elif self.image_path is not None:
                lines = ocr.recognize_file(self.image_path)
            else:
                lines = []
            self.ok.emit(lines, time.perf_counter() - t0)
        except Exception as exc:
            self.fail.emit(str(exc))


class FileWorker(QThread):
    """文件队列翻译：逐个文件 提取→流式翻译→保真渲染保存（全阶段实时进度回报）。"""

    file_started = Signal(str, int, int)  # 路径, 当前序号(1-based), 总文件数
    file_stage = Signal(str, str)  # 路径, 阶段标签（如 "解析中" / "翻译中" / "写入保存中"）
    file_done = Signal(str, str, str)  # 路径, 状态, 输出路径
    file_progress = Signal(str, int, int)  # 状态文本, 已完成数, 总数(<=0 为流动动画)
    all_done = Signal()

    def __init__(
        self,
        files: list[Path],
        translator: Translator,
        bilingual: bool,
        central_root: Path | None,
        glossary_applier=None,
        *,
        auto_detect: bool = False,
        glossary_enabled: bool = True,
    ) -> None:
        super().__init__()
        self.files = files
        self.translator = translator
        self.bilingual = bilingual
        self.central_root = central_root  # None = 保存到原文件旁
        self.glossary_applier = glossary_applier
        self.auto_detect = auto_detect
        self.glossary_enabled = glossary_enabled
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        n_files = len(self.files)
        for idx, f in enumerate(self.files, 1):
            if self._cancelled:
                self.file_done.emit(str(f), "已跳过", "")
                continue
            self.file_started.emit(str(f), idx, n_files)
            try:
                prefix = f"[{idx}/{n_files}] {f.name}"

                def _emit_stage(stage_msg: str, d: int, t: int) -> None:
                    self.file_progress.emit(f"{prefix} · {stage_msg}", d, t)

                self.file_stage.emit(str(f), f"解析中 {idx}/{n_files}")
                sf = formats.load(f, on_progress=_emit_stage)
                texts = [u.text for u in sf.units]
                if not texts:
                    suf = f.suffix.lower()
                    if suf == ".pdf":
                        msg = "无可翻译内容（可能为空白 PDF）"
                    elif suf in ocr.IMAGE_EXTS:
                        msg = "未识别到可翻译文字"
                    else:
                        msg = "无可翻译内容"
                    self.file_done.emit(str(f), msg, "")
                    continue

                file_tr = self.translator
                file_applier = self.glossary_applier
                if self.auto_detect:
                    sample = "\n".join(t for t in texts[:40] if t.strip())[:2000]
                    new_pair = resolve_auto_pair(
                        sample, file_tr.pair, downloaded_only=True
                    )
                    if new_pair is not None and new_pair != file_tr.pair:
                        try:
                            file_tr = Translator.for_pair(*new_pair)
                            gkey = f"{new_pair[0].split('_')[0]}>{new_pair[1].split('_')[0]}"
                            file_applier = (
                                glossary.build_applier(gkey)
                                if self.glossary_enabled
                                else None
                            )
                            self.file_progress.emit(
                                f"{prefix} · 自动识别并切换为 {file_tr.label}", 0, 0
                            )
                        except Exception:
                            pass

                passthrough = make_passthrough(file_tr.pair[1])
                self.file_stage.emit(str(f), f"翻译中 {idx}/{n_files}")
                translations: list[str] = []
                errors: list[tuple[int, str]] = []
                gen = file_tr.translate_stream(
                    texts,
                    passthrough=passthrough,
                    should_stop=lambda: self._cancelled,
                    sentence_split=True,
                    join_sep=file_tr.join_sep,
                    split_lang=file_tr.split_lang,
                    errors=errors,
                    glossary=file_applier,
                )
                for block, d, t in gen:
                    translations.extend(block)
                    self.file_progress.emit(
                        f"{prefix} · 翻译中 ({file_tr.label}) · {d}/{t} 段",
                        d,
                        t,
                    )
                # 引擎保证中断/异常时均以原文补齐，译文数量始终与单元一致
                failed_lines = len({li for li, _ in errors})
                if self._cancelled:
                    status = "已中断(部分翻译)"
                elif failed_lines:
                    status = f"完成（{failed_lines} 段失败，保留原文）"
                else:
                    status = "完成"

                self.file_stage.emit(str(f), f"写入保存中 {idx}/{n_files}")
                self.file_progress.emit(f"{prefix} · 正在生成并写入译本文件…", 0, 0)
                out = formats.resolve_out_path(f, self.central_root)
                formats.rebuild(sf, translations, out, self.bilingual, on_progress=_emit_stage)
                self.file_done.emit(str(f), status, str(out))
            except Exception as exc:
                self.file_done.emit(str(f), f"失败: {exc}", "")
        self.all_done.emit()
