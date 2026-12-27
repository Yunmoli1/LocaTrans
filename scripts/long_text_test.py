"""M3-2 专项回归测试：超长文本安全切分 + 批次异常逐段重试与原文兜底 + 短词防复读。

验收项:
  1. 1200+ 词无句号单行 txt 经 formats.load → translate_stream → formats.rebuild 不抛异常且有中文译文
  2. 极端无标点无空格长串经字符二分兜底不触发 512 位置编码越界
  3. 构造单段异常场景：整批失败自动逐段重试，正常段照常翻译，失败段以原文顶替并记入 errors，文件照常输出
  4. 短词（Hello / Name / Rule）防幻觉防复读 & 中文标点规整不误伤数字/时间/URL
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import formats
from engine import Translator, is_mostly_cjk, make_passthrough

engine = Translator.for_pair("en", "zh")
passthrough = make_passthrough("zh")

# ---- 1. 1200 词无句号单行 txt 端到端翻译 ----
long_line = ", ".join(
    f"entry {i} recording the heavy grain tribute sealed inside the imperial archive vault"
    for i in range(100)
)
assert len(long_line.split()) >= 1200, f"词数不足 1200: {len(long_line.split())}"
assert engine._token_len(long_line) > 512, "测试样本应远超 Marian 512 位置编码上限"

with tempfile.TemporaryDirectory() as td:
    td_p = Path(td)
    src_txt = td_p / "long_single_line.txt"
    src_txt.write_text(long_line + "\n", encoding="utf-8")

    sf = formats.load(src_txt)
    assert len(sf.units) == 1
    errors: list[tuple[int, str]] = []
    out_units: list[str] = []
    for block, _d, _t in engine.translate_stream(
        [u.text for u in sf.units],
        passthrough=passthrough,
        sentence_split=True,
        join_sep=engine.join_sep,
        split_lang=engine.split_lang,
        errors=errors,
    ):
        out_units.extend(block)
    assert not errors, f"正常超长文本不应有失败段: {errors}"
    assert len(out_units) == 1 and is_mostly_cjk(out_units[0]), out_units[0][:120]

    rebuilt = formats.rebuild(sf, out_units, td_p / "long_single_line.translated.txt")
    content = rebuilt.read_text(encoding="utf-8").strip()
    assert len(content) > 200 and is_mostly_cjk(content)
    print(f"[1] 1200+ 词无句号单行 txt 端到端 OK (输出 {len(content)} 字)")

    # ---- 2. 极端无标点无空格长串二分兜底 ----
    unbroken = "archivevaultledger" * 100
    assert engine._token_len(unbroken) > 512
    pieces = engine.split_overlong(unbroken, engine.max_tokens)
    assert len(pieces) >= 2 and all(engine._token_len(p) <= engine.max_tokens for p in pieces)
    res_unbroken = engine.translate(unbroken)
    assert isinstance(res_unbroken, str) and len(res_unbroken) > 0
    print(f"[2] 极端无标点无空格长串二分兜底 OK (切分 {len(pieces)} 块)")

    # ---- 3. 构造批次失败：逐段重试 + 失败原文顶替 + 文件照常输出 ----
    poison = "POISON_TRIGGER_SEGMENT_999"
    lines = [
        "The empire must pay its debts.",
        f"Something broke around {poison} here.",
        "Somebody had to knock on doors.",
    ]
    fail_txt = td_p / "partial_fail.txt"
    fail_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    sf_fail = formats.load(fail_txt)

    orig_batch = engine.translate_batch

    def flaky_batch(batch_texts: list[str], max_batch_size: int = 32) -> list[str]:
        if any(poison in s for s in batch_texts):
            raise RuntimeError("simulated CT2 backend failure")
        return orig_batch(batch_texts, max_batch_size=max_batch_size)

    engine.translate_batch = flaky_batch  # type: ignore[method-assign]
    try:
        fail_errors: list[tuple[int, str]] = []
        fail_outs: list[str] = []
        for block, _d, _t in engine.translate_stream(
            [u.text for u in sf_fail.units],
            passthrough=passthrough,
            sentence_split=True,
            join_sep=engine.join_sep,
            split_lang=engine.split_lang,
            errors=fail_errors,
        ):
            fail_outs.extend(block)
    finally:
        engine.translate_batch = orig_batch  # type: ignore[method-assign]

    assert len(fail_outs) == 3, f"失败兜底后输出行数应一致: {fail_outs}"
    assert is_mostly_cjk(fail_outs[0]), f"第 1 行正常段应翻译成功: {fail_outs[0]!r}"
    assert fail_outs[1] == lines[1], f"失败段应以原文顶替: {fail_outs[1]!r}"
    assert is_mostly_cjk(fail_outs[2]), f"第 3 行正常段应翻译成功: {fail_outs[2]!r}"
    assert len(fail_errors) == 1 and fail_errors[0][0] == 1, fail_errors

    out_fail = formats.rebuild(sf_fail, fail_outs, td_p / "partial_fail.translated.txt")
    rebuilt_lines = out_fail.read_text(encoding="utf-8").splitlines()
    assert rebuilt_lines[1] == lines[1], rebuilt_lines
    print(f"[3] 批次失败逐段重试 + 原文顶替 + 文件照常输出 OK (errors={fail_errors})")

# ---- 4. 短词质量 & 中文标点规整回归锁 ----
hello_zh = engine.translate("Hello")
name_zh = engine.translate("Name")
rule_zh = engine.translate("Rule")
assert "哈哈" not in hello_zh and "你好你好" not in hello_zh, hello_zh
assert "名称名称" not in name_zh and "规则规则" not in rule_zh, (name_zh, rule_zh)
pp = engine._postprocess("总价 1,200 元, 耗时 3.5 秒, 3:30 见, 链接: https://example.com!")
assert "1,200" in pp and "3.5" in pp and "3:30" in pp and "https://example.com" in pp, pp
assert "，" in pp and "：" in pp and "！" in pp and "， " not in pp, pp
print(f"[4] 短词防复读 & 中文标点规整 OK ({hello_zh!r}, {name_zh!r}, {rule_zh!r})")

print("\nM3-2 长文本切分与失败兜底测试通过 [OK]")
