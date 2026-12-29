# LocaTrans

**完全离线、免费无 API 账单、数据不出本机的 Windows 翻译与文档/图片 OCR 工具。**

无需 GPU、无需配置大模型、无需安装 Python（提供独立绿色版），打开即用，纯 CPU 本地推理，支持**双语对照 PDF、图片智能抹底嵌字、全屏框选悬浮 OCR 翻译、多词库术语锁词**。

<!-- 效果演示图就绪后，将图片放入 docs/assets/ 并取消下方注释即可在首页展示：
## 效果一览

### 1. 学术论文 PDF 左右双语对照（图片 / 表格 / 独立公式不乱）
![PDF 双语对照效果](docs/assets/demo-pdf-bilingual.png)

### 2. 图片智能抹底 & 自适应嵌字回填
![图片抹底嵌字前后对比](docs/assets/demo-image-inpaint.png)

### 3. `Alt+Shift+S` 全屏框选 OCR 轻量浮窗（截完自动写入剪贴板）
![全局框选悬浮翻译演示](docs/assets/demo-snip-popup.gif)
-->

---

## 核心特性

- **100% 本地离线，隐私零外泄**
  - 基于 CTranslate2（int8 量化）与纯 `sentencepiece` 分词直调，零 `PyTorch` / `transformers` 运行依赖，无任何云端调用。
  - 所有翻译历史（SQLite）、自定义词库与偏好设置均保存在本地 `data/` 目录，删目录即彻底卸载。
- **全格式文档原样保真翻译**
  - 支持 `.txt` / `.md` / `.srt` / `.vtt` / `.docx` / `.xlsx` / `.pptx` / `.pdf` / `.png` / `.jpg` / `.jpeg` / `.webp` / `.bmp` 共 14 种格式，支持批量拖入文件或整个文件夹。
  - **PDF 保真**：基于无底色矢量擦除与字体子集嵌入，保留原图、彩色底块、表格与独立数学公式；勾选「双语对照」自动生成**左右并排对照 PDF**（并保留原始目录书签）；扫描版纯图 PDF 自动切换离线 OCR 定位回填。
  - **图片保真**：自动识别纯色底与渐变复杂底，采用 OpenCV `INPAINT_TELEA` 智能抹底修复并二分自适应字号嵌字回填，双语模式输出并排对比图。
  - **Office 保真**：Word 保护行内嵌入式图片不被误删；Excel 跳过公式与纯数值；PPT 保留文本框、表格与演讲者备注样式。
- **全局快捷键 & 选区旁轻量浮窗**
  - `Alt+Shift+S`：全屏高 DPI 精确框选任意屏幕区域 → 离线 RapidOCR → 选区旁弹出轻量浮窗（复制译文 / 复制原图 / 展开原文核验 / 钉住置顶 / 重截 / 一键送入主窗编辑），且截图自动放入系统剪贴板（可在设置页开关）。
  - `Alt+Shift+Q`：任意软件中一键唤出 / 隐藏主窗口。
  - `Alt+Shift+T`：一键翻译剪贴板中的文字或截图。
  - 托盘常驻、热键冲突检测与「自动分配可用键」。
- **多语言引擎与自动语种切换**
  - 中↔英默认使用极速 **Opus-MT**（秒级响应），并支持一键切换高质量 **NLLB-200**。
  - 内置中↔英 / 日 / 韩 / 法 / 俄 / 德 / 西共 16 个方向配置，模型按需通过国内镜像（默认 `hf-mirror.com`，可在设置中修改）下载一次，永久离线使用。
  - **自动识别语种并切换引擎**（默认开启，可一键开关）：文本翻译、剪贴板快翻、截图浮窗与批量文件翻译均支持微秒级本地识别源文语种并自动切到本机已下载的对应引擎，无需频繁手动换方向。
- **多词库术语表与内置领域词库**
  - 同一语言对下可建立多本独立词库并单独启停（如论文 / 代码 / 小说场景自由切换）。
  - 内置 4 套精选领域词库（AI 论文、软件开发、学术写作、中→英 AI 术语），支持记事本友好的 `.txt`（`源词 = 译词`）以及 `.tsv` / `.csv` / `.json` 导入导出。
  - 采用占位符锚点注入机制，强锁专有名词译文，异常丢失时自动安全回退不泄漏占位符。

---

## 关于翻译质量与能力边界

**请提前了解**：本工具的翻译质量上限**主要取决于所选的本地轻量开源翻译模型**（Opus-MT / NLLB-200）。

- 为了做到**无需显卡、纯 CPU 秒级响应、低内存占用且完全离线**，LocaTrans 采用的是轻量级神经机器翻译模型（NMT），而非云端百亿/千亿参数的大语言模型（LLM）。
- 因此在缺乏上下文的“盲翻”、高度口语化/文学润色、或复杂长难句推理场景下，机翻结果有时会显得生硬甚至出现语义偏差，这是小参数本地 NMT 模型本身的固有局限，很难仅靠后处理完全消除。
- **本工具更适合**：日常外文阅读、论文/技术文档辅助理解、PDF 与图片原格式保真翻译、批量字幕处理，以及不便上传云端的隐私文档。

**提升实测译文质量的实用建议：**
1. **长难句优先切 NLLB-200**：中↔英方向下，若感觉默认的极速 Opus-MT 漏译或译文偏直白，可一键切换为 `NLLB-200`（完整度与语义准确度明显更高）。
2. **专词善用术语表**：论文缩写、专业术语、人名/地名可开启内置词库或自建 `.txt` 词库强锁译词。
3. **重要文档优先「双语对照」**：读论文或看图时勾选「双语对照」生成左右并排对照 PDF / 对比图，一眼核对原文，既省时间又能避免被个别机翻偏差误导。

---

## 快速开始

### 方式一：下载绿色独立版（推荐普通用户，无需 Python）

前往本仓库右侧 **Releases** 页面下载对应压缩包，解压后双击 `LocaTrans.exe` 即可使用：

| 发行版本 | 压缩包体积 | 说明 |
| :--- | :---: | :--- |
| **`LocaTrans-win64-lite.zip`**（推荐） | ~162 MB | 轻量主程序包，不含翻译模型权重；打开后按提示一键从国内镜像按需下载所需语言对。 |
| **`LocaTrans-win64-en-zh.zip`** | ~439 MB | 内置中↔英 Opus-MT 极速模型，解压即可彻底断网开箱使用。 |

### 方式二：从源码运行（开发者）

环境要求：Windows 10 / 11，Python 3.11 ~ 3.13。

```powershell
git clone https://github.com/Yunmoli1/LocaTrans.git
cd LocaTrans

python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt

# 启动桌面端
.venv\Scripts\python.exe src\app.py
```

---

## 常用快捷键

| 快捷键 | 作用域 | 功能 |
| :--- | :---: | :--- |
| `Ctrl + Enter` | 主窗口 | 开始翻译 |
| `Esc` | 主窗口 / 浮窗 | 停止当前翻译 / 关闭截图浮窗 |
| `Ctrl + V` | 原文框内 | 粘贴文字；若剪贴板为图片则自动触发离线 OCR 并翻译 |
| `Alt + Shift + S` | 全局 | 屏幕框选离线 OCR 截图翻译（截完默认同步放入剪贴板） |
| `Alt + Shift + Q` | 全局 | 一键唤出 / 隐藏 LocaTrans 主窗口 |
| `Alt + Shift + T` | 全局 | 剪贴板快翻（文字或截图） |

> 所有全局热键及截图展示方式（轻量浮窗 / 主窗口）均可在左侧 **「设置」** 页自定义。

---

## 自行打包绿色版

安装打包依赖后，一键构建已自动瘦身的绿色独立目录（并可选直接压出 `.zip`）：

```powershell
.venv\Scripts\pip.exe install -r requirements-dev.txt

# 1. 构建轻量主程序包（不含翻译权重）并压出 dist/LocaTrans-win64-lite.zip
.venv\Scripts\python.exe scripts\build_release.py --zip

# 2. 构建附带中↔英 Opus-MT 权重的开箱版并压出 dist/LocaTrans-win64-en-zh.zip
.venv\Scripts\python.exe scripts\build_release.py --with-en-zh --zip

# 3. 快速自检独立可执行文件
.\dist\LocaTrans\LocaTrans.exe --selftest
```

---

## 项目结构

```text
LocaTrans/
├── src/
│   ├── app.py              # 主窗口与单实例入口
│   ├── ui/                 # 按页面与职责拆分的界面子模块
│   │   ├── file_page.py    # 文件队列与译本预览页
│   │   ├── glossary_page.py# 多词库术语管理页与新建词库弹窗
│   │   ├── history_page.py # 翻译历史检索与双栏对照页
│   │   ├── settings_page.py# 全局热键、镜像源与本地模型管理页
│   │   ├── widgets.py      # 图片预览条、拖拽缩放看图器、粘贴原文框
│   │   ├── workers.py      # 后台流式翻译 / OCR / 文件 / 下载线程
│   │   └── helpers.py      # 通用 UI 辅助函数
│   ├── engine.py           # CTranslate2 + 纯 SentencePiece 翻译引擎与智能断句
│   ├── doc_render.py       # PDF 原位保真 / 双语并排重绘与图片智能抹底嵌字
│   ├── formats.py          # 14 种文档/字幕/图片统一解析与回写管线
│   ├── ocr.py              # RapidOCR 离线识别与多栏分块封装
│   ├── snipper.py          # 全屏高 DPI 框选遮罩与选区旁轻量浮窗
│   ├── glossary.py         # v2 多词库持久化、内置词库与锚点锁词引擎
│   ├── history.py          # SQLite 本地历史记录存储
│   ├── hotkeys.py          # Windows 全局热键注册与冲突探测
│   ├── model_manager.py    # 镜像下载与断点续传管理
│   ├── settings.py         # 本地配置持久化
│   ├── theme.py            # 日间 / 夜间双主题与原生标题栏适配
│   ├── paths.py            # 开发态与冻结打包态统一路径解析
│   └── icons/              # SVG / ICO 图标资源
├── scripts/                # 自动化测试套件与独立发行打包脚本
├── docs/                   # 设计规划、里程碑总结与演示图素材目录
├── requirements.txt        # 精简运行时依赖
├── requirements-dev.txt    # 开发与打包依赖
└── LICENSE                 # MIT License
```

---

## 致谢与第三方开源许可声明

LocaTrans 本身源码采用 **[MIT License](LICENSE)** 开源。本项目得以实现离不开以下优秀的开源项目与公开模型，下载或分发对应模型权重时请遵守其各自的许可协议：

| 组件 / 模型 | 用途 | 许可证 |
| :--- | :--- | :--- |
| [CTranslate2](https://github.com/OpenNMT/CTranslate2) | 高性能 C++ CPU 神经机器翻译推理引擎 | MIT |
| [PySide6 (Qt for Python)](https://doc.qt.io/qtforpython-6/) | 跨平台桌面 GUI 框架（动态链接） | LGPLv3 |
| [RapidOCR / PP-OCRv4](https://github.com/RapidAI/RapidOCR) | 轻量级离线中英文 OCR 引擎 | Apache-2.0 |
| [PyMuPDF (fitz)](https://github.com/pymupdf/PyMuPDF) | PDF 解析、矢量擦除与字体子集重绘 | AGPL-3.0 / Commercial |
| [SentencePiece](https://github.com/google/sentencepiece) | 子词分词器运行时 | Apache-2.0 |
| [OpenCV](https://opencv.org/) | 图像抹底修复（`INPAINT_TELEA`）与预处理 | Apache-2.0 |
| [Helsinki-NLP Opus-MT](https://github.com/Helsinki-NLP/Opus-MT) | 中↔英轻量极速翻译模型权重（运行时按需下载） | **CC-BY-4.0** |
| [Meta NLLB-200](https://github.com/facebookresearch/fairseq/tree/nllb) | 多语言神经机器翻译模型权重（运行时按需下载） | **CC-BY-NC-4.0（仅供非商业使用）** |

> **说明**：本仓库不包含任何模型权重二进制文件。软件运行时按用户操作按需从上游镜像下载模型，其中 **NLLB-200** 模型权重采用 **CC-BY-NC-4.0** 协议，**仅限个人学习、科研及非商业用途**。
