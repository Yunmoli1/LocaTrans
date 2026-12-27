"""自定义术语表（人名 / 专有名词词典）：JSON 持久化 + TSV/CSV/TXT 导入导出 + NMT 安全锚点替换。

数据文件: data/glossary.json（按语言对如 "en>zh" 分组存储）
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from paths import app_root

ROOT = app_root()
GLOSSARY_PATH = ROOT / "data" / "glossary.json"
DEFAULT_BOOK_NAME = "默认词库"

FORMAT_RULES_TEXT = (
    "【词库文本格式规则】\n"
    "• 纯文本 (.txt)：每行一条词条，支持用「=」「->」「=>」「→」或 Tab 制表符分隔源词与译词，例如：\n"
    "    dot-product attention = 点积注意力\n"
    "    Transformer -> Transformer\n"
    "• 为什么不用普通空格分隔：英文短语内部自带空格（如 large language model），用「=」或「->」才能准确切分。\n"
    "• 注释与空行：空行及以「#」或「//」开头的行会被自动忽略。\n"
    "• 表格文件 (.tsv / .csv)：可用 Excel / WPS 分列编辑，首行表头（source / 源词）会自动跳过；编码自动兼容 UTF-8 与 GBK。"
)

_ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9_]+(?:[\s'\-./][A-Za-z0-9_]+)*$")
_ARROW_SPLIT_RE = re.compile(r"\s*(?:->|=>|→)\s*")


@dataclass
class Term:
    source: str
    target: str
    case_sensitive: bool = False
    enabled: bool = True


# ---- 内置领域预设词库（按需一键载入，不强制默认污染日常翻译） ----
# 每条格式: (source, target, case_sensitive)

PRESET_PACKS: list[dict] = [
    {
        "id": "en_zh_ai",
        "name": "AI 与深度学习论文",
        "pair_key": "en>zh",
        "desc": "修正 Transformer、softmax、点积注意力、前馈网络等高频机翻硬伤",
        "terms": [
            ("Transformer", "Transformer", False),
            ("scaled dot-product attention", "缩放点积注意力", False),
            ("multi-head attention", "多头注意力", False),
            ("dot-product attention", "点积注意力", False),
            ("additive attention", "加性注意力", False),
            ("self-attention", "自注意力", False),
            ("cross-attention", "交叉注意力", False),
            ("attention mechanism", "注意力机制", False),
            ("attention layers", "注意力层", False),
            ("attention layer", "注意力层", False),
            ("attention functions", "注意力函数", False),
            ("attention function", "注意力函数", False),
            ("attention heads", "注意力头", False),
            ("attention head", "注意力头", False),
            ("dot-product", "点积", False),
            ("dot products", "点积", False),
            ("dot product", "点积", False),
            ("softmax", "softmax", False),
            ("feed-forward network", "前馈神经网络", False),
            ("feed-forward networks", "前馈神经网络", False),
            ("feed-forward", "前馈", False),
            ("positional encoding", "位置编码", False),
            ("positional embedding", "位置嵌入", False),
            ("sinusoids", "正弦函数", False),
            ("embeddings", "嵌入", False),
            ("embedding", "嵌入", False),
            ("encoder", "编码器", False),
            ("decoder", "解码器", False),
            ("residual connection", "残差连接", False),
            ("layer normalization", "层归一化", False),
            ("batch normalization", "批归一化", False),
            ("dropout", "Dropout", False),
            ("backpropagation", "反向传播", False),
            ("gradient descent", "梯度下降", False),
            ("fine-tuning", "微调", False),
            ("pre-training", "预训练", False),
            ("overfitting", "过拟合", False),
            ("underfitting", "欠拟合", False),
            ("hyperparameters", "超参数", False),
            ("hyperparameter", "超参数", False),
            ("tokenization", "分词", False),
            ("train steps", "训练步数", False),
            ("batch size", "批大小", False),
            ("learning rate", "学习率", False),
            ("perplexity", "困惑度", False),
            ("ablation study", "消融实验", False),
            ("zero-shot", "零样本", False),
            ("few-shot", "少样本", False),
            ("state-of-the-art", "最先进的 (SOTA)", False),
            ("large language model", "大语言模型", False),
            ("large language models", "大语言模型", False),
            ("neural network", "神经网络", False),
            ("neural networks", "神经网络", False),
            ("deep learning", "深度学习", False),
            ("machine learning", "机器学习", False),
            ("reinforcement learning", "强化学习", False),
            ("convolutional neural network", "卷积神经网络", False),
            ("recurrent neural network", "循环神经网络", False),
            ("hidden layer", "隐藏层", False),
            ("hidden layers", "隐藏层", False),
            ("matrix multiplication", "矩阵乘法", False),
            ("inference", "推理", False),
        ],
    },
    {
        "id": "en_zh_dev",
        "name": "软件开发与计算机通用",
        "pair_key": "en>zh",
        "desc": "覆盖开源协作、后端架构、并发与前端文档常见术语",
        "terms": [
            ("open-source", "开源", False),
            ("open source", "开源", False),
            ("pull request", "拉取请求 (PR)", False),
            ("repository", "代码仓库", False),
            ("repositories", "代码仓库", False),
            ("breakpoint", "断点", False),
            ("callback", "回调函数", False),
            ("middleware", "中间件", False),
            ("microservices", "微服务", False),
            ("microservice", "微服务", False),
            ("endpoint", "端点", False),
            ("endpoints", "端点", False),
            ("payload", "负载", False),
            ("deadlock", "死锁", False),
            ("thread-safe", "线程安全", False),
            ("asynchronous", "异步", False),
            ("synchronous", "同步", False),
            ("serialization", "序列化", False),
            ("deserialization", "反序列化", False),
            ("refactoring", "重构", False),
            ("dependencies", "依赖项", False),
            ("dependency", "依赖项", False),
            ("deprecated", "已弃用", False),
            ("latency", "延迟", False),
            ("throughput", "吞吐量", False),
            ("cache", "缓存", False),
            ("bandwidth", "带宽", False),
            ("firewall", "防火墙", False),
            ("encryption", "加密", False),
            ("authentication", "身份认证", False),
            ("authorization", "权限授权", False),
            ("placeholder", "占位符", False),
            ("frontend", "前端", False),
            ("backend", "后端", False),
            ("full-stack", "全栈", False),
            ("framework", "框架", False),
            ("runtime", "运行时", False),
            ("sandbox", "沙箱", False),
            ("webhook", "Webhook", False),
        ],
    },
    {
        "id": "en_zh_academic",
        "name": "通用学术论文写作",
        "pair_key": "en>zh",
        "desc": "论文常见章节标题（区分大小写）及实验统计短语",
        "terms": [
            ("Abstract", "摘要", True),
            ("Introduction", "引言", True),
            ("Related Work", "相关工作", True),
            ("Methodology", "方法", True),
            ("Experiments", "实验", True),
            ("Conclusion", "结论", True),
            ("Conclusions", "结论", True),
            ("Acknowledgments", "致谢", True),
            ("Acknowledgements", "致谢", True),
            ("References", "参考文献", True),
            ("Appendix", "附录", True),
            ("baselines", "基线", False),
            ("baseline", "基线", False),
            ("datasets", "数据集", False),
            ("dataset", "数据集", False),
            ("benchmark", "基准测试", False),
            ("benchmarks", "基准测试", False),
            ("evaluation metric", "评估指标", False),
            ("ground truth", "真实标签", False),
            ("cross-validation", "交叉验证", False),
            ("statistical significance", "统计显著性", False),
            ("p-value", "p 值", False),
            ("standard deviation", "标准差", False),
            ("confidence interval", "置信区间", False),
        ],
    },
    {
        "id": "zh_en_ai",
        "name": "AI 与计算机常用（中→英）",
        "pair_key": "zh>en",
        "desc": "中文技术文档与论文摘要译为地道英文专业表达",
        "terms": [
            ("大语言模型", "large language model", False),
            ("缩放点积注意力", "scaled dot-product attention", False),
            ("多头注意力", "multi-head attention", False),
            ("点积注意力", "dot-product attention", False),
            ("自注意力", "self-attention", False),
            ("前馈神经网络", "feed-forward network", False),
            ("位置编码", "positional encoding", False),
            ("残差连接", "residual connection", False),
            ("层归一化", "layer normalization", False),
            ("反向传播", "backpropagation", False),
            ("梯度下降", "gradient descent", False),
            ("过拟合", "overfitting", False),
            ("消融实验", "ablation study", False),
            ("困惑度", "perplexity", False),
            ("微调", "fine-tuning", False),
            ("超参数", "hyperparameter", False),
            ("训练集", "training set", False),
            ("验证集", "validation set", False),
            ("测试集", "test set", False),
            ("基线模型", "baseline model", False),
            ("开源", "open-source", False),
        ],
    },
]


def list_presets(pair_key: str | None = None) -> list[dict]:
    """列出内置预设词库；指定 pair_key 时仅返回对应语言对的词库。"""
    if pair_key is None:
        return list(PRESET_PACKS)
    return [p for p in PRESET_PACKS if p["pair_key"] == pair_key]


def install_preset(preset_id: str) -> tuple[str, int, int]:
    """一键将指定内置词库作为独立词库载入对应语言对（同名词库则增量去重，不覆盖用户修改）。

    返回 (词库名, 新增条数, 跳过已有条数)。
    """
    pack = next((p for p in PRESET_PACKS if p["id"] == preset_id), None)
    if pack is None:
        raise KeyError(f"未知内置词库: {preset_id}")
    pair_key = pack["pair_key"]
    book_name = pack["name"]

    books = _get_pair_books(load_store(), pair_key)
    exists_book = any(b["name"] == book_name for b in books)
    if not exists_book:
        create_book(pair_key, book_name, enabled=True)
    else:
        set_book_enabled(pair_key, book_name, True)

    existing = list_terms(pair_key, book_name)
    existing_keys = {
        (t.source if t.case_sensitive else t.source.lower(), t.case_sensitive)
        for t in existing
    }
    added = 0
    skipped = 0
    for src, tgt, cs in pack["terms"]:
        k = (src if cs else src.lower(), cs)
        if k in existing_keys:
            skipped += 1
            continue
        existing.append(Term(source=src, target=tgt, case_sensitive=cs, enabled=True))
        existing_keys.add(k)
        added += 1
    if added or not exists_book:
        save_terms(pair_key, existing, book_name)
    return book_name, added, skipped


# ---- 持久化读写（data/glossary.json，v2 多词库结构，自动无感兼容旧版 v1） ----


def _default_store() -> dict:
    return {"version": 2, "enabled": True, "books": {}}


def _clean_term_dicts(raw_list) -> list[dict]:
    cleaned: list[dict] = []
    seen: set[tuple[str, bool]] = set()
    if not isinstance(raw_list, list):
        return cleaned
    for item in raw_list:
        if isinstance(item, Term):
            src, tgt = item.source.strip(), item.target.strip()
            cs, en = bool(item.case_sensitive), bool(item.enabled)
        elif isinstance(item, dict):
            src = str(item.get("source", "")).strip()
            tgt = str(item.get("target", "")).strip()
            cs = bool(item.get("case_sensitive", False))
            en = bool(item.get("enabled", True))
        else:
            continue
        if not src or not tgt:
            continue
        k = (src if cs else src.lower(), cs)
        if k in seen:
            continue
        seen.add(k)
        cleaned.append(asdict(Term(source=src, target=tgt, case_sensitive=cs, enabled=en)))
    return cleaned


def _dicts_to_terms(raw_list) -> list[Term]:
    out: list[Term] = []
    for item in _clean_term_dicts(raw_list):
        out.append(
            Term(
                source=item["source"],
                target=item["target"],
                case_sensitive=item["case_sensitive"],
                enabled=item["enabled"],
            )
        )
    return out


def load_store() -> dict:
    try:
        if GLOSSARY_PATH.exists():
            data = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                enabled = bool(data.get("enabled", True))
                # 兼容旧版 v1（pairs: {pair_key: [terms]}）-> 自动迁移到默认词库
                if isinstance(data.get("books"), dict):
                    books_map: dict[str, list[dict]] = {}
                    for pk, blist in data["books"].items():
                        if not isinstance(blist, list):
                            continue
                        norm_books: list[dict] = []
                        seen_names: set[str] = set()
                        for b in blist:
                            if not isinstance(b, dict):
                                continue
                            bname = str(b.get("name", "")).strip() or DEFAULT_BOOK_NAME
                            if bname in seen_names:
                                continue
                            seen_names.add(bname)
                            norm_books.append(
                                {
                                    "name": bname,
                                    "enabled": bool(b.get("enabled", True)),
                                    "terms": _clean_term_dicts(b.get("terms", [])),
                                }
                            )
                        if norm_books:
                            books_map[pk] = norm_books
                    return {"version": 2, "enabled": enabled, "books": books_map}

                # v1 迁移路径
                books_map = {}
                old_pairs = data.get("pairs", {})
                if isinstance(old_pairs, dict):
                    for pk, tlist in old_pairs.items():
                        cleaned = _clean_term_dicts(tlist)
                        if cleaned:
                            books_map[pk] = [
                                {
                                    "name": DEFAULT_BOOK_NAME,
                                    "enabled": True,
                                    "terms": cleaned,
                                }
                            ]
                return {"version": 2, "enabled": enabled, "books": books_map}
    except Exception:
        pass
    return _default_store()


def save_store(store: dict) -> None:
    GLOSSARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    out = {
        "version": 2,
        "enabled": bool(store.get("enabled", True)),
        "books": store.get("books", {}),
    }
    GLOSSARY_PATH.write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _get_pair_books(store: dict, pair_key: str) -> list[dict]:
    books = store.setdefault("books", {}).setdefault(pair_key, [])
    if not books:
        books.append({"name": DEFAULT_BOOK_NAME, "enabled": True, "terms": []})
    return books


def _find_book(books: list[dict], book_name: str) -> dict | None:
    for b in books:
        if b["name"] == book_name:
            return b
    return None


def is_global_enabled() -> bool:
    return bool(load_store().get("enabled", True))


def set_global_enabled(on: bool) -> None:
    store = load_store()
    store["enabled"] = bool(on)
    save_store(store)


def list_books(pair_key: str) -> list[dict]:
    """列出指定语言对下的全部词库摘要：[{"name", "enabled", "count", "active_count"}]。"""
    store = load_store()
    books = store.get("books", {}).get(pair_key)
    if not books:
        return [{"name": DEFAULT_BOOK_NAME, "enabled": True, "count": 0, "active_count": 0}]
    out: list[dict] = []
    for b in books:
        terms = b.get("terms", [])
        active = sum(1 for t in terms if t.get("enabled", True))
        out.append(
            {
                "name": b["name"],
                "enabled": bool(b.get("enabled", True)),
                "count": len(terms),
                "active_count": active,
            }
        )
    return out


def create_book(
    pair_key: str,
    name: str,
    *,
    terms: list[Term] | None = None,
    enabled: bool = True,
) -> str:
    """在指定语言对下新建独立命名词库。"""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("词库名称不能为空")
    store = load_store()
    books = _get_pair_books(store, pair_key)
    if _find_book(books, clean_name) is not None:
        raise ValueError(f"词库「{clean_name}」已存在，请换一个名称")
    books.append(
        {
            "name": clean_name,
            "enabled": bool(enabled),
            "terms": _clean_term_dicts(terms or []),
        }
    )
    save_store(store)
    return clean_name


def rename_book(pair_key: str, old_name: str, new_name: str) -> str:
    clean_new = new_name.strip()
    if not clean_new:
        raise ValueError("新词库名称不能为空")
    if old_name == clean_new:
        return clean_new
    store = load_store()
    books = _get_pair_books(store, pair_key)
    target = _find_book(books, old_name)
    if target is None:
        raise KeyError(f"找不到词库：{old_name}")
    if _find_book(books, clean_new) is not None:
        raise ValueError(f"词库「{clean_new}」已存在")
    target["name"] = clean_new
    save_store(store)
    return clean_new


def delete_book(pair_key: str, name: str) -> None:
    store = load_store()
    books = _get_pair_books(store, pair_key)
    new_books = [b for b in books if b["name"] != name]
    if not new_books:
        new_books = [{"name": DEFAULT_BOOK_NAME, "enabled": True, "terms": []}]
    store["books"][pair_key] = new_books
    save_store(store)


def set_book_enabled(pair_key: str, name: str, enabled: bool) -> None:
    store = load_store()
    books = _get_pair_books(store, pair_key)
    target = _find_book(books, name)
    if target is None:
        return
    target["enabled"] = bool(enabled)
    save_store(store)


def list_terms(pair_key: str, book_name: str | None = None) -> list[Term]:
    """获取术语列表：指定 book_name 时只返回该词库；为 None 时合并该语言对下全部词库。"""
    store = load_store()
    books = store.get("books", {}).get(pair_key, [])
    if book_name is not None:
        target = _find_book(books, book_name)
        return _dicts_to_terms(target.get("terms", [])) if target else []

    merged: list[Term] = []
    seen: set[tuple[str, bool]] = set()
    for b in books:
        for t in _dicts_to_terms(b.get("terms", [])):
            k = (t.source if t.case_sensitive else t.source.lower(), t.case_sensitive)
            if k not in seen:
                seen.add(k)
                merged.append(t)
    return merged


def list_active_terms(pair_key: str) -> list[Term]:
    """合并该语言对下所有【已启用词库】中的【已启用词条】，供翻译引擎使用。"""
    store = load_store()
    books = store.get("books", {}).get(pair_key, [])
    active: list[Term] = []
    seen: set[tuple[str, bool]] = set()
    for b in books:
        if not b.get("enabled", True):
            continue
        for t in _dicts_to_terms(b.get("terms", [])):
            if not t.enabled:
                continue
            k = (t.source if t.case_sensitive else t.source.lower(), t.case_sensitive)
            if k not in seen:
                seen.add(k)
                active.append(t)
    return active


def save_terms(
    pair_key: str, terms: list[Term], book_name: str = DEFAULT_BOOK_NAME
) -> None:
    store = load_store()
    books = _get_pair_books(store, pair_key)
    target = _find_book(books, book_name)
    cleaned = _clean_term_dicts(terms)
    if target is None:
        books.append({"name": book_name, "enabled": True, "terms": cleaned})
    else:
        target["terms"] = cleaned
    save_store(store)


def upsert_term(
    pair_key: str, term: Term, book_name: str = DEFAULT_BOOK_NAME
) -> bool:
    """在指定词库中新增或覆盖同源词条；返回 True 表示新增，False 表示更新已有词条。"""
    src = term.source.strip()
    tgt = term.target.strip()
    if not src or not tgt:
        raise ValueError("源词和译词均不能为空")
    terms = list_terms(pair_key, book_name)
    key = src if term.case_sensitive else src.lower()
    for i, existing in enumerate(terms):
        ex_key = existing.source if existing.case_sensitive else existing.source.lower()
        if ex_key == key and existing.case_sensitive == term.case_sensitive:
            terms[i] = Term(
                source=src,
                target=tgt,
                case_sensitive=term.case_sensitive,
                enabled=term.enabled,
            )
            save_terms(pair_key, terms, book_name)
            return False
    terms.append(
        Term(
            source=src,
            target=tgt,
            case_sensitive=term.case_sensitive,
            enabled=term.enabled,
        )
    )
    save_terms(pair_key, terms, book_name)
    return True


def count_active(pair_key: str) -> int:
    return len(list_active_terms(pair_key))


def build_applier(pair_key: str) -> "GlossaryApplier | None":
    """若全局启用且当前语言对存在启用词条，返回 GlossaryApplier，否则返回 None。"""
    if not is_global_enabled():
        return None
    active = list_active_terms(pair_key)
    return GlossaryApplier(active) if active else None


# ---- 导入 / 导出（TSV / CSV / TXT / JSON） ----


def _read_text_smart(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_import_text(text: str, ext: str = ".tsv") -> list[Term]:
    """解析 TSV / CSV / TXT（源词=译词 或 源词→译词）或 JSON 格式的术语条目。"""
    ext = ext.lower()
    terms: list[Term] = []

    if ext == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            # 兼容简单 {"Isaure": "伊索尔"} 或导出结构
            for k, v in data.items():
                if isinstance(v, str) and k.strip() and v.strip():
                    terms.append(Term(source=k.strip(), target=v.strip()))
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    s = str(item.get("source", "")).strip()
                    t = str(item.get("target", "")).strip()
                    if s and t:
                        terms.append(
                            Term(
                                source=s,
                                target=t,
                                case_sensitive=bool(item.get("case_sensitive", False)),
                                enabled=bool(item.get("enabled", True)),
                            )
                        )
        return terms

    if ext == ".csv":
        reader = csv.reader(io.StringIO(text))
        for idx, row in enumerate(reader):
            if len(row) < 2:
                continue
            s, t = row[0].strip(), row[1].strip()
            if not s or not t or s.startswith("#"):
                continue
            if idx == 0 and s.lower() in ("source", "src", "源词", "原文"):
                continue
            terms.append(Term(source=s, target=t))
        return terms

    # .tsv / .txt 通用解析：支持 Tab、=、->、=>、→
    for idx, raw_line in enumerate(text.splitlines()):
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        src = tgt = ""
        if "\t" in line:
            parts = line.split("\t", 2)
            src, tgt = parts[0].strip(), parts[1].strip()
        elif _ARROW_SPLIT_RE.search(line):
            parts = _ARROW_SPLIT_RE.split(line, maxsplit=1)
            if len(parts) == 2:
                src, tgt = parts[0].strip(), parts[1].strip()
        elif "=" in line:
            parts = line.split("=", 1)
            src, tgt = parts[0].strip(), parts[1].strip()
        if not src or not tgt:
            continue
        if idx == 0 and src.lower() in ("source", "src", "源词", "原文"):
            continue
        terms.append(Term(source=src, target=tgt))
    return terms


def import_file(
    path: Path, pair_key: str, book_name: str = DEFAULT_BOOK_NAME
) -> tuple[int, int]:
    """从文件导入术语到指定词库（不存在则自动新建该词库），返回 (新增数, 更新数)。"""
    path = Path(path)
    parsed = parse_import_text(_read_text_smart(path), path.suffix)
    if not parsed:
        return 0, 0
    existing = list_terms(pair_key, book_name)
    index_map: dict[tuple[str, bool], int] = {}
    for i, t in enumerate(existing):
        k = (t.source if t.case_sensitive else t.source.lower(), t.case_sensitive)
        index_map[k] = i

    added = 0
    updated = 0
    for term in parsed:
        k = (term.source if term.case_sensitive else term.source.lower(), term.case_sensitive)
        if k in index_map:
            existing[index_map[k]] = term
            updated += 1
        else:
            index_map[k] = len(existing)
            existing.append(term)
            added += 1
    save_terms(pair_key, existing, book_name)
    return added, updated


def export_tsv(
    path: Path, pair_key: str, book_name: str | None = None
) -> int:
    """导出术语为 UTF-8-BOM TSV（Windows Excel 直接打开不乱码），返回导出条数。"""
    terms = list_terms(pair_key, book_name)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["source\ttarget"]
    for t in terms:
        lines.append(f"{t.source}\t{t.target}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return len(terms)


def export_txt(
    path: Path, pair_key: str, book_name: str | None = None
) -> int:
    """导出术语为记事本友好的 TXT（每行「源词 = 译词」，附简明格式注释），返回导出条数。"""
    terms = list_terms(pair_key, book_name)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    title_book = book_name or "全部词库"
    lines = [
        f"# LocaTrans 术语词库（{pair_key} · {title_book}）",
        "# 格式规则：每行一条，支持「源词 = 译词」「源词 -> 译词」或 Tab 分隔；# 开头为注释行",
        "",
    ]
    for t in terms:
        lines.append(f"{t.source} = {t.target}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(terms)


def export_file(
    path: Path, pair_key: str, book_name: str | None = None
) -> int:
    """按文件扩展名自动导出 TXT（源词 = 译词）或 TSV（Tab 分隔）。"""
    path = Path(path)
    if path.suffix.lower() == ".txt":
        return export_txt(path, pair_key, book_name)
    return export_tsv(path, pair_key, book_name)


# ---- NMT 术语锚点保护与还原 ----


def _compile_term_pattern(term: Term) -> re.Pattern:
    escaped = re.escape(term.source)
    flags = 0 if term.case_sensitive else re.IGNORECASE
    if _ASCII_WORD_RE.match(term.source):
        # 拉丁/数字词条加词边界，防止 "AI" 误伤 "WAIT"、"Ward" 误伤 "Award"
        return re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", flags)
    return re.compile(escaped, flags)


class GlossaryApplier:
    """在 NMT 翻译前后执行安全锚点保护与还原（实测 ZTRM00 在 Opus-MT / NLLB 存活率 100%）。"""

    def __init__(self, terms: list[Term]) -> None:
        # 按源词长度降序：确保长词组（如 "Seventh Ward"）优先于短词（如 "Ward"）匹配
        active = [t for t in terms if t.enabled and t.source.strip() and t.target.strip()]
        active.sort(key=lambda t: len(t.source), reverse=True)
        self.terms = active
        self._compiled: list[tuple[Term, re.Pattern]] = [
            (t, _compile_term_pattern(t)) for t in active
        ]

    def __bool__(self) -> bool:
        return bool(self._compiled)

    def _pick_prefix(self, text: str) -> str:
        upper = text.upper()
        for prefix in ("ZTRM", "ZXTR", "ZQTM", "ZPTM"):
            if prefix not in upper:
                return prefix
        return "ZTRMX"

    def protect(self, text: str) -> tuple[str, dict[str, str], str | None]:
        """用安全锚点替换命中的术语。

        返回 (替换后的文本, {锚点: 目标译词}, 整段精确命中译词或None)。
        若整段文本恰好等于某一条术语，直接返回 exact_target 跳过模型推理。
        """
        if not self._compiled or not text.strip():
            return text, {}, None

        stripped = text.strip()
        for term, _pat in self._compiled:
            if term.case_sensitive:
                if stripped == term.source:
                    return text, {}, term.target
            else:
                if stripped.lower() == term.source.lower():
                    return text, {}, term.target

        # 收集所有不重叠命中区间（按长词优先，再按位置升序）
        occupied: list[tuple[int, int]] = []
        matches: list[tuple[int, int, str]] = []  # (start, end, target)

        def overlaps(s: int, e: int) -> bool:
            return any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied)

        for term, pat in self._compiled:
            for m in pat.finditer(text):
                s, e = m.start(), m.end()
                if not overlaps(s, e):
                    occupied.append((s, e))
                    matches.append((s, e, term.target))

        if not matches:
            return text, {}, None

        matches.sort(key=lambda x: x[0])
        prefix = self._pick_prefix(text)

        # 相同目标词复用同一个锚点，减少模型需要搬运的不同占位符数量
        target_to_tok: dict[str, str] = {}
        mapping: dict[str, str] = {}
        out_parts: list[str] = []
        pos = 0
        for s, e, target in matches:
            out_parts.append(text[pos:s])
            tok = target_to_tok.get(target)
            if tok is None:
                tok = f"{prefix}{len(target_to_tok):02d}"
                target_to_tok[target] = tok
                mapping[tok] = target
            out_parts.append(tok)
            pos = e
        out_parts.append(text[pos:])
        return "".join(out_parts), mapping, None

    def restore(self, translated: str, mapping: dict[str, str]) -> tuple[str, bool]:
        """把译文中的锚点还原为目标译词。返回 (还原后译文, 是否全部锚点均完好还原)。"""
        if not mapping:
            return translated, True
        out = translated
        all_ok = True
        for tok, target in mapping.items():
            # 兼容模型偶发改大小写或在前缀与数字间插空格（如 "Ztrm 00"）
            prefix_part = re.escape(tok[:-2])
            num_part = re.escape(tok[-2:])
            pat = re.compile(rf"{prefix_part}\s*{num_part}", re.IGNORECASE)
            new_out, count = pat.subn(lambda _m, rep=target: rep, out)
            if count == 0:
                all_ok = False
            out = new_out
        return out, all_ok
