"""句级断句测试：切句正确性 + 段落逐句翻译后按行拼回。

不启动 GUI，直接测引擎层。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from engine import Translator, split_sentences

# ---- 1. 切句正确性：缩写与引号不误切 ----
sample = (
    "Mr. Dorn worked forty years in the deep stacks. "
    "He arrived at 3 p.m. on Tuesday. "
    "\"Somebody upstairs flagged it,\" Ett said from the doorway. "
    "Then they left."
)
sents = split_sentences(sample)
print(f"样例切出 {len(sents)} 句:")
for s in sents:
    print(f"  | {s}")

assert 3 <= len(sents) <= 4, f"切句数量异常: {len(sents)}"
assert not any(s.strip() in ("Mr.", "p.m.") for s in sents), "缩写被误切!"
assert sents[0].startswith("Mr. Dorn"), "第一句应以 Mr. Dorn 开头"
assert sents[-1] == "Then they left.", f"末句异常: {sents[-1]!r}"
print("[1] 切句 OK: Mr./p.m./引号均未被误切")

# ---- 2. 段落（多句一行）逐句翻译后拼回一行 ----
paragraph = (
    "The dead pay last. That was the first rule Isaure had learned at the Bureau. "
    "Somebody had to knock on doors, and in the Seventh Ward, that somebody was her."
)
engine = Translator.for_pair("en", "zh")
blocks = list(
    engine.translate_stream([paragraph], sentence_split=True, join_sep="")
)
assert len(blocks) >= 1
out_lines = [ln for lines, _d, _t in blocks for ln in lines]  # 解包 (行列表, 完成数, 总数) 元组
assert len(out_lines) == 1, f"段落应拼回一行, 实际 {len(out_lines)} 行"
zh = out_lines[0]
print(f"\n段落译文（单行）:\n  {zh}")
assert len(zh) > 10
print("[2] 段落逐句翻译 + 按行拼回 OK")

# ---- 3. 中断时半翻行 = 已翻句子 + 原文剩余 ----
long_para = "First sentence here. Second sentence follows. Third one arrives. Fourth and final."
gen = engine.translate_stream(
    [long_para],
    sentence_split=True,
    join_sep=" ",
    should_stop=lambda: True,  # 立即停止
)
tail = [ln for lines, _d, _t in gen for ln in lines]
assert len(tail) == 1
print(f"\n立即中断的半翻行:\n  {tail[0]}")
assert tail[0].startswith("First sentence here. "), "半翻行应保留原文剩余部分"
print("[3] 中断半翻行 OK")

print("\n句级断句测试通过 [OK]")
