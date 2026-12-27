"""下载预转换好的 CTranslate2 模型（默认走 hf-mirror，国内网络可用）。

用法:
    python scripts/download_model.py [模型仓库名] [本地目录]
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 在导入 huggingface_hub 之前设置：镜像端点 + 缓存全部固定在工作区内
HF_MIRROR = "https://hf-mirror.com"
os.environ.setdefault("HF_ENDPOINT", HF_MIRROR)
os.environ.setdefault("HF_HOME", str(ROOT / ".hf-cache"))


def main() -> None:
    repo_id = sys.argv[1] if len(sys.argv) > 1 else "gaudi/opus-mt-en-zh-ctranslate2"
    local_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("models/opus-mt-en-zh-ct2")

    from huggingface_hub import snapshot_download

    print(f"仓库: {repo_id}")
    print(f"镜像: {os.environ['HF_ENDPOINT']}")
    print(f"目标: {local_dir.resolve()}\n")

    path = snapshot_download(
        repo_id=repo_id,
        local_dir=local_dir,
    )
    print(f"\n下载完成: {path}")

    for f in sorted(Path(path).iterdir()):
        size_mb = f.stat().st_size / 1024 / 1024
        print(f"  {f.name:<30} {size_mb:8.1f} MB")


if __name__ == "__main__":
    main()
