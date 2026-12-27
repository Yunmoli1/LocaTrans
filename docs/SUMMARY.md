# ZTranslate 阶段性总结与完整架构讲解

> **项目定位**：完全离线的本地神经机器翻译桌面应用（Python 3.13 + PySide6 + CTranslate2）
> **当前阶段**：M0 ～ M3 全部主线里程碑完成（2026-11-29）
> **核心理念**：本地权重 · 隐私优先 · 模块解耦 · 零在线 API 依赖

---

## 一、阶段性成果总览（从 M1.12 → 完整版）

本轮迭代从最初能跑通基础文本与 txt/md/srt 翻译的 **M1.12**，推进到了功能完整、稳定易用的桌面级本地翻译工具：

| 维度 | 迭代前（M1.12） | 当前完整版 |
|---|---|---|
| **翻译引擎与质量** | 基础句级切分；超长单句（>512 token）直接崩溃；短词偶发幻觉/复读；NLLB 12 语言对重复占内存 | 分层超长切分 `split_overlong` + 批次失败逐段重试原文兜底；`beam=3` + 动态解码上限根治短词幻觉；全引擎复读折叠 + 中文标点规整；NLLB 同权重内存共享；修复中文引号与韩文断句 |
| **术语一致性** | 无 | **自定义术语表**：`data/glossary.json` 存储 + TSV/CSV/TXT/JSON 导入导出 + 实测 100% 存活的 `ZTRM00` 安全锚点 + 防泄漏回退 |
| **支持文件格式** | `.txt` / `.md` / `.markdown` / `.srt` / `.vtt`（仅 UTF-8） | 新增 **`.docx` / `.pdf`（含扫描版自动 OCR）/ `.xlsx` / `.pptx` / `.png` / `.jpg` / `.jpeg` / `.webp` / `.bmp`**（共 14 种扩展名），兼容 GB18030，提供统一可读文本预览 |
| **图片 OCR** | 无 | 集成离线 **RapidOCR (PP-OCRv4)**：支持图片文件队列、原文框「图片 OCR」按钮 / `Ctrl+V` 贴图 / 拖图、`Alt+Shift+T` 剪贴板截图秒翻 |
| **界面与主题** | 默认系统样式（Win11 深色下白字白底）；文件页缺语言方向选择 | 完整 **日间 / 夜间（暗色）双主题**（`Fusion` + `QPalette` + 全控件显式 QSS + SVG 图标 + Win11 标题栏联动）；五页面导航；文件页语言方向双向同步；`QSplitter` 可调分栏、进度条、自动翻译开关、一键回译核对 |
| **桌面常驻体验** | `.bat` 启动易闪黑框、易多开冲突 | 20 KB 原生 **`ZTranslate.exe`** 启动器（自带 `Z` 图标、零黑框）+ `QLocalServer` 单实例防多开 + 系统托盘 + Windows 原生全局热键 + 自动分配可用键 + 退出并重启 + 记忆上次语言对与窗口尺寸位置 |
| **自动化验证** | 6 个脚本（冒烟测试会写脏真实历史库） | 新增 `long_text_test.py`、`glossary_test.py`、`office_pdf_test.py`、`ocr_test.py`，全部测试隔离临时目录不污染真实数据 |

---

## 二、整体架构与数据流

### 1. 目录与模块职责

```text
<project-root>
├── ZTranslate.exe               # 20 KB 原生 Windows GUI 启动器（自带 Z 图标、无黑框）
├── start.bat / start-debug.bat  # 兼容启动脚本（debug 版保留控制台查看日志）
├── PLAN.md / SUMMARY.md         # 路线图规划与本阶段完整讲解
├── src/
│   ├── engine.py       (30 KB)  # 翻译引擎核心（与 UI 完全解耦）
│   ├── formats.py      (21 KB)  # 14 种文件格式适配器 + 统一 preview_text()
│   ├── glossary.py     (13 KB)  # 术语表持久化、TSV/CSV/TXT 导入导出、ZTRM 锚点替换
│   ├── ocr.py           (4 KB)  # RapidOCR 离线图片识别（懒加载 + 阅读排序同行合并）
│   ├── history.py       (5 KB)  # SQLite 历史库（SHA-256 指纹去重 + 最新时间倒序）
│   ├── model_manager.py (3 KB)  # HF 镜像模型下载、完整性校验、本地权重删除
│   ├── settings.py      (2 KB)  # 全局配置增量读写（data/settings.json）
│   ├── hotkeys.py       (8 KB)  # Win32 原生全局热键 + 冲突诊断 + 可用键探测
│   ├── theme.py        (17 KB)  # 日间/夜间双主题调色板、QSS 与 DWM 标题栏同步
│   ├── icons/                   # app.svg / app.ico / check.svg / chevron-down-*.svg
│   └── app.py         (106 KB)  # PySide6 桌面端（五页面 + 托盘 + 热键 + 单实例）
├── models/                      # 本地 CTranslate2 权重与分词器（完全离线）
├── data/
│   ├── history.db               # 翻译历史 SQLite 数据库
│   ├── glossary.json            # 自定义术语表
│   └── settings.json            # 主题、热键、托盘、镜像、上次语言对与窗口尺寸位置
├── translations/                # 文件翻译默认集中输出目录（按来源目录分子文件夹）
└── scripts/                     # 回归测试、基准探测、图标与启动器构建脚本
```

### 2. 核心架构关系图

```mermaid
flowchart LR
    UI["app.py (PySide6 五页面 + 托盘 + 单实例)"] --> ENG["engine.py (CTranslate2 翻译核心)"]
    UI --> FMT["formats.py (14 种文档/字幕/图片适配)"]
    UI --> GLO["glossary.py (术语表与 ZTRM 锚点)"]
    UI --> OCR["ocr.py (RapidOCR 离线识别)"]
    UI --> HIS["history.py (SQLite 去重历史)"]
    UI --> CFG["settings.py + theme.py + hotkeys.py"]
    UI --> MM["model_manager.py (按需镜像下载/删除)"]

    FMT --> OCR
    ENG --> GLO
    ENG --> MODELS[("models/ Opus-MT & NLLB-200")]
    HIS --> DB[("data/history.db")]
    GLO --> GJ[("data/glossary.json")]
    CFG --> SJ[("data/settings.json")]
```

### 3. 文本 / 文件翻译完整流水线

```mermaid
flowchart TD
    A["输入源（文本 / 剪贴板 / 截图 / 文档文件）"] --> B["格式提取（formats.py / ocr.py）"]
    B --> C["按行切分（保留段落空行）"]
    C --> D{"make_passthrough\n已是目标语言或纯符号?"}
    D -- 是 --> P["原样透传（零耗时，防 <unk> 乱码）"]
    D -- 否 --> E["句级切分（pysbd + CJK 兜底 + 引号修复）"]
    E --> F["超长分层切分 split_overlong\n强子句 → 弱子句 → 空格 → 字符二分"]
    F --> G["自适应分块（目标 ~2s/块）"]
    G --> H["术语保护 GlossaryApplier\n整词直出 / ZTRM00 锚点锁定"]
    H --> I["CTranslate2 批量推理\n动态 max_decoding_length + beam"]
    I --> J{"批次是否异常?"}
    J -- 异常 --> K["自动逐段重试；仍失败则原文顶替并记入 errors"]
    J -- 正常 --> L["复读折叠 + 中文全角标点规整"]
    L --> M["术语锚点还原（丢失时自动无锚点重译防泄漏）"]
    K --> N["按原行序拼回 & 流式上屏 / 文档样式回写"]
    M --> N
    P --> N
```

---

## 三、十大核心模块逐一讲解

### 1. 翻译引擎层：[engine.py](file:///d:/Zcode-translation/src/engine.py)
这是整个项目最核心、且完全独立于 GUI 的资产层（未来做 CLI 或本地 HTTP 服务可直接复用）：

- **双模型族与内存共享（`_BACKEND_CACHE`）**：
  - 中↔英使用专精的 **Opus-MT (Marian)**，速度最快、中英质量最优；
  - 中↔日/韩/法/俄/德/西共 12 对共享一套 **NLLB-200-distilled-600M INT8** 权重与官方分词器。
  - `_BACKEND_CACHE` 按 `(model_name, device, compute_type, inter_threads)` 缓存底层 `ctranslate2.Translator` 与 `tokenizer`，12 个 NLLB 语言对之间切换**瞬时完成且不重复占 ~600 MB 内存**。
- **透传判定（`make_passthrough`）**：
  - 顺序严格敏感：① 无任何 Unicode 字母且无 CJK 字符（如 `------`）→ 透传；② 中日韩互斥（译向中文时含假名/谚文必须翻译；译向日文时不含假名大概率是中文必须翻译）；③ 目标文字占比 ≥ 40% → 透传。
- **句级断句 + 超长分层防御（`split_sentences` & `split_overlong`）**：
  - 优先用 `pysbd` 处理英文缩写（`Mr.`、`3 p.m.`）与引号，对 `pysbd` 不支持的韩文走 CJK 句末标点兜底，并用 `_fix_split_quotes` 修复中文右引号（`”’」』》】）`）被误切到下一句开头的问题（注意排除直引号 `"` 以防误粘英文左引号）。
  - 针对 Marian 512 / NLLB 1024 位置编码上限，设定质量软上限（240 / 400）与安全硬上限（440 / 900）；超长句按「强子句 `;；:：—` → 弱子句 `,，、)` → 空格 → 字符二分」逐级切分并贪心回拼，既防崩溃又避免碎片化损伤语序。
- **短词质量与后处理（`_translate_encoded_batch` & `_postprocess`）**：
  - 实测发现 `opus-mt-en-zh` 在 `beam=2` 时会把 `"Hello"` 错译成 `"哈哈哈哈..."`，无解码上限时 `"Rule"` 会死循环跑满 512 步卡 3 秒。调为 `beam=3` + 按输入长度动态约束 `max_decoding_length = min(cap, max(48, max_src * 4 + 24))` + 全引擎 `collapse_repeats`（支持带空格复读如 `"你好 你好 你好"`）后彻底解决。
  - 全部中文目标方向统一将半角标点规整为全角，同时用正则保护数字（`1,200`、`3.5`）、时间（`3:30`）与 URL（`https://...`）。
- **批次失败兜底（`translate_batch_safe`）**：
  - `translate_stream` 中整批抛异常时自动退回逐段重试；仍失败的单元以**原文顶替**并追加到 `errors` 列表，文件照常输出，状态栏清晰提示 `完成（N 段失败，保留原文）`。

---

### 2. 自定义术语表：[glossary.py](file:///d:/Zcode-translation/src/glossary.py)
- **为什么用 JSON 存、TSV/TXT 导**：
  - 内部统一存于 `data/glossary.json`（按语言对如 `"en>zh"` 分组，每条含 `source` / `target` / `case_sensitive` / `enabled`），结构清晰且不怕词条里含 `=`、`:`、`#` 等特殊符号；
  - 对外导入支持 `.tsv`（Tab 分隔）、`.csv`、`.txt`（`源词=译词` / `源词 -> 译词` / `源词→译词`，自动兼容 `UTF-8-BOM` 与 `GB18030`）和 `.json`，导出为 Excel 直接双击不乱码的 `UTF-8-BOM .tsv`。
- **为什么选用 `ZTRM00` 作为 NMT 安全锚点**：
  - 早期实践证明 `⟦0⟧` 会被 NMT 破坏，实测纯数字 `739100` 会诱发 `"739,100人"` / `"739,100美元"` 幻觉；而短字母数字编码 `ZTRM00` 在 Opus-MT 与 NLLB 4 个方向实测 **100% 存活且语序自然**（例如日文 `机 → 书桌` 成功把 `塔的影子在飞机上倒下来` 纠正为 `塔的影子已经落在书桌上`）。
- **匹配与防泄漏细节**：
  - 按源词长度降序匹配（`Seventh Ward` 优先于 `Ward`）；
  - 纯拉丁/数字词条自动加词边界（`(?<![A-Za-z0-9_])...(?![A-Za-z0-9_])`），防止 `Ward` 误伤 `Award`、`alene` 误伤 `aleney`；
  - 整段文本恰好等于某条术语时**直接返回译词跳过模型**；
  - 极少数边界若模型吞掉锚点，自动回退为无锚点重译，确保译文里**绝不残留 `ZTRM00`**。

---

### 3. 全格式文档适配器：[formats.py](file:///d:/Zcode-translation/src/formats.py)
全部 14 种扩展名统一抽象为 `load() → SourceFile(units) → translate_stream() → rebuild()`：

| 格式 | 解析库 | 核心保护策略 | 输出文件 |
|---|---|---|---|
| `.txt` | 标准库 | 自动识别 `UTF-8-BOM` / `GB18030`，保留空行 | `.translated.txt` |
| `.md` / `.markdown` | 正则行内分段 | 跳过 front matter / 围栏代码块 / 分隔线；行内代码 `` `...` `` 与链接 URL 保持 raw 并**保留前后空白**；表格按单元格翻 | `.translated.md` |
| `.srt` / `.vtt` | 正则 | 严格保护序号、时间轴与 `WEBVTT`/`NOTE` 头 | `.translated.srt/.vtt` |
| `.docx` | `python-docx` | 提取正文、嵌套表格（去重合并单元格）、页眉页脚；回写到首个有效 `run` **保留原字体/字号/加粗/颜色** | `.translated.docx` |
| `.xlsx` | `openpyxl` | 遍历所有工作表，**严格跳过数值与 `=` 开头的公式**；双语换行自动开启 `wrap_text` | `.translated.xlsx` |
| `.pptx` | `python-pptx` | 递归提取文本框、表格、组合形状（Group）及演讲者备注；回写保留字体样式 | `.translated.pptx` |
| `.pdf` | `pymupdf` | 按阅读顺序提块、合并连字符与软换行；**扫描版无字页自动 200 DPI 渲染回退 RapidOCR** | `.translated.txt` |
| `.png` / `.jpg` / `.jpeg` / `.webp` / `.bmp` | `ocr.py` | 字节流离线 OCR 识别并按行整理 | `.translated.txt` |

- **统一文本预览（`preview_text`）**：点击 `.docx` / `.xlsx` / `.pptx` 译本时，右侧预览窗自动提取可读文本（不再显示 ZIP 二进制乱码），同时对超长译本截断至前 20 万字符防界面卡顿。

---

### 4. 离线图片 OCR：[ocr.py](file:///d:/Zcode-translation/src/ocr.py)
- 基于 `rapidocr-onnxruntime`（内置 PP-OCRv4 权重，纯本地 CPU 推理，初始化约 0.4s、单图约 0.8s）。
- **懒加载线程安全单例**：不触发 OCR 时零启动延迟、零额外内存。
- **全内存字节流**：读取本地文件走 `Path.read_bytes()`、剪贴板 `QImage` 走内存 `QBuffer` PNG 编码，彻底避开 OpenCV 在 Windows 中文路径下读图失败的经典坑。
- **同行文本框合并**：按垂直中心距离阈值把同一水平行被拆碎的多个检测框按从左到右重新拼回自然行。

---

### 5. 翻译历史：[history.py](file:///d:/Zcode-translation/src/history.py)
- 本地 SQLite（`data/history.db`），以 `sha256(direction + "\n" + source)` 建唯一索引实现同文重翻原地 `ON CONFLICT DO UPDATE` 去重，并兼容旧库自动加列迁移。
- 查询按 `ORDER BY created DESC, id DESC` 排序，重翻的旧条目会立刻重新顶到最上面；支持搜索、回填、复制与一键清空全部。

---

### 6. 双主题引擎：[theme.py](file:///d:/Zcode-translation/src/theme.py)
- **解决的核心坑**：Windows 11 深色模式下，PySide6 原生 `windows11` 样式会继承白色文字调色板，局部浅色 QSS 会导致下拉框、复选框、列表项“白字白底”。
- **根治方案**：强制使用跨主题一致的 `Fusion` 样式 + 完整 `QPalette`（含 `PlaceholderText` 与 `Disabled` 态）+ 全控件显式前后景色 QSS + 矢量 SVG 图标（[check.svg](file:///d:/Zcode-translation/src/icons/check.svg)、`chevron-down-*.svg`）+ Win32 `DwmSetWindowAttribute` 同步原生标题栏深浅色。
- 首次启动自动跟随 Windows 系统深/浅色，手动点击侧边栏左下角 **`☀ 日间 | 🌙 夜间`** 即时切换并持久化到 `data/settings.json`。

---

### 7. Windows 原生全局热键：[hotkeys.py](file:///d:/Zcode-translation/src/hotkeys.py)
- 直接用 `ctypes` 调用 `user32.RegisterHotKey(None, id, mods | MOD_NOREPEAT, vk)` + PySide6 `QAbstractNativeEventFilter` 监听 `WM_HOTKEY`，**零第三方依赖、无需管理员权限、不挂键盘钩子（不触发杀软误报）**。
- 线程级注册（`hwnd=None`），隐藏到托盘或切换置顶重建窗口句柄时依然稳定有效。
- 冲突诊断：排除当前进程与 `.venv` 父跳板 PID 检测多开实例；针对 Windows 内核不公开占用进程名的限制，提供 **`is_available` / `find_available` 一键自动分配空闲组合键**。

---

### 8. 设置持久化 & 模型管理：[settings.py](file:///d:/Zcode-translation/src/settings.py)、[model_manager.py](file:///d:/Zcode-translation/src/model_manager.py)
- `settings.py` 以增量合并方式读写 `data/settings.json`（共存管理 `theme`、热键、托盘行为、HF 镜像、`last_pair`、`auto_translate`、`window_size`/`window_pos`）。
- `model_manager.py` 固定将缓存放在 `.hf-cache/`、权重放在 `models/`，支持实时镜像切换、下载完整性检查与删除未在使用的本地模型释放磁盘空间（同步清理 `_BACKEND_CACHE` 内存缓存）。

---

### 9. 桌面端主界面与原生启动器：[app.py](file:///d:/Zcode-translation/src/app.py)、[ZTranslate.exe](file:///d:/Zcode-translation/ZTranslate.exe)
- **五页面导航**：`翻译` / `文件翻译` / `翻译记录` / `术语表` / `⚙ 设置`，主翻译页与文件翻译页的语言方向和术语表开关全部双向联动。
- **单实例防多开**：启动时通过 `QLocalSocket` 探测 `ZTranslate_SingleInstance_v1`，若已有实例在托盘运行则发送 `SHOW` 立即唤出已有窗口并退出新进程。
- **原生启动器（[build_launcher.py](file:///d:/Zcode-translation/scripts/build_launcher.py)）**：利用 Windows 内置 .NET `csc.exe` 编译 20 KB 的 `ZTranslate.exe`，嵌入多分辨率 [app.ico](file:///d:/Zcode-translation/src/icons/app.ico)，配合进程级 `SetCurrentProcessExplicitAppUserModelID`，彻底消除 `.bat` 黑框闪现与任务栏图标分裂；同时保留直接跑工作区源码的开发便利性。
- **退出并重启**：设置页与托盘右键均提供「退出并重启」，自动保存窗口状态、释放热键与单实例监听口后再拉起 `ZTranslate.exe`。

---

## 四、日常使用速查

### 启动方式
- **推荐**：直接双击根目录 [ZTranslate.exe](file:///d:/Zcode-translation/ZTranslate.exe)（或运行 `powershell -ExecutionPolicy Bypass -File scripts\make_shortcut.ps1` 生成带 `Z` 图标的桌面快捷方式）。
- **调试排查**：运行 [start-debug.bat](file:///d:/Zcode-translation/start-debug.bat) 保留控制台输出。

### 快捷键一览
| 快捷键 | 生效范围 | 功能 |
|---|---|---|
| `Ctrl + Enter` | 翻译页 | 开始翻译 |
| `Esc` | 翻译页 / 文件页 | 停止当前翻译任务 |
| `Ctrl + V`（原文框内） | 翻译页 | 粘贴文本；若剪贴板是截图则**自动 OCR 并翻译** |
| `Alt + Shift + Q`（可改） | **全局任意软件** | 唤出 / 隐藏 ZTranslate 主窗口 |
| `Alt + Shift + T`（可改） | **全局任意软件** | **剪贴板快翻**（文字直接翻，截图自动 OCR 后翻） |

### 术语表导入格式示例（`.tsv` / `.txt` / `.csv`）
```text
# 支持 # 或 // 注释；以下三种分隔符均可直接导入
Isaure	伊索尔
Seventh Ward = 第七区
Memory Tithe -> 记忆什一税
```

---

## 五、测试与回归命令速查

全部自动化测试均使用临时目录隔离（不污染真实的 `data/history.db`、`data/glossary.json`、`data/settings.json`）：

```powershell
# 1. GUI 全链路离屏冒烟测试（流式/透传/去重/中断/置顶/导航/语言切换）
.venv\Scripts\python.exe -I scripts\m15_smoke.py

# 2. M3-2 超长单行切分 + 批次异常逐段重试原文顶替 + 短词防复读
.venv\Scripts\python.exe -I scripts\long_text_test.py

# 3. M2-1 术语表全链路（JSON/TSV导入导出/匹配规则/真实翻译/GUI同步）
.venv\Scripts\python.exe -I scripts\glossary_test.py

# 4. 多格式文档端到端（docx / pdf / xlsx / pptx 样式与公式保护）
.venv\Scripts\python.exe -I scripts\office_pdf_test.py

# 5. 离线图片 OCR 端到端（中文路径图片 + 截图粘贴自动翻译）
.venv\Scripts\python.exe -I scripts\ocr_test.py

# 6. 基础文本/字幕/Markdown 端到端 + CJK 互斥透传回归锁
.venv\Scripts\python.exe -I scripts\file_test.py

# 7. 全局截屏框选浮窗 + 主窗双模式端到端
.venv\Scripts\python.exe -I scripts\snip_test.py

# 8. 原格式保真回写专项验收（DOCX 行内图 / PDF 表格与独立公式 / 扫描 PDF / 图片渐变嵌字）
.venv\Scripts\python.exe -I scripts\preserve_format_test.py

# 9. 其他专项：dedup_test.py / split_test.py / nllb_test.py / speed_probe.py / m0_benchmark.py
# 10. 重新生成图标与开发启动器 / 构建绿色独立发行包（含中↔英权重，开箱即用）：
.venv\Scripts\python.exe scripts\build_launcher.py
.venv\Scripts\python.exe scripts\build_release.py --with-en-zh
```

---

## 六、2026-11-30 进阶迭代补充（v1.0 完整同步）

在 M0–M3 基础之上，本轮又补齐了 6 项高价值桌面与文档工程能力（零新增重型依赖）：

1. **中↔英双引擎自由切换**（[engine.py](file:///d:/Zcode-translation/src/engine.py)）：在原有极速 Opus-MT 基础上暴露 NLLB-200 中↔英选项，并共享同一套 `en>zh`/`zh>en` 术语词库。
2. **OCR 原图预览与高清大图交互查看器**（[app.py](file:///d:/Zcode-translation/src/app.py)）：支持「收起 / 展开」折叠态与独立「关闭」按钮；大图弹窗支持鼠标左键上下左右拖拽平移、以鼠标为中心的滚轮缩放、双击切换与「适应宽度」长图模式。
3. **全局高 DPI 屏幕框选截图翻译**（[snipper.py](file:///d:/Zcode-translation/src/snipper.py)）：默认全局快捷键 `Alt+Shift+S`，兼容 125%–200% Windows 缩放精确物理像素裁剪；默认在选区旁弹出轻量浮窗（支持展开原文、复制、钉住、重截、一键送主窗），也可在设置页切换为直接唤醒主窗翻译。
4. **全格式原位保真回写 & 左右双语对照 PDF**（[doc_render.py](file:///d:/Zcode-translation/src/doc_render.py)、[formats.py](file:///d:/Zcode-translation/src/formats.py)）：
   - **PDF**：无痕移除文字层（`fill=False` + 保留图片与矢量线条）、字体子集化控体积、双层表格与 LaTeX 上下标/独立数学公式保护、扫描版自动 OCR 回填；双语模式输出左原右译并排对照 PDF；文件翻译队列全程实时回报「解析 → 翻译 → 逐页回写 → 拼页 → 压缩字体」阶段进度。
   - **图片**：纯色边缘中位数填充 + 渐变背景 OpenCV `TELEA` 修复 + 二分自适应字号嵌字，输出原格式译图（双语模式输出并排对比图）。
   - **DOCX**：写回段落译文时严格跳过并保护行内图片/图形 XML 节点。
5. **多词库管理与内置领域词库**（[glossary.py](file:///d:/Zcode-translation/src/glossary.py)）：升级为 v2 多词库架构（自动兼容旧数据），每本词库独立启停；内置 4 套精选词库（AI 与深度学习论文 / 软件开发 / 通用学术写作 / 中→英 AI 术语）一键载入；新建词库弹窗内置完整格式规则说明，支持 `.txt`（`源词 = 译词`）与 `.tsv` 双格式导出。
6. **翻译引擎鲁棒性再加固**（[engine.py](file:///d:/Zcode-translation/src/engine.py)）：新增 PDF 连字/根号/私用区字符预清洗与 `skip_special_tokens=True` 彻底消除 `<unk>`；新增分号二级断句（保护 HTML 实体），显著缓解 70M Opus-MT 在长复合句上的提前结束漏译问题。

---

## 七、后续可选扩展与开源准备清单

目前自用功能已经相当齐备，未来如果想继续打磨或准备开源发布，可按需挑着做：

- **功能向备选**
  - 外语互译扩展（利用本地已有的 NLLB 权重零体积增加 `日↔英`、`韩↔英`、`欧语↔英`）。
  - ⚙ 设置页增加「速度 / 质量档位（`beam_size`）」与 CPU 线程数调节。
  - Markdown 译本富文本预览（`QTextBrowser`）。
- **开源发布前清单**
  - 补齐 `requirements.txt` / `pyproject.toml`（冻结依赖版本）、`.gitignore`（排除 `.venv/`、`models/`、`.hf-cache/`、`data/`、`translations/`）。
  - 编写 `README.md`（功能截图、安装步骤、模型体积与来源说明）与 `LICENSE`（代码 MIT，明确标注 NLLB-200 权重为 **CC-BY-NC 4.0 禁止商用**）。
  - 如需分发给无 Python 环境的电脑，可再用 PyInstaller 打包独立发布版（与目前的轻量开发启动器 `ZTranslate.exe` 互不冲突）。
