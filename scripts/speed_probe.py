"""速度对照实验：全量批量 vs 流式分块（16/32/64）。

用小说式长段落文本测 CTranslate2 在不同批处理粒度下的吞吐，
定位流式改造引入的速度回退，并选出流式模式的最佳块大小。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models" / "opus-mt-en-zh-ct2"
sys.path.insert(0, str(ROOT / "src"))

PARAS = [
    "The dead pay last. That was the first rule the Bureau had learned, and it remained the truest thing anyone knew about the Empire, for every grain in the household vault was weighed and sealed before the body was cold enough to bury.",
    "Isaure Venn sat at her desk in the Bureau annex with a case file open in front of her, and the tower's shadow laid across it like a dropped ruler, and you could see the Bureau tower from every window in the city.",
    "The case file concerned a retired archivist, deceased eleven days, cause recorded as heart failure, age recorded as eighty-one, although age in the Bureau's ledger was a soft number at best because a man's birth year depended on which census had survived the prunings.",
    "\"Somebody upstairs flagged it,\" Ett said from the doorway. \"There's a wax dot on the corner. Green means somebody wants to know how it goes.\"",
    "Her writ lay on the desk, official weight and all, stamped twice and countersigned once, good for the opening of one household vault, and beside it sat her kit, the wax and the seal and the little brass probe, arranged in the order she would use them.",
    "All of it was being remembered by somebody, whether they wanted to be or not, and that was the deal the Empire had made with its people, and the deal had never once been read aloud in full.",
]
SHORTS = [
    "\"A tower flag.\"",
    "That somebody, in the Seventh Ward, was her.",
    "He had paid every Counting on time.",
    "\"Green means somebody wants to know everything before I've seen anything,\" Issa said.",
]


def make_lines(n: int) -> list[str]:
    base = [p for para in PARAS for p in (para,)]
    base += SHORTS
    lines = []
    for i in range(n):
        lines.append(base[i % len(base)])
    return lines


def main() -> None:
    from engine import Translator, is_mostly_cjk

    engine = Translator("opus-mt-en-zh-ct2")
    translator = engine._translator

    lines = make_lines(384)
    todo = [l for l in lines if not is_mostly_cjk(l)]
    n = len(todo)
    print(f"测试文本: {len(lines)} 行 (需翻译 {n} 行)\n")

    def run_all() -> float:
        t0 = time.perf_counter()
        translator.translate_batch(
            [engine._encode(t) for t in todo],
            max_batch_size=32,
        )
        return time.perf_counter() - t0

    def run_stream(chunk_size: int) -> float:
        t0 = time.perf_counter()
        gen = engine.translate_stream(todo, chunk_size=chunk_size)
        for _ in gen:
            pass
        return time.perf_counter() - t0

    # 预热
    run_stream(16)

    a1 = run_all()
    print(f"[全量批量    ] {a1:6.2f}s  → {n / a1:6.1f} 段/秒")
    a2 = run_all()
    print(f"[全量批量重复] {a2:6.2f}s  → {n / a2:6.1f} 段/秒  (观察波动)")
    for cs in (16, 32, 64, 128):
        t = run_stream(cs)
        print(f"[流式 chunk={cs:<3}] {t:6.2f}s  → {n / t:6.1f} 段/秒")


if __name__ == "__main__":
    main()
