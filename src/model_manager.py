"""模型下载：从 HF 镜像拉取预转换权重到工作区 models/ 目录。

也可命令行手动下载:
    python src/model_manager.py gaudi/opus-mt-zh-en-ctranslate2 opus-mt-zh-en-ct2
"""
import os
import shutil
import sys
from pathlib import Path

from paths import app_root

ROOT = app_root()

# 缓存与镜像全部固定在工作区内
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", str(ROOT / ".hf-cache"))

MODELS_DIR = ROOT / "models"

# NLLB 官方分词器（与 ct2 转换词表同源；第三方仓库自带的分词器配置有兼容问题）
NLLB_TOKENIZER_DIR = MODELS_DIR / "nllb-tokenizer"
_NLLB_TOKENIZER_FILES = ["sentencepiece.bpe.model", "special_tokens_map.json",
                         "tokenizer_config.json"]


def ensure_nllb_tokenizer() -> Path:
    """确保 NLLB 官方分词器就位（幂等，体积很小）。"""
    if (NLLB_TOKENIZER_DIR / "sentencepiece.bpe.model").exists():
        return NLLB_TOKENIZER_DIR
    from huggingface_hub import snapshot_download

    NLLB_TOKENIZER_DIR.parent.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id="facebook/nllb-200-distilled-600M",
        allow_patterns=_NLLB_TOKENIZER_FILES,
        local_dir=NLLB_TOKENIZER_DIR,
    )
    return NLLB_TOKENIZER_DIR


def download_model(repo_id: str, dest_name: str) -> Path:
    """下载 repo_id 到 models/<dest_name>，返回目标目录。"""
    from huggingface_hub import snapshot_download

    dest = MODELS_DIR / dest_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=repo_id, local_dir=dest)
    return dest


def downloaded_size(dest_name: str) -> int:
    """目录当前字节数（用于界面显示下载进度与磁盘占用）。"""
    dest = MODELS_DIR / dest_name
    if not dest.exists():
        return 0
    total = 0
    for p in dest.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
    return total


def delete_model(dest_name: str) -> bool:
    """删除 models/<dest_name> 目录，释放磁盘空间。"""
    dest = MODELS_DIR / dest_name
    if not dest.exists():
        return False
    shutil.rmtree(dest)
    return True


if __name__ == "__main__":
    repo = sys.argv[1] if len(sys.argv) > 1 else "gaudi/opus-mt-zh-en-ctranslate2"
    name = sys.argv[2] if len(sys.argv) > 2 else "opus-mt-zh-en-ct2"
    path = download_model(repo, name)
    print(f"下载完成: {path}")
    for f in sorted(path.iterdir()):
        if f.is_file():
            print(f"  {f.name:<30} {f.stat().st_size / 1024 / 1024:8.1f} MB")
