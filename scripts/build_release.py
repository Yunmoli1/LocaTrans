"""一键构建绿色独立发行包 dist/LocaTrans/（PyInstaller --onedir，朋友电脑无需安装 Python）。

用法:
    .venv\\Scripts\\python.exe scripts\\build_release.py                  # 轻量发行包（不含翻译权重，首次按需镜像下载）
    .venv\\Scripts\\python.exe scripts\\build_release.py --with-en-zh     # 附带中↔英权重（开箱即用，约 +300 MB）
    .venv\\Scripts\\python.exe scripts\\build_release.py --with-all-models # 附带本地全部语言对权重（完全断网可用）
    .venv\\Scripts\\python.exe scripts\\build_release.py --zip            # 额外压出可上传 GitHub Release 的 .zip 包（可与上面任意参数组合）
"""
from __future__ import annotations

import importlib.metadata
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
OUT_DIR = DIST_DIR / "LocaTrans"
WORK_DIR = ROOT / "build" / "pyi-work"
SPEC_DIR = ROOT / "build" / "pyi-spec"

README_FOR_FRIENDS = """==================================================
  LocaTrans - 完全离线的本地桌面翻译工具（绿色版）
==================================================

一、直接打开使用
  双击本目录内的「LocaTrans.exe」即可启动，无需安装 Python。

二、关于翻译模型（首次使用）
  1. 若本目录的 models/ 里未自带模型，打开软件或切换新语言对时，
     会弹窗询问是否从国内镜像（hf-mirror.com）下载权重，确认后等待完成即可；
     下完后永久保存在本地 models/ 文件夹，以后彻底离线使用。
  2. 也可在左侧「⚙ 设置」中随时查看本地模型占用、更换镜像或删除不需要的模型。

三、常用快捷键
  - Ctrl + Enter          : 开始翻译
  - Esc                   : 停止当前翻译 / 关闭截图浮窗
  - Ctrl + V（原文框内）   : 粘贴文字；若剪贴板是截图则自动离线 OCR 识别并翻译
  - Alt + Shift + S（全局）: 框选屏幕任意区域，离线 OCR 并弹出轻量翻译浮窗
  - Alt + Shift + Q（全局）: 任意软件中一键唤出 / 隐藏 LocaTrans
  - Alt + Shift + T（全局）: 剪贴板快翻（复制文字或截图后一键弹出翻译）
  * 全局热键与截图展示方式（浮窗 / 主窗口）均可在左侧「⚙ 设置」中自由调整；
    热键冲突时点击「自动分配可用键」即可一键分配空闲组合键。

四、核心功能与支持格式
  - 文本翻译    : 中↔英支持极速 Opus-MT 与高质量 NLLB-200 自由切换，另支持日/韩/法/俄/德/西
  - 截图翻译    : 全局快捷键框选区域，支持选区旁轻量浮窗（复制/展开原文/钉住/重截/送主窗）
  - 文件翻译    : 直接拖入文件或文件夹，全格式原样保真输出：
                  .txt / .md / .srt / .vtt / .docx / .xlsx / .pptx /
                  .pdf（保留图片、表格、独立公式；双语模式输出左右并排对照 PDF）/
                  .png / .jpg / .jpeg / .webp / .bmp（智能抹底自适应嵌字回填）
  - 多词库术语表: 支持多词库独立启停、一键载入内置词库（AI 论文 / 软件开发 / 学术写作），
                  支持记事本友好的 .txt（源词 = 译词）与 .tsv / .csv 导入导出

五、个人数据存储位置
  所有翻译历史、自定义词库和设置都只保存在本目录的 data/ 文件夹中，
  绝不上传云端；不需要时直接删掉整个文件夹即可干净卸载。
"""

EXCLUDE_MODULES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtSpatialAudio",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtTest",
    "PySide6.QtBluetooth",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtStateMachine",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtTextToSpeech",
    "torch",
    "tensorflow",
    "scipy",
    "matplotlib",
    "IPython",
    "tkinter",
    "unittest",
    "pytest",
    # 已改用纯 sentencepiece 直调分词，彻底摆脱庞大的 transformers 全家桶（不动 .venv）
    "transformers",
    "tokenizers",
    "safetensors",
    "sacremoses",
    "pydantic",
    "pydantic_core",
    "pymupdf4llm",
    "pymupdf_layout",
    "networkx",
    "tabulate",
]

METADATA_CANDIDATES = [
    "huggingface_hub",
    "tqdm",
    "filelock",
    "packaging",
    "numpy",
    "pyyaml",
    "pillow",
    "sentencepiece",
    "ctranslate2",
    "rapidocr_onnxruntime",
    "onnxruntime",
]

# 仅在 dist/LocaTrans/_internal/ 后处理阶段剔除的冗余文件（零功能损失，不动 .venv）
PRUNE_REL_GLOBS = [
    # 1. OpenCV 视频编解码库（39 MB，我们只处理静态图片不做视频解码）
    "cv2/opencv_videoio_ffmpeg*.dll",
    # 2. PySide6 未使用的软件 OpenGL / QML / Quick / PDF / Shader 组件（~40 MB）
    "PySide6/opengl32sw.dll",
    "PySide6/Qt6Quick*.dll",
    "PySide6/Qt6Qml*.dll",
    "PySide6/Qt6Pdf*.dll",
    "PySide6/Qt6OpenGL*.dll",
    "PySide6/Qt6ShaderTools*.dll",
    "PySide6/Qt6VirtualKeyboard*.dll",
    "PySide6/Qt6WebSockets*.dll",
    "PySide6/Qt6Designer*.dll",
    "PySide6/Qt6Labs*.dll",
    "PySide6/translations",
    # 3. PyMuPDF 未启用的内置版面分析 ONNX 模型（~35 MB；将来启用 pymupdf.layout 时删此行即可恢复）
    "pymupdf/layout/resources/onnx",
    # 4. Pillow AVIF 编码插件（7.5 MB，当前仅支持 png/jpg/webp/bmp）
    "PIL/_avif*.pyd",
]


def _prune_dist_internals(out_dir: Path) -> float:
    """在 dist/_internal 中安全清理冗余二进制与未用资源，返回释放的 MB 数。"""
    internal = out_dir / "_internal"
    if not internal.exists():
        return 0.0
    freed = 0
    for pattern in PRUNE_REL_GLOBS:
        for target in list(internal.glob(pattern)):
            if not target.exists():
                continue
            if target.is_dir():
                sz = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
                shutil.rmtree(target, ignore_errors=True)
            else:
                sz = target.stat().st_size
                target.unlink(missing_ok=True)
            freed += sz
            print(f"  - 瘦身移除: {target.relative_to(internal)} ({sz / 1024 / 1024:.1f} MB)")
    return freed / 1024 / 1024


def _installed_packages(names: list[str]) -> list[str]:
    ok = []
    for n in names:
        try:
            importlib.metadata.distribution(n)
            ok.append(n)
        except importlib.metadata.PackageNotFoundError:
            continue
    return ok


def _dir_size_mb(path: Path) -> float:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 1024 / 1024


def _zip_dir(src_dir: Path, zip_path: Path) -> float:
    """将整个发行目录压缩为 zip（保留顶层目录名 LocaTrans/），返回压缩包 MB 数。"""
    if zip_path.exists():
        zip_path.unlink()
    base = src_dir.parent
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(base))
    return zip_path.stat().st_size / 1024 / 1024


def main() -> None:
    with_en_zh = "--with-en-zh" in sys.argv
    with_all = "--with-all-models" in sys.argv
    make_zip = "--zip" in sys.argv

    ico = ROOT / "src" / "icons" / "app.ico"
    if not ico.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_launcher.py")], check=True)

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    SPEC_DIR.mkdir(parents=True, exist_ok=True)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--name",
        "LocaTrans",
        "--icon",
        str(ico),
        "--paths",
        str(ROOT / "src"),
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(WORK_DIR),
        "--specpath",
        str(SPEC_DIR),
        "--add-data",
        f"{ROOT / 'src' / 'icons'};icons",
        "--collect-all",
        "rapidocr_onnxruntime",
        "--collect-data",
        "pysbd",
        "--collect-binaries",
        "ctranslate2",
        "--collect-binaries",
        "onnxruntime",
        "--collect-binaries",
        "pymupdf",
        "--hidden-import",
        "PySide6.QtSvg",
        "--hidden-import",
        "sentencepiece",
        "--hidden-import",
        "docx",
        "--hidden-import",
        "openpyxl",
        "--hidden-import",
        "pptx",
        "--hidden-import",
        "pymupdf",
        "--hidden-import",
        "rapidocr_onnxruntime",
        "--hidden-import",
        "cv2",
        "--hidden-import",
        "PIL",
        "--hidden-import",
        "doc_render",
        "--hidden-import",
        "snipper",
        "--hidden-import",
        "ui",
    ]
    for pkg in _installed_packages(METADATA_CANDIDATES):
        cmd.extend(["--copy-metadata", pkg])
    for mod in EXCLUDE_MODULES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "src" / "app.py"))

    print(">>> Running PyInstaller (--onedir)...")
    subprocess.run(cmd, check=True)

    print(">>> Pruning unused runtime files in dist/_internal...")
    freed_mb = _prune_dist_internals(OUT_DIR)
    print(f"  => 仅后处理阶段额外瘦身: -{freed_mb:.1f} MB")

    # 写入干净目录结构与朋友上手说明（绝对不含个人历史/设置/缓存）
    models_out = OUT_DIR / "models"
    models_out.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "使用说明.txt").write_text(README_FOR_FRIENDS.strip() + "\n", encoding="utf-8")

    # 按参数决定是否拷贝本地权重
    src_models = ROOT / "models"
    if with_all and src_models.exists():
        for child in src_models.iterdir():
            if child.is_dir():
                dst = models_out / child.name
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(child, dst, ignore=shutil.ignore_patterns(".cache", "*.incomplete"))
                print(f"  + 已附带模型: {child.name}")
    elif with_en_zh and src_models.exists():
        for name in ("opus-mt-en-zh-ct2", "opus-mt-zh-en-ct2"):
            src = src_models / name
            if src.exists():
                dst = models_out / name
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".cache", "*.incomplete"))
                print(f"  + 已附带模型: {name}")

    size_mb = _dir_size_mb(OUT_DIR)
    print(f"\n独立发行包构建完成: {OUT_DIR}")
    print(f"总大小: {size_mb:.1f} MB")

    if make_zip:
        flavor = "full" if with_all else ("en-zh" if with_en_zh else "lite")
        zip_path = DIST_DIR / f"LocaTrans-win64-{flavor}.zip"
        print(f">>> Compressing release archive: {zip_path.name} ...")
        zip_mb = _zip_dir(OUT_DIR, zip_path)
        print(f"发行压缩包已生成: {zip_path} ({zip_mb:.1f} MB)")


if __name__ == "__main__":
    main()
