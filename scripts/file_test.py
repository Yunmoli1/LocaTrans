"""文件翻译端到端测试：txt / md / srt 三格式的 提取→真实翻译→重建→断言。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import formats
import model_manager
from engine import Translator, make_passthrough

# CJK 互斥透传回归断言（中译外全军覆没事故的防回归锁）
pt_ja, pt_zh, pt_ko = make_passthrough('ja'), make_passthrough('zh'), make_passthrough('ko')
assert not pt_ja('他慢慢离开了房间。'), '中文不应被当成日文透传'
assert pt_ja('彼はゆっくりと部屋を出て行った。'), '日文应对日目标透传'
assert not pt_zh('これは日本語です。'), '日文不应被当成中文透传'
assert pt_zh('这是中文句子。'), '中文应对中文目标透传'
assert not pt_ko('他慢慢离开了房间。'), '中文不应被当成韩文透传'
assert pt_zh('------ ======'), '纯装饰线应透传'
assert not pt_zh('Он медленно вышел из комнаты.'), '俄文不应被当成装饰线透传（西里尔字母是字母）'
assert not pt_zh('Er verließ langsam das Zimmer.'), '德文不应透传'

TMP = ROOT / "data" / "tmp-filetest"
TMP.mkdir(parents=True, exist_ok=True)

model_manager.ensure_nllb_tokenizer()  # 幂等
engine = Translator.for_pair("en", "zh")
passthrough = make_passthrough("zh")


def translate(units_text: list[str]) -> list[str]:
    """与界面 FileWorker 完全相同的翻译路径（含透传）。"""
    texts = list(units_text)
    out: list[str] = []
    for lines, _d, _t in engine.translate_stream(texts, passthrough=passthrough):
        out.extend(lines)
    assert len(out) == len(texts)
    return out

# ---- 1. TXT ----
txt_path = TMP / "sample.txt"
txt_path.write_text(
    "The empire must pay its debts.\n"
    "\n"
    "这是已经存在的中文句子。\n"
    "Somebody had to knock on doors.",
    encoding="utf-8",
)
sf = formats.load(txt_path)
assert len(sf.units) == 3, f"txt 应有 3 个单元(空行不计), 实际 {len(sf.units)}"
trans = translate([u.text for u in sf.units])
out = formats.rebuild(sf, trans, TMP / "sample.translated.txt")
content = out.read_text(encoding="utf-8").splitlines()
assert content[1] == "", "空行应保留"
assert content[2] == "这是已经存在的中文句子。", f"中文行应透传: {content[2]!r}"
assert "债务" in content[0] or "债" in content[0], f"首行译文异常: {content[0]!r}"
print(f"[1] txt OK → {content}")

# ---- 2. SRT ----
srt_path = TMP / "sample.srt"
srt_path.write_text(
    "1\n"
    "00:00:01,000 --> 00:00:04,000\n"
    "The dead pay last.\n"
    "\n"
    "2\n"
    "00:00:05,000 --> 00:00:08,000\n"
    "Somebody had to knock on doors.\n"
    "That was the rule.\n",
    encoding="utf-8",
)
sf = formats.load(srt_path)
assert len(sf.units) == 3, f"srt 应有 3 个文本单元, 实际 {len(sf.units)}"
trans = translate([u.text for u in sf.units])
out = formats.rebuild(sf, trans, TMP / "sample.translated.srt")
lines = out.read_text(encoding="utf-8").splitlines()
assert lines[0] == "1" and lines[1] == "00:00:01,000 --> 00:00:04,000", lines[:2]
assert "2" in lines and "00:00:05,000 --> 00:00:08,000" in lines
assert any("敲门" in ln for ln in lines), f"正文应已翻译: {lines}"
print(f"[2] srt OK → 时间轴/序号保留, 正文已翻译")

# ---- 3. Markdown ----
md_path = TMP / "sample.md"
md_path.write_text(
    "# The Memory Tithe\n"
    "\n"
    "```python\n"
    "print('do not translate me')\n"
    "```\n"
    "\n"
    "- Read the file [from the archive](https://example.com/doc) first.\n"
    "\n"
    "| Name | Rule |\n"
    "|------|------|\n"
    "| Isaur | The dead pay last. |\n",
    encoding="utf-8",
)
sf = formats.load(md_path)
texts = [u.text for u in sf.units]
assert not any("do not translate me" in t for t in texts), "代码块不应进入翻译单元"
assert not any(t.startswith("#") for t in texts), "标题前缀应被剥离"
assert not any("|" in t for t in texts), "表格行应按单元格拆分"
assert "The dead pay last." in texts, "表格单元格应成为独立单元"
trans = translate(texts)
out = formats.rebuild(sf, trans, TMP / "sample.translated.md")
lines = out.read_text(encoding="utf-8").splitlines()
assert lines[0].startswith("# "), f"标题前缀应还原: {lines[0]!r}"
assert "```python" in lines and any("do not translate me" in ln for ln in lines), "代码块应原样保留"
assert "](https://example.com/doc)" in "\n".join(lines), "链接 URL 应原样保留"
assert "名称名称" not in "\n".join(lines), "复读应被折叠"
assert any("|" in ln and ("伊索" in ln or "伊" in ln or "绍尔" in ln) for ln in lines), \
    f"表格单元格应翻译: {lines}"
print(f"[3] md OK → 标题前缀/代码块/链接/表格 全部处理正确")

# 清理
for p in TMP.iterdir():
    p.unlink()
TMP.rmdir()
print("\n文件翻译端到端测试通过 [OK]")
