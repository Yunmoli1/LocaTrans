"""翻译引擎：CTranslate2 + Opus-MT / NLLB 权重的薄封装。

这是项目的核心资产，与界面完全解耦——
CLI、将来的本地 HTTP 服务、Pot-app 注册接口都复用这一层。
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from pathlib import Path

from paths import app_root

ROOT = app_root()
MODELS_DIR = ROOT / "models"

# 含 CJK 汉字/全角符号的字符（用于判断一行是否已是中文，跳过翻译）
_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")


def is_mostly_cjk(text: str, threshold: float = 0.4) -> bool:
    """判断一行文本是否以中文为主（对英→中翻译应原样跳过）。

    混排行硬送进英→中模型会产生大量 <unk> 乱码，因此中文为主的行直接透传。
    """
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return True
    hits = sum(1 for c in chars if _CJK_RE.match(c))
    return hits / len(chars) >= threshold


def _has_letter(text: str) -> bool:
    """是否含有任何语言的字母（Unicode 感知；西里尔/希腊/阿拉伯等也算字母）。

    不能用 ASCII 正则：否则俄文/韩文等非拉丁文本会被误判成"无字母的装饰线"。
    """
    return any(ch.isalpha() for ch in text)


# 各目标语言的"本族文字"判定（透传 = 该行已基本是目标语言，或无字母数字）
_SCRIPT_RES = {
    "zh": re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]"),
    "ja": re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]"),
    "ko": re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]"),
    "ru": re.compile(r"[\u0400-\u04ff]"),
    "latin": re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]"),
}

# 假名：出现即说明该行是日文（汉字判定无法区分日文汉字与中文）
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = _SCRIPT_RES["ko"]
_CJK_ANY_RE = re.compile(
    r"[\u3040-\u30ff\uac00-\ud7af\u1100-\u11ff\u3130-\u318f"
    r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]"
)


def _script_ratio(text: str, script_re: re.Pattern) -> float:
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 1.0
    hits = sum(1 for c in chars if script_re.match(c))
    return hits / len(chars)


def make_passthrough(target_lang: str):
    """按目标语言生成透传判定函数：已是目标语言的行 / 纯符号行原样跳过。

    透传既避免把目标语言文本硬塞进模型产生 <unk> 乱码，也节省时间。
    判定顺序（先后有讲究）：
      1. 纯符号装饰行（无字母且无任何 CJK 字符，如 ------）→ 透传
      2. CJK 互斥判定（中日韩共享汉字区段，必须先排除其它 CJK 语言）：
         中文目标: 含假名或谚文 → 是日文/韩文，必须翻译
         日文目标: 不含假名 → 大概率是中文（纯汉字），必须翻译
      3. 目标文字占比 ≥40% → 已是目标语言，透传
    """
    base_lang = target_lang.split("_")[0]
    script_re = _SCRIPT_RES.get(
        {
            "en": "latin",
            "de": "latin",
            "fr": "latin",
            "es": "latin",
            "ru": "ru",
            "zh": "zh",
            "ja": "ja",
            "ko": "ko",
        }.get(base_lang, "latin")
    )

    def passthrough(text: str) -> bool:
        if not _has_letter(text) and not _CJK_ANY_RE.search(text):
            return True
        if base_lang == "zh":
            if _KANA_RE.search(text) or _HANGUL_RE.search(text):
                return False
        elif base_lang == "ja":
            if not _KANA_RE.search(text):
                return False
        return _script_ratio(text, script_re) >= 0.4

    return passthrough


def should_passthrough(text: str) -> bool:
    """英文目标的透传判定（保留供脚本/测试直接调用）。"""
    return make_passthrough("en")(text)


# ---- 复读抑制 ----

# 1. 连续重复≥3次的多字片段（允许中间夹杂空格，如 "你好 你好 你好"）折叠为1次
_REPEAT_RE = re.compile(r"(.{2,}?)(?:\s*\1){2,}")
# 2. 空白分隔的连续相同 CJK 词/单字（如 "人 人"、"水 水"、"你好 你好"），不误伤无空格正常叠词（"谢谢"/"慢慢"）
_CJK_SPACED_REPEAT_RE = re.compile(
    r"([\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]+)(?:\s+\1)+"
)
# 3. 整条短译文恰好完全由同一个 2+ 字词组重复 2 遍构成（如 "计算机计算机"、"苹果苹果"、"您好，您好。"）
_WHOLE_DUP_RE = re.compile(r"^(.{2,}?)(?:[\s,，、]+\1|\1)([。！？.!?]*)$")
_KEEP_ABAB_ZH = {
    "研究", "讨论", "休息", "考虑", "商量", "整理", "清理", "检查", "打听", "了解",
    "学习", "体验", "感受", "思考", "放松", "沟通", "交流", "测试", "尝试", "练习",
    "复习", "预习", "打扫", "收拾", "活动", "锻炼", "溜达", "介绍", "解释", "准备",
}


def collapse_repeats(text: str) -> str:
    """抑制 NMT 对短输入的复读（如 computer→计算机计算机、human→人 人、Name→名称名称名称…），保留正常叠词。"""
    prev = None
    while prev != text:
        prev = text
        text = _REPEAT_RE.sub(r"\1", text)
        text = _CJK_SPACED_REPEAT_RE.sub(r"\1", text)
    s = text.strip()
    m = _WHOLE_DUP_RE.match(s)
    if m:
        unit, punct = m.group(1).strip(), m.group(2)
        if unit and unit not in _KEEP_ABAB_ZH:
            return unit + punct
    return text


# ---- 句子与长文本切分 ----

_SPLITTERS: dict[str, object] = {}
# 兜底断句：拉丁句末标点后需跟空白，CJK 句末标点后无需空白，同时保留紧跟的右引号/右括号
_FALLBACK_SPLIT_RE = re.compile(
    r"(?:(?<=[.!?])\s+)|(?:(?<=[。！？…])(?=\S))"
)
# pysbd 对中文引号有时会把右引号切到下一句开头（如 "“第三句？" | "”第四句"），仅合并明确的右引号/右括号
_LEADING_CLOSERS_RE = re.compile(r"^([”’」』》】）\)\]]+)(.*)$", re.DOTALL)

# 超长句分层切分规则：优先强子句标点 → 弱子句标点 → 空白
_STRONG_CLAUSE_RE = re.compile(r"(?<=[;；:：—\t])\s*|(?<=--)\s*")
_WEAK_CLAUSE_RE = re.compile(r"(?<=[,，、)）])\s*")
_SPACE_SPLIT_RE = re.compile(r"\s+")
# 分号二级断句：全角分号后非空白即切；半角分号后跟空白或 CJK 字符时切（跳过 &amp; 等实体）
_SEMICOLON_BREAK_RE = re.compile(
    r"(?:(?<=；)(?=\S))|(?:(?<=;)(?:\s+|(?=[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af])))"
)
_HTML_ENTITY_TAIL_RE = re.compile(r"&[A-Za-z0-9#]{1,10};$")


def _split_semicolons(parts: list[str]) -> list[str]:
    """将含分号的长复合句按分号切分，防止小参数 NMT（如 Opus-MT）在后半句提前结束漏译。"""
    out: list[str] = []
    for seg in parts:
        if "；" not in seg and ";" not in seg:
            out.append(seg)
            continue
        start = 0
        for m in _SEMICOLON_BREAK_RE.finditer(seg):
            cut = m.start()
            # 跳过 &amp; / &#39; 等 HTML 实体
            if _HTML_ENTITY_TAIL_RE.search(seg[start:cut]):
                continue
            piece = seg[start:cut].strip()
            if piece:
                out.append(piece)
            start = m.end()
        tail = seg[start:].strip()
        if tail:
            out.append(tail)
    return out


def _fix_split_quotes(parts: list[str]) -> list[str]:
    """把被误切到下一句开头的右引号/右括号粘回上一句末尾。"""
    if len(parts) <= 1:
        return parts
    fixed = [parts[0]]
    for part in parts[1:]:
        m = _LEADING_CLOSERS_RE.match(part)
        if m and fixed:
            closers, rest = m.group(1), m.group(2).strip()
            fixed[-1] = fixed[-1] + closers
            if rest:
                fixed.append(rest)
        else:
            fixed.append(part)
    return fixed


def split_sentences(text: str, lang: str = "en") -> list[str]:
    """把一段文本切成句子，用于逐句翻译。

    优先 pysbd（能正确处理 Mr. / p.m. / 引号内句号等缩写陷阱），
    pysbd 不可用或该语言不支持（如韩文 ko）时退回正则按句末标点切分。
    """
    text = text.strip()
    if len(text) <= 2:
        return [text] if text else []
    seg = _SPLITTERS.get(lang)
    if seg is None:
        try:
            import pysbd

            seg = pysbd.Segmenter(language=lang, clean=False)
        except Exception:
            seg = False  # 该语言不可用，标记后不再重试
        _SPLITTERS[lang] = seg
    if seg:
        try:
            parts = [s.strip() for s in seg.segment(text) if s.strip()]
            if parts:
                return _fix_split_quotes(_split_semicolons(parts))
        except Exception:
            pass
    parts = [p.strip() for p in _FALLBACK_SPLIT_RE.split(text) if p.strip()]
    return _fix_split_quotes(_split_semicolons(parts)) if parts else [text]


# 语言对目录：预转换 CTranslate2 权重（按需从镜像下载到 models/）
# family=marian: Opus-MT 单语言对模型（质量/速度最优，en↔zh）
# family=nllb  : NLLB-200 多语言模型（一个权重覆盖 中↔日/韩/法/俄/德/西，
#                许可证 CC-BY-NC：个人自用 OK，禁止商用）
_NLLB = {
    "family": "nllb",
    "model": "nllb-200-distilled-600M-ct2-int8",
    "repo": "JustFrederik/nllb-200-distilled-600M-ct2-int8",
    "size_mb": 600,
}

_PDF_LIGATURE_MAP = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\u2212": "-",  # 数学负号
        "\u221a": "sqrt ",  # 根号（Opus-MT 词表外易触发 <unk>）
        "\u00a0": " ",
        "\u200b": "",
        "\ufeff": "",
    }
)
_PRIVATE_USE_RE = re.compile(r"[\ue000-\uf8ff]")
_SPECIAL_TAG_RE = re.compile(r"\s*(?:<unk>|<pad>|</s>|<s>)\s*")


def _sanitize_input(text: str) -> str:
    """清洗 PDF/网页常见连字、数学根号与私用区乱码字符，防止触发模型 <unk>。"""
    text = text.translate(_PDF_LIGATURE_MAP)
    text = _PRIVATE_USE_RE.sub(" ", text)
    return re.sub(r"[ \t]{2,}", " ", text)


# 各模型族的位置编码上限（安全余量后）。超长单元必须预切分，
# 否则 CTranslate2 会抛 "No position encodings are defined for positions >= N"
_FAMILY_MAX_TOKENS = {"marian": 440, "nllb": 900}
# 流式翻译质量软上限：过长的无标点长句在此阈值前按子句切开，避免注意力稀释导致译文劣化
_FAMILY_SOFT_TOKENS = {"marian": 240, "nllb": 400}

MODEL_CATALOG: dict[tuple[str, str], dict] = {
    ("en", "zh"): {
        "family": "marian",
        "model": "opus-mt-en-zh-ct2",
        "repo": "gaudi/opus-mt-en-zh-ctranslate2",
        "size_mb": 150,
        "label": "英文 → 中文",
        "join_sep": "",
        "split_lang": "en",
    },
    ("zh", "en"): {
        "family": "marian",
        "model": "opus-mt-zh-en-ct2",
        "repo": "gaudi/opus-mt-zh-en-ctranslate2",
        "size_mb": 150,
        "label": "中文 → 英文",
        "join_sep": " ",
        "split_lang": "zh",
    },
    ("en_nllb", "zh_nllb"): {
        **_NLLB,
        "label": "英文 → 中文 (NLLB)",
        "join_sep": "",
        "split_lang": "en",
        "src_lang": "eng_Latn",
        "tgt_lang": "zho_Hans",
    },
    ("zh_nllb", "en_nllb"): {
        **_NLLB,
        "label": "中文 → 英文 (NLLB)",
        "join_sep": " ",
        "split_lang": "zh",
        "src_lang": "zho_Hans",
        "tgt_lang": "eng_Latn",
    },
    ("ja", "zh"): {
        **_NLLB,
        "label": "日文 → 中文 (NLLB)",
        "join_sep": "",
        "split_lang": "ja",
        "src_lang": "jpn_Jpan",
        "tgt_lang": "zho_Hans",
    },
    ("ko", "zh"): {
        **_NLLB,
        "label": "韩文 → 中文 (NLLB)",
        "join_sep": "",
        "split_lang": "ko",
        "src_lang": "kor_Hang",
        "tgt_lang": "zho_Hans",
    },
    ("fr", "zh"): {
        **_NLLB,
        "label": "法文 → 中文 (NLLB)",
        "join_sep": "",
        "split_lang": "fr",
        "src_lang": "fra_Latn",
        "tgt_lang": "zho_Hans",
    },
    ("ru", "zh"): {
        **_NLLB,
        "label": "俄文 → 中文 (NLLB)",
        "join_sep": "",
        "split_lang": "ru",
        "src_lang": "rus_Cyrl",
        "tgt_lang": "zho_Hans",
    },
    ("de", "zh"): {
        **_NLLB,
        "label": "德文 → 中文 (NLLB)",
        "join_sep": "",
        "split_lang": "de",
        "src_lang": "deu_Latn",
        "tgt_lang": "zho_Hans",
    },
    ("es", "zh"): {
        **_NLLB,
        "label": "西班牙文 → 中文 (NLLB)",
        "join_sep": "",
        "split_lang": "es",
        "src_lang": "spa_Latn",
        "tgt_lang": "zho_Hans",
    },
    ("zh", "ja"): {
        **_NLLB,
        "label": "中文 → 日文 (NLLB)",
        "join_sep": "",
        "split_lang": "zh",
        "src_lang": "zho_Hans",
        "tgt_lang": "jpn_Jpan",
    },
    ("zh", "ko"): {
        **_NLLB,
        "label": "中文 → 韩文 (NLLB)",
        "join_sep": "",
        "split_lang": "zh",
        "src_lang": "zho_Hans",
        "tgt_lang": "kor_Hang",
    },
    ("zh", "fr"): {
        **_NLLB,
        "label": "中文 → 法文 (NLLB)",
        "join_sep": " ",
        "split_lang": "zh",
        "src_lang": "zho_Hans",
        "tgt_lang": "fra_Latn",
    },
    ("zh", "ru"): {
        **_NLLB,
        "label": "中文 → 俄文 (NLLB)",
        "join_sep": " ",
        "split_lang": "zh",
        "src_lang": "zho_Hans",
        "tgt_lang": "rus_Cyrl",
    },
    ("zh", "de"): {
        **_NLLB,
        "label": "中文 → 德文 (NLLB)",
        "join_sep": " ",
        "split_lang": "zh",
        "src_lang": "zho_Hans",
        "tgt_lang": "deu_Latn",
    },
    ("zh", "es"): {
        **_NLLB,
        "label": "中文 → 西班牙文 (NLLB)",
        "join_sep": " ",
        "split_lang": "zh",
        "src_lang": "zho_Hans",
        "tgt_lang": "spa_Latn",
    },
}

# 底层模型共享缓存：同一模型目录（如 NLLB-200 覆盖 12 个语言对）仅加载一次权重与分词器，
# 切换同权重语言对瞬时完成且不重复占内存。
_BACKEND_CACHE: dict[tuple[str, str, str, int], tuple[object, object]] = {}


def evict_model_cache(model_name: str) -> None:
    """释放指定模型目录的底层共享缓存（删除本地模型前调用）。"""
    for key in [k for k in _BACKEND_CACHE if k[0] == model_name]:
        _BACKEND_CACHE.pop(key, None)


class _SpTokenizer:
    """基于纯 sentencepiece 的零 transformers 依赖分词器（兼容 Marian 与 NLLB）。"""

    _SKIP_TOKENS = {"</s>", "<s>", "<pad>", "<unk>"}

    def __init__(
        self,
        src_model: Path,
        tgt_model: Path | None = None,
        vocab_path: Path | None = None,
    ) -> None:
        import sentencepiece as spm

        self._sp_src = spm.SentencePieceProcessor(model_file=str(src_model))
        self._sp_tgt = (
            spm.SentencePieceProcessor(model_file=str(tgt_model))
            if tgt_model is not None and tgt_model != src_model
            else self._sp_src
        )
        self._vocab: set[str] | None = None
        if vocab_path is not None and vocab_path.exists():
            self._vocab = set(json.loads(vocab_path.read_text(encoding="utf-8")).keys())
        self._src_unk_id = self._sp_src.unk_id()

    def encode_tokens(self, text: str) -> list[str]:
        pieces = self._sp_src.encode(text, out_type=str)
        if self._vocab is not None:
            vocab = self._vocab
            pieces = [p if p in vocab else "<unk>" for p in pieces]
        else:
            unk_id = self._src_unk_id
            sp = self._sp_src
            pieces = [p if sp.piece_to_id(p) != unk_id else "<unk>" for p in pieces]
        pieces.append("</s>")
        return pieces

    def decode_tokens(self, tokens: list[str]) -> str:
        clean = [t for t in tokens if t not in self._SKIP_TOKENS]
        return self._sp_tgt.decode(clean) if clean else ""


class Translator:
    """单个语言对的翻译器。底层权重按模型名共享，整个应用生命周期内复用。"""

    def __init__(
        self,
        model_name: str,
        family: str = "marian",
        src_lang: str | None = None,
        tgt_lang: str | None = None,
        device: str = "cpu",
        compute_type: str = "int8",
        inter_threads: int = 4,
    ) -> None:
        self.model_dir = MODELS_DIR / model_name
        if not self.model_dir.exists():
            raise FileNotFoundError(
                f"模型不存在: {self.model_dir}\n"
                f"请先运行: python src/model_manager.py"
            )
        self.model_name = model_name
        self.family = family
        self.src_lang = src_lang
        self.tgt_lang = tgt_lang
        self.pair: tuple[str, str] = ("", "")
        self.label: str = model_name
        self.join_sep: str = ""
        self.split_lang: str = "en"
        # Marian 用 beam=3（兼顾速度与短词抗幻觉），NLLB 用 beam=4
        self.beam_size = 4 if family == "nllb" else 3
        self.max_tokens = _FAMILY_MAX_TOKENS.get(family, 440)
        self.soft_max_tokens = _FAMILY_SOFT_TOKENS.get(family, 240)

        cache_key = (model_name, device, compute_type, inter_threads)
        cached = _BACKEND_CACHE.get(cache_key)
        if cached is not None:
            self.tokenizer, self._translator = cached
            return

        import ctranslate2

        if family == "nllb":
            # 必须用官方 SentencePiece 模型（models/nllb-tokenizer/sentencepiece.bpe.model），
            # 直调 sentencepiece 彻底脱离 transformers 依赖且无源端语言代码 <unk> 陷阱
            tok_dir = MODELS_DIR / "nllb-tokenizer"
            sp_file = tok_dir / "sentencepiece.bpe.model"
            if not sp_file.exists():
                raise FileNotFoundError(
                    f"NLLB 分词器缺失: {tok_dir}\n请在界面中重新选择该语言对触发下载"
                )
            tokenizer = _SpTokenizer(sp_file)
        else:
            tokenizer = _SpTokenizer(
                self.model_dir / "source.spm",
                self.model_dir / "target.spm",
                self.model_dir / "vocab.json",
            )

        ct2_translator = ctranslate2.Translator(
            str(self.model_dir),
            device=device,
            compute_type=compute_type,
            inter_threads=inter_threads,
        )
        _BACKEND_CACHE[cache_key] = (tokenizer, ct2_translator)
        self.tokenizer = tokenizer
        self._translator = ct2_translator

    @classmethod
    def for_pair(cls, source: str, target: str, **kwargs) -> "Translator":
        """按语言对构建翻译器，例如 Translator.for_pair("en", "zh")。

        附带语言对元信息：label（界面显示）、join_sep（句子拼回分隔符）、
        split_lang（切句语言）。
        """
        cat = MODEL_CATALOG.get((source, target))
        if cat is None:
            raise ValueError(
                f"暂不支持的语言对: {source} → {target}，可用: {sorted(MODEL_CATALOG)}"
            )
        translator = cls(
            cat["model"],
            family=cat.get("family", "marian"),
            src_lang=cat.get("src_lang"),
            tgt_lang=cat.get("tgt_lang"),
            **kwargs,
        )
        translator.pair = (source, target)
        translator.label = cat["label"]
        translator.join_sep = cat["join_sep"]
        translator.split_lang = cat["split_lang"]
        return translator

    @classmethod
    def is_downloaded(cls, source: str, target: str) -> bool:
        cat = MODEL_CATALOG.get((source, target))
        if not cat:
            return False
        dest = MODELS_DIR / cat["model"]
        if not (dest / "model.bin").exists():
            return False
        # 下载进行中时 huggingface_hub 会留下 .incomplete 临时文件
        return not any(dest.rglob("*.incomplete"))

    # ---- 编解码与超长切分辅助 ----

    def _encode(self, text: str) -> list[str]:
        tokens = self.tokenizer.encode_tokens(_sanitize_input(text))
        if self.family == "nllb" and self.src_lang:
            # NLLB-200 必须以源语言代码 token 开头（该 token 在 CTranslate2 共享词表中，不在 spm 中）
            return [self.src_lang, *tokens]
        return tokens

    def _decode(self, tokens: list[str]) -> str:
        return self.tokenizer.decode_tokens(tokens)

    def _token_len(self, text: str) -> int:
        return len(self._encode(text))

    def _hard_char_split(self, text: str, max_tokens: int) -> list[str]:
        """极端兜底：对完全无标点无空格的超长串做二分字符切分，保证每段 token ≤ max_tokens。"""
        out: list[str] = []
        s = text.strip()
        while s:
            if self._token_len(s) <= max_tokens:
                out.append(s)
                break
            lo, hi = 1, len(s)
            best = 1
            while lo <= hi:
                mid = (lo + hi) // 2
                if self._token_len(s[:mid]) <= max_tokens:
                    best = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            piece = s[:best].strip()
            if piece:
                out.append(piece)
            s = s[best:].strip()
        return out

    def _pack_pieces(self, pieces: list[str], max_tokens: int, sep: str) -> list[str]:
        """把细分后的片段尽量贪心合并回 ≤ max_tokens 的块，避免碎片化损伤译文质量。"""
        packed: list[str] = []
        buf = ""
        for p in pieces:
            p = p.strip()
            if not p:
                continue
            cand = f"{buf}{sep}{p}" if buf else p
            if self._token_len(cand) <= max_tokens:
                buf = cand
            else:
                if buf:
                    packed.append(buf)
                buf = p
        if buf:
            packed.append(buf)
        return packed

    def split_overlong(self, text: str, max_tokens: int | None = None) -> list[str]:
        """确保单段输入不超过模型的 token 上限（分层子句切分 + 贪心回拼 + 字符二分兜底）。

        顺序: 强子句标点(;；:：—) → 弱子句标点(,，、)）) → 空格 → 字符二分。
        正常短句走快速路径，零额外拆分。
        """
        limit = max_tokens or self.max_tokens
        text = text.strip()
        if not text:
            return []
        if self._token_len(text) <= limit:
            return [text]

        chunks = [text]
        for pattern, joiner in (
            (_STRONG_CLAUSE_RE, " "),
            (_WEAK_CLAUSE_RE, " "),
            (_SPACE_SPLIT_RE, " "),
        ):
            next_chunks: list[str] = []
            for ch in chunks:
                if self._token_len(ch) <= limit:
                    next_chunks.append(ch)
                    continue
                parts = [p.strip() for p in pattern.split(ch) if p.strip()]
                if len(parts) <= 1:
                    next_chunks.append(ch)
                else:
                    # CJK 文本回拼无需强塞空格，拉丁文本用空格拼接
                    sep = "" if _CJK_ANY_RE.search(ch) and pattern is not _SPACE_SPLIT_RE else joiner
                    next_chunks.extend(self._pack_pieces(parts, limit, sep))
            chunks = next_chunks
            if all(self._token_len(c) <= limit for c in chunks):
                return chunks

        # 最后兜底：仍有超长单块（如无标点纯汉字/超长 URL）时按字符二分
        final: list[str] = []
        for ch in chunks:
            if self._token_len(ch) <= limit:
                final.append(ch)
            else:
                final.extend(self._hard_char_split(ch, limit))
        return final

    def _is_zh_target(self) -> bool:
        return self.pair[1].split("_")[0] == "zh" or self.tgt_lang == "zho_Hans"

    def _postprocess(self, text: str) -> str:
        """译文后处理：清理残留特殊标记 + 全引擎复读抑制 + 中文目标全角标点规整。"""
        text = _SPECIAL_TAG_RE.sub(" ", text)
        text = collapse_repeats(text).strip()
        if self._is_zh_target():
            # 半角标点转全角（保护数字 1,200 / 3.5、时间 3:30、域名 example.com）
            text = re.sub(r",(?=\s*[^\d\s])", "，", text)
            text = re.sub(r";(?=\s*\S|$)", "；", text)
            text = re.sub(r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]):(?=\s*[^\d/\\])", "：", text)
            text = re.sub(r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\.(?=(\s|$))", "。", text)
            text = re.sub(r"\?(?=(\s|$))", "？", text)
            text = re.sub(r"!(?=(\s|$))", "！", text)
            # 清理全角标点后的多余半角空格（如 "第三天， 和风" → "第三天，和风"）
            text = re.sub(r"([，。？！；：])\s+", r"\1", text)
        return text

    # ---- 对外接口 ----

    def _translate_encoded_batch(
        self, encoded: list[list[str]], max_batch_size: int = 32
    ) -> list[str]:
        if not encoded:
            return []
        max_src = max((len(t) for t in encoded), default=1)
        # 按输入长度动态约束最大解码长度，避免短词输入循环跑满 512 步浪费数秒
        cap = 512 if self.family == "marian" else 1024
        max_dec = min(cap, max(48, max_src * 4 + 24))
        kwargs: dict = {"max_decoding_length": max_dec}
        if self.family == "nllb":  # NLLB 需要指定目标语言代码
            kwargs["target_prefix"] = [[self.tgt_lang]] * len(encoded)
        results = self._translator.translate_batch(
            encoded,
            max_batch_size=max_batch_size,
            beam_size=self.beam_size,
            **kwargs,
        )
        outs = []
        for r in results:
            hyp = r.hypotheses[0]
            if self.family == "nllb":
                # 输出里的语言代码 token 手动剥掉（分词器不认它们）
                hyp = [t for t in hyp if t not in (self.src_lang, self.tgt_lang)]
            outs.append(self._postprocess(self._decode(hyp)))
        return outs

    def _translate_texts_raw(self, texts: list[str], max_batch_size: int = 32) -> list[str]:
        """不带术语保护的底层批量翻译（含超长位置编码安全切分）。"""
        if not texts:
            return []
        flat_encoded: list[list[str]] = []
        spans: list[tuple[int, int]] = []
        for t in texts:
            toks = self._encode(t)
            if len(toks) <= self.max_tokens:
                start = len(flat_encoded)
                flat_encoded.append(toks)
                spans.append((start, start + 1))
            else:
                pieces = self.split_overlong(t, self.max_tokens)
                start = len(flat_encoded)
                for p in pieces:
                    flat_encoded.append(self._encode(p))
                spans.append((start, len(flat_encoded)))

        flat_outs = self._translate_encoded_batch(flat_encoded, max_batch_size=max_batch_size)
        merged: list[str] = []
        for orig, (s, e) in zip(texts, spans):
            out = self.join_sep.join(flat_outs[s:e])
            # 若模型面对异语种/异常输入吐出空串，回退原文，避免界面静默空白
            merged.append(out if (out.strip() or not orig.strip()) else orig)
        return merged

    def translate(self, text: str, glossary=None) -> str:
        """翻译一段文本（与批量接口保持一致：支持 NLLB、超长自动切分、术语保护与后处理）。"""
        if not text.strip():
            return text
        return self.translate_batch([text], glossary=glossary)[0]

    def translate_batch(
        self, texts: list[str], max_batch_size: int = 32, glossary=None
    ) -> list[str]:
        """批量翻译，多核并行，速度远快于逐句调用；自动防护超长位置编码越界与术语锚点。"""
        if not texts:
            return []
        if not glossary:
            return self._translate_texts_raw(texts, max_batch_size=max_batch_size)

        final_outs: list[str | None] = [None] * len(texts)
        pending_indices: list[int] = []
        pending_protected: list[str] = []
        pending_mappings: list[dict[str, str]] = []

        for i, t in enumerate(texts):
            protected, mapping, exact = glossary.protect(t)
            if exact is not None:
                final_outs[i] = exact
                continue
            pending_indices.append(i)
            pending_protected.append(protected)
            pending_mappings.append(mapping)

        if pending_protected:
            raw_outs = self._translate_texts_raw(
                pending_protected, max_batch_size=max_batch_size
            )
            retry_indices: list[int] = []
            retry_originals: list[str] = []
            for idx, mapping, out in zip(pending_indices, pending_mappings, raw_outs):
                if not mapping:
                    final_outs[idx] = out
                    continue
                restored, ok = glossary.restore(out, mapping)
                if ok:
                    final_outs[idx] = restored
                else:
                    # 极少数模型吞掉/改坏锚点的边界情况：回退为无锚点重译，绝不泄漏占位符
                    retry_indices.append(idx)
                    retry_originals.append(texts[idx])
            if retry_originals:
                retry_outs = self._translate_texts_raw(
                    retry_originals, max_batch_size=max_batch_size
                )
                for idx, out in zip(retry_indices, retry_outs):
                    final_outs[idx] = out

        return [o if o is not None else "" for o in final_outs]

    def translate_stream(
        self,
        texts: list[str],
        chunk_size: int = 16,
        passthrough=None,
        should_stop=None,
        target_chunk_seconds: float = 2.0,
        sentence_split: bool = False,
        join_sep: str = "",
        split_lang: str = "en",
        errors: list[tuple[int, str]] | None = None,
        glossary=None,
    ) -> Iterator[tuple[list[str], int, int]]:
        """流式批量翻译：句子级切分 + 超长文本子句安全切分 + 术语保护 + 自适应分块 + 失败兜底 + 中途停止。

        - passthrough(text) 为真时该行原样透传（已是目标语言的行、纯符号行、空行）
        - sentence_split 为真时整行按句子切开，并对超长句按 token 预算二次切分，逐句翻译再拼回一行
        - join_sep: 句子拼回时用的分隔符；英→中用 ""，中→英用 " "
        - should_stop() 为真时在下一块前停止；半翻的行保留「已翻句子 + 原文剩余句子」
        - errors: 可选列表；若整批异常则自动逐段重试，仍失败的单元以原文顶替并追加 (行号, 错误信息)
        - glossary: 可选 GlossaryApplier，在翻译前后自动锁定并还原专有名词/术语
        - 产出 (按原顺序排好的若干行, 已完成行数, 需翻译总行数)
        """
        results: list[str | None] = [None] * len(texts)
        line_sents: dict[int, list[str]] = {}  # 行号 → 原始子句/句子序列
        line_buf: dict[int, list[str]] = {}  # 行号 → 已翻好的句子
        units: list[tuple[int, str]] = []  # (行号, 待翻单元)

        token_limit = self.soft_max_tokens if sentence_split else self.max_tokens

        for i, t in enumerate(texts):
            if passthrough and passthrough(t):
                results[i] = t
                continue
            raw_sents = split_sentences(t, split_lang) if sentence_split else [t]
            sents: list[str] = []
            for s in raw_sents:
                sents.extend(self.split_overlong(s, token_limit))
            if not sents:  # 空入空出，防御性兜底
                results[i] = t
                continue
            line_sents[i] = sents
            line_buf[i] = []
            units.extend((i, sent) for sent in sents)

        total = len(line_sents)  # UI 计数单位是"行"
        done = 0
        size = chunk_size
        pos = 0
        stopped = False
        emitted = -1

        def settled_block() -> list[str]:
            """取从上次产出点开始的、连续已完成的前缀行。"""
            nonlocal emitted
            p = emitted
            while p + 1 < len(results) and results[p + 1] is not None:
                p += 1
            block = [r for r in results[emitted + 1 : p + 1] if r is not None]
            emitted = p
            return block

        def translate_batch_safe(batch: list[tuple[int, str]]) -> list[str]:
            """整批翻译；若整批抛异常则逐段重试，仍失败的单元以原文顶替不中断整体任务。"""
            batch_texts = [sent for _, sent in batch]
            try:
                return self.translate_batch(batch_texts, glossary=glossary)
            except Exception:
                fallback_outs: list[str] = []
                for li, sent in batch:
                    try:
                        fallback_outs.append(
                            self.translate_batch([sent], glossary=glossary)[0]
                        )
                    except Exception as exc:
                        fallback_outs.append(sent)
                        if errors is not None:
                            errors.append((li, str(exc)))
                return fallback_outs

        while pos < len(units):
            if should_stop and should_stop():
                stopped = True
                break
            batch = units[pos : pos + size]
            t0 = time.perf_counter()
            for (li, _sent), out in zip(batch, translate_batch_safe(batch)):
                line_buf[li].append(out)
                if len(line_buf[li]) == len(line_sents[li]):
                    results[li] = join_sep.join(line_buf[li])
                    done += 1
            elapsed = time.perf_counter() - t0
            block = settled_block()
            if block:
                yield block, done, total
            pos += len(batch)
            # 按实测速度放大/收缩下一块
            if elapsed > 0:
                size = max(8, min(512, int(len(batch) * target_chunk_seconds / elapsed)))

        if stopped:
            # 中断：未完成行 = 已翻句子 + 原文剩余句子
            for li, sents in line_sents.items():
                if results[li] is None:
                    buf = line_buf[li]
                    results[li] = join_sep.join(buf + sents[len(buf) :])

        tail = settled_block()
        if tail:
            yield tail, done, total


# ---- 轻量本地语种检测与自动切换引擎决策（零外部依赖，微秒级） ----

_URL_EMAIL_RE = re.compile(r"https?://\S+|www\.\S+|\b[\w.+-]+@[\w-]+\.[\w.-]+\b", re.I)
_HAN_ONLY_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿŒœÆæ]")
_LATIN_WORD_RE = re.compile(r"[a-zà-öø-ÿœæ]+")

_STOPWORDS_EN = {
    "the", "is", "are", "was", "were", "have", "has", "had", "that", "this",
    "with", "from", "for", "not", "but", "you", "they", "what", "when",
    "where", "which", "will", "would", "can", "could", "should", "into",
    "about", "there", "their", "your", "been", "and", "of", "to", "in",
    "must", "its", "it", "he", "she", "we", "do", "does", "did", "be",
    "by", "on", "at", "as", "or", "if", "my", "our", "his", "her",
    "all", "more", "very", "how", "why", "who", "thank", "thanks", "please",
}
_STOPWORDS_FR = {
    "les", "des", "une", "dans", "pour", "pas", "que", "qui", "avec", "sur",
    "sont", "mais", "nous", "vous", "très", "tout", "cette", "aussi", "être",
    "avoir", "fait", "comme", "plus", "est", "aux", "ces", "chez", "sans",
    "dont", "où", "je", "suis", "bonjour", "merci", "comment", "allez",
    "beaucoup", "salut", "oui", "toi", "moi", "aime", "bien", "bon", "soir",
    "pourquoi", "toujours", "jamais", "monde",
}
_STOPWORDS_DE = {
    "der", "die", "das", "und", "ist", "nicht", "ein", "eine", "mit", "auf",
    "für", "sich", "von", "den", "dem", "des", "sind", "auch", "wir", "sie",
    "werden", "haben", "oder", "aber", "über", "nach", "bei", "aus", "zum",
    "zur", "wird", "ich", "sehr", "guten", "danke", "bitte", "kann",
    "dich", "mich", "dir", "mir", "liebe", "tag", "morgen", "abend", "hallo",
    "wie", "geht", "bist", "bin", "was", "wer", "warum", "nein", "welt",
}
_STOPWORDS_ES = {
    "los", "las", "que", "por", "para", "con", "una", "del", "como", "pero",
    "más", "este", "esta", "está", "son", "todo", "también", "muy", "sobre",
    "entre", "porque", "cuando", "donde", "desde", "hasta", "sus", "sin",
    "hola", "gracias", "cómo", "estás", "todos", "puede",
    "buenos", "buenas", "días", "tardes", "noches", "quiero", "amo", "mucho",
    "bien", "soy", "eres", "qué", "dónde", "mundo",
}
_LATIN_LANGS = ("en", "fr", "de", "es")


def _score_latin_langs(sample: str) -> dict[str, float]:
    low = sample.lower()
    words = _LATIN_WORD_RE.findall(low)
    scores = {"en": 0.0, "fr": 0.0, "de": 0.0, "es": 0.0}

    # 专属变音/标点特征
    scores["de"] += low.count("ß") * 4.0 + sum(low.count(c) for c in "äöü") * 1.5
    scores["es"] += (
        (low.count("ñ") + low.count("¿") + low.count("¡")) * 4.0
        + sum(low.count(c) for c in "áíóú") * 1.0
        + low.count("é") * 0.5
    )
    scores["fr"] += (
        sum(low.count(c) for c in "çœæ") * 3.0
        + sum(low.count(c) for c in "àèùêîôû") * 1.5
        + low.count("é") * 0.7
    )

    # 高频功能词打分（每个不同词计一次，防止单个词重复刷分）
    uniq_words = set(words)
    scores["en"] += len(uniq_words & _STOPWORDS_EN) * 1.5
    scores["fr"] += len(uniq_words & _STOPWORDS_FR) * 1.5
    scores["de"] += len(uniq_words & _STOPWORDS_DE) * 1.5
    scores["es"] += len(uniq_words & _STOPWORDS_ES) * 1.5
    return scores


def detect_language(text: str, *, current_src: str | None = None) -> str | None:
    """纯本地超轻量语种检测，返回受支持基语种代码（zh/en/ja/ko/ru/fr/de/es）或 None。

    当提供 current_src 且其本身属于拉丁语系（en/fr/de/es）时，拉丁短句若无压倒性异语种证据，
    将优先保持 current_src，避免德/法/西短句被无证据地误抢切回英文。
    """
    if not text or not text.strip():
        return None
    # 采样前 2000 字符即可毫秒内高精度判定，避免超长文档重复扫描
    sample = _URL_EMAIL_RE.sub(" ", text[:2000])
    kana = len(_KANA_RE.findall(sample))
    hangul = len(_HANGUL_RE.findall(sample))
    cyrillic = len(_CYRILLIC_RE.findall(sample))
    han = len(_HAN_ONLY_RE.findall(sample))
    latin = len(_LATIN_CHAR_RE.findall(sample))
    total = kana + hangul + cyrillic + han + latin
    if total == 0:
        return None

    # 1. 日文：出现假名即强特征（区分于纯汉字中文）
    if kana >= 1 and (
        (kana + han) / total >= 0.30
        or (kana >= 2 and kana >= hangul and kana * 2.5 >= latin)
    ):
        return "ja"

    # 2. 韩文：谚文独占区段
    if hangul >= 1 and (
        hangul == total
        or (hangul >= 2 and (hangul * 2.5) / (hangul * 2.5 + latin + han + cyrillic) >= 0.35)
    ):
        return "ko"

    # 3. 俄文：西里尔字母
    if cyrillic >= 1 and (cyrillic == total or (cyrillic >= 2 and cyrillic / total >= 0.35)):
        return "ru"

    # 4. 中文：汉字按信息密度加权（1 汉字 ≈ 2.5 拉丁字母），准确识别中英混排提问
    if han >= 1 and (han * 2.5) / (han * 2.5 + latin + cyrillic) >= 0.45:
        return "zh"

    # 5. 拉丁语系：在 en / fr / de / es 间做带粘性先验的保守判别
    if latin >= 2 and latin / total >= 0.40:
        scores = _score_latin_langs(sample)
        cur_base = current_src.split("_")[0] if current_src else ""
        if cur_base in _LATIN_LANGS:
            # 当前已在拉丁语系中：仅当其他语种拥有明确、显著更高的证据时才跨语种切换
            others = [k for k in _LATIN_LANGS if k != cur_base]
            best_other = max(others, key=lambda k: scores[k])
            if scores[best_other] >= 3.0 and scores[best_other] >= scores[cur_base] + 2.0:
                return best_other
            return cur_base

        best_non_en = max(("fr", "de", "es"), key=lambda k: scores[k])
        if scores[best_non_en] >= 2.5 and scores[best_non_en] >= scores["en"] + 1.5:
            return best_non_en
        return "en"

    return None


def resolve_auto_pair(
    text: str,
    current_pair: tuple[str, str] | None,
    *,
    downloaded_only: bool = True,
) -> tuple[str, str] | None:
    """根据源文本语种与当前语言对，决策是否需要自动切换引擎。

    原则:
      1. 源语种已与当前引擎一致时返回 None（绝不擅自把 NLLB 切回 Opus-MT 或改变目标语种）
      2. 拉丁语系内部坚持粘性先验，防止德/法/西短句被误切回英文
      3. 源语种命中当前目标语种时优先精确互换（保留同族引擎与外语方向偏好）
      4. 源语种为全新外语时切到对应「外语 → 中文」方向
      5. 默认仅切换到本地已下载权重的语言对，绝不意外弹出下载确认框打断用户
    """
    cur_src = current_pair[0].split("_")[0] if current_pair else ""
    cur_tgt = current_pair[1].split("_")[0] if current_pair else ""
    det = detect_language(text, current_src=cur_src or None)
    if det is None:
        return None

    prefer_nllb = bool(
        current_pair
        and (current_pair[0].endswith("_nllb") or current_pair[1].endswith("_nllb"))
    )

    if det == cur_src:
        return None

    candidates: list[tuple[str, str]] = []
    if current_pair and det == cur_tgt:
        # 双向互译：优先精确互换（如 en_nllb↔zh_nllb、en↔zh、ja↔zh）
        candidates.append((current_pair[1], current_pair[0]))
        if (cur_tgt, cur_src) not in candidates:
            candidates.append((cur_tgt, cur_src))
    elif det == "en":
        candidates.extend(
            [("en_nllb", "zh_nllb"), ("en", "zh")]
            if prefer_nllb
            else [("en", "zh"), ("en_nllb", "zh_nllb")]
        )
    elif det == "zh":
        candidates.extend(
            [("zh_nllb", "en_nllb"), ("zh", "en")]
            if prefer_nllb
            else [("zh", "en"), ("zh_nllb", "en_nllb")]
        )
    else:
        candidates.append((det, "zh"))

    for cand in candidates:
        if cand not in MODEL_CATALOG:
            continue
        if cand == current_pair:
            return None
        if downloaded_only and not Translator.is_downloaded(*cand):
            continue
        return cand
    return None
