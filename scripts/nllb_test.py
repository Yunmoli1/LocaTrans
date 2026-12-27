"""NLLB 日→中 真实翻译质量验证（需权重已下载）。"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from engine import Translator, make_passthrough
import model_manager

model_manager.ensure_nllb_tokenizer()  # 官方分词器（很小，幂等）
engine = Translator.for_pair("ja", "zh")
print(f"引擎: {engine.label} | family={engine.family} | tgt={engine.tgt_lang}\n")

SAMPLES = [
    "東京タワーは午前九時に開門します。入場料は大人一千二百円です。",
    "彼はゆっくりと部屋を出て行った。誰も彼を止めなかった。",
    "この小説は帝国と記憶をめぐる物語である。死者は最後に支払をする。誰かが扉を叩かなければならなかった。",
    "第六区の会計は朝の七時に始まる。塔の影が机に落ちていた。",
]

passthrough = make_passthrough("zh")
todo = [s for s in SAMPLES if not passthrough(s)]

t0 = time.perf_counter()
blocks = list(
    engine.translate_stream(
        todo,
        passthrough=passthrough,
        sentence_split=True,
        join_sep=engine.join_sep,
        split_lang=engine.split_lang,
    )
)
elapsed = time.perf_counter() - t0

out_lines = [ln for lines, _d, _t in blocks for ln in lines]
for s in todo:
    print(f"JA: {s}")
print("\nZH:")
for l in out_lines:
    print(f"  {l}")
print(f"\n{len(todo)} 句共 {len(''.join(todo))} 字符, 用时 {elapsed:.2f}s")
print("NLLB 质量验证完成 [OK]")
