"""M0 验证脚本：opus-mt-en-zh (CTranslate2, CPU INT8) 的速度与质量。

测什么:
  1. 模型加载时间
  2. 单句翻译延迟（预热后取平均）
  3. 批量翻译吞吐（句/秒、字符/秒）
  4. 译文质量（肉眼检查样例输出）
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models" / "opus-mt-en-zh-ct2"

SAMPLES = [
    "Neural machine translation has replaced rule-based systems in most commercial translation services.",
    "We will hold a meeting tomorrow morning to discuss the quarterly budget.",
    "To configure the firewall, open the control panel and select Network Settings.",
    "The weather is nice today, let's go for a picnic in the park.",
]

# 批量测试用的长段落
PARAGRAPH = (
    "Privacy is one of the main reasons why people choose offline translation tools. "
    "When a document never leaves your computer, there is no risk of it being stored on a remote server. "
    "Modern neural translation models are small enough to run entirely on a laptop processor. "
    "Quantization reduces the memory footprint by storing weights with fewer bits. "
    "As a result, a translation engine can process hundreds of sentences per minute without any internet connection. "
    "This makes local translation ideal for confidential business documents and personal notes."
)


def translate_one(translator, tokenizer, text: str) -> str:
    src_tokens = tokenizer.convert_ids_to_tokens(tokenizer.encode(text))
    result = translator.translate_batch([src_tokens])
    hyp = result[0].hypotheses[0]
    return tokenizer.decode(tokenizer.convert_tokens_to_ids(hyp))


def main() -> None:
    # ---- 1. 加载 ----
    t0 = time.perf_counter()
    from transformers import MarianTokenizer
    import ctranslate2

    tokenizer = MarianTokenizer.from_pretrained(str(MODEL_DIR))
    translator = ctranslate2.Translator(
        str(MODEL_DIR), device="cpu", compute_type="int8", inter_threads=4
    )
    load_s = time.perf_counter() - t0
    print(f"[加载] {load_s:.2f}s  (cpu / int8 / inter_threads=4)")

    # ---- 2. 单句延迟（预热 1 次 + 测 5 次）----
    warm = translate_one(translator, tokenizer, SAMPLES[0])
    t0 = time.perf_counter()
    n = 5
    for _ in range(n):
        translate_one(translator, tokenizer, SAMPLES[1])
    lat_s = (time.perf_counter() - t0) / n
    print(f"[单句延迟] {lat_s * 1000:.0f} ms/句（预热后，{n} 次平均）")

    # ---- 3. 批量吞吐 ----
    texts = PARAGRAPH.split(". ")
    texts = [t if t.endswith(".") else t + "." for t in texts]
    batch = texts * 10  # 60 句
    tokens_batch = [tokenizer.convert_ids_to_tokens(tokenizer.encode(t)) for t in batch]
    total_chars = sum(len(t) for t in batch)

    t0 = time.perf_counter()
    results = translator.translate_batch(tokens_batch, max_batch_size=32)
    elapsed = time.perf_counter() - t0
    print(f"[批量吞吐] {len(batch)} 句 / {total_chars} 字符 共 {elapsed:.2f}s"
          f" → {len(batch) / elapsed:.1f} 句/秒, {total_chars / elapsed:.0f} 字符/秒")

    # ---- 4. 质量样例 ----
    print("\n===== 质量检查（en → zh）=====")
    for s in SAMPLES:
        print(f"\nEN: {s}")
        print(f"ZH: {translate_one(translator, tokenizer, s)}")

    print("\n--- 段落（逐句翻译）---")
    print(f"EN: {PARAGRAPH}")
    print(f"ZH: {' '.join(translate_one(translator, tokenizer, t) for t in texts)}")

    # 验证 warm 结果非空
    assert warm, "翻译结果为空"
    print("\nM0 验证完成 [OK]")


if __name__ == "__main__":
    sys.exit(main())
