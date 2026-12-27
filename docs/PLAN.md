# ZTranslate 项目规划

> 完全离线的桌面翻译工具 · 当前版本 **M3 全部完成** · 文档更新：2026-11-29
> 个人自用 · 本地权重 · 隐私优先 · 计划开源

---

## 一、项目定位与边界

**做什么**：本地权重驱动的桌面翻译应用——流式文本翻译、多语言对、批量文件翻译、翻译历史管理。

**明确不做**（决策记录，避免范围蔓延）：
- 不训练/不微调模型（用现成开源权重）
- 不做 LLM 文学模式（已评估，用户明确搁置）
- 不做 PDF 原位排版回写（只做提取翻译）
- 不做图片文字擦除与贴回（OCR 只出译文文本）
- 不做在线 API 接入（离线是硬约束）

---

## 二、架构总览

```
<project-root>
├── src/
│   ├── engine.py          # 核心：Translator 封装（CTranslate2）
│   │                        · MODEL_CATALOG 语言对目录（marian/nllb 双模型族，同权重共享内存缓存）
│   │                        · split_overlong 分层超长文本切分（子句→空格→字符二分兜底）
│   │                        · translate_stream 流式翻译（句级切分+超长切分+自适应分块+可中断）
│   │                        · make_passthrough CJK 互斥透传判定
│   ├── formats.py         # 全格式适配器（txt/md/srt/vtt/docx/pdf/xlsx/pptx/图片OCR）
│   │                        · Unit/SourceFile 模型 + 二进制文档样式保留回写 + 统一 preview_text()
│   ├── ocr.py             # 离线图片 OCR（RapidOCR/PP-OCRv4，懒加载单例 + 阅读排序同行合并）
│   ├── history.py         # 翻译历史（SQLite, data/history.db, hash 去重, 按最新时间倒序）
│   ├── glossary.py        # 自定义术语表（data/glossary.json + TSV/CSV/TXT 导入导出 + ZTRM 安全锚点）
│   ├── settings.py        # 全局设置持久化（data/settings.json：热键/托盘/HF 镜像）
│   ├── hotkeys.py         # Windows 原生全局热键（Win32 RegisterHotKey + NativeEventFilter，零依赖）
│   ├── model_manager.py   # 模型下载与本地删除（HF 镜像 → models/，缓存全在工作区）
│   ├── theme.py           # 日间/夜间双主题（Fusion + QPalette + 全控件 QSS + 标题栏同步 + 持久化）
│   ├── icons/             # 应用图标 app.svg、复选框对勾、下拉箭头矢量 SVG（HiDPI 适配）
│   └── app.py             # PySide6 界面（导航侧边栏 + 五页面 + 系统托盘 + 全局热键 + 主题切换）
├── scripts/               # 测试与工具脚本（见第八节）
├── models/                # 权重（按语言对分文件夹）
├── data/
│   ├── history.db         # 历史库
│   ├── glossary.json      # 自定义术语表（按语言对分组）
│   └── settings.json      # 用户偏好（日间/夜间模式等）
├── translations/          # 译本集中输出（按来源文件夹分子目录）
└── ZTranslate.exe / start.bat / start-debug.bat / 桌面快捷方式
```

**翻译数据流**：
```
输入 → 分行(保留空行) → 句级切分(pysbd/CJK兜底) → 超长分层切分(split_overlong ✅) → 自适应分块
     → CTranslate2 批量翻译(动态解码上限/beam) → 复读折叠 + 中文标点规整 → 按行拼回 → 流式上屏/回写
```

---

## 三、已完成功能（M3 完整版现状）

| 模块 | 功能 | 状态 |
|---|---|---|
| 引擎 | Opus-MT en↔zh（INT8，beam=3，动态解码上限防短词幻觉/卡顿） | ✅ |
| 引擎 | NLLB-600M int8：中↔英/日/韩/法/俄/德/西 14 对（同权重共享内存缓存，瞬时切换） | ✅ |
| 引擎 | 流式输出 + 自适应块大小（~2s/块）+ 可中断 | ✅ |
| 引擎 | 句级断句（pysbd + 韩文等 CJK 兜底 + 中文右引号防拆裂） | ✅ |
| 引擎 | 超长文本分层切分 `split_overlong`（强/弱子句 → 空格 → 字符二分兜底） | ✅ |
| 引擎 | 批次异常逐段重试 + 失败段原文顶替 + `errors` 透传到状态栏与文件状态 | ✅ |
| 术语 | **自定义术语表（`glossary.json` + TSV/CSV/TXT 导入导出 + `ZTRM00` 锚点保护与防泄漏回退）** | ✅ |
| 引擎 | 全引擎复读折叠（含带空格重复）+ 中文全角标点规整（保护数字/时间/URL） | ✅ |
| 引擎 | CJK 互斥透传判定（防 `<unk>` 乱码/防中译外全军覆没） | ✅ |
| 引擎 | 下载完整性校验（`model.bin` + 无 `.incomplete`） | ✅ |
| 界面 | 导航式侧边栏：翻译 / 文件翻译 / 翻译记录 / 术语表 / ⚙ 设置 | ✅ |
| 界面 | 日间 / 夜间（暗色）双主题切换（侧边栏开关 + 标题栏联动 + `settings.json` 记忆） | ✅ |
| 界面 | 语言对下拉（16 项，含中↔英 Opus / NLLB 双引擎切换）+ `⇄` 一键互换 + 确认式下载（显示准确体积）+ 动态引擎标签 | ✅ |
| 界面 | 文件翻译页独立语言方向栏（与主翻译页双向同步，忙碌自动锁定） | ✅ |
| 界面 | 术语表管理页（多词库独立启停、新建词库带规则说明、一键载入内置词库、行内编辑、搜索筛选、TXT/TSV 导入导出，三页开关同步） | ✅ |
| 界面 | 系统托盘后台常驻 + Windows 全局热键（默认 `Alt+Shift+Q` 唤出、`Alt+Shift+T` 剪贴板快翻、`Alt+Shift+S` 截屏框选翻译，支持自动分配可用键） | ✅ |
| 界面 | ⚙ 设置页（录制自定义热键与冲突提示、自动分配可用键、截图展示方式切换、托盘关闭行为、HF 镜像、本地模型删除、退出并重启 / 彻底退出） | ✅ |
| 界面 | 文本翻译页：保留段落空行、快捷键（`Ctrl+Enter`/`Esc`）、防抖「自动翻译」开关、一键「回译核对」、字数统计、复制译文、`QSplitter`、可折叠 OCR 原图预览条与可拖拽缩放高清大图窗 | ✅ |
| 界面 | 文件翻译页：拖拽文件/文件夹队列、全链路阶段进度条（解析/翻译/保真写入/压缩字体）、双语对照、译图直览、大文件安全预览、打开文件/文件夹 | ✅ |
| 界面 | 翻译记录页：搜索、条数统计、最新时间倒序、详情双栏、回填、复制译文、删除/清空全部 | ✅ |
| 界面 | 单实例防多开（`QLocalServer` 再次启动自动唤出后台窗口）+ `ZTranslate.exe` 原生启动器 + PyInstaller 绿色独立发行包（`scripts/build_release.py`）+ 记忆上次语言对与窗口尺寸/位置 | ✅ |
| 文件 | txt / md / srt / vtt 适配器（支持 UTF-8-BOM / GB18030，保留 Markdown 行内空白） | ✅ |
| 文件 | docx（正文/表格/页眉页脚，保留字体样式与段落行内图片）/ xlsx（原位回写，跳过公式与数值）/ pptx（文本框/表格/组合形状/备注，保留字体样式） | ✅ |
| 文件 | pdf（PyMuPDF 原位保真回写 `.translated.pdf`：保留图片/线条/表格/独立数学公式 + 扫描版自动 OCR + 双语模式输出左右并排对照 PDF） | ✅ |
| OCR | **离线图片 OCR 与截图翻译（RapidOCR：全局 `Alt+Shift+S` 高 DPI 框选轻量浮窗 + 图片文件智能抹底自适应嵌字回填原格式译图 + 原文框贴图/拖图）** | ✅ |
| 历史 | SQLite + 指纹去重（同文重翻原地更新并置顶） | ✅ |
| 模型 | 确认式按需下载，缓存全在工作区；引擎含 `<unk>` 预清洗与分号二级防漏译断句 | ✅ |

**测试脚本**：`scripts/m15_smoke.py`（GUI 全链路回归，临时库隔离）、`file_test.py`、`office_pdf_test.py`、`ocr_test.py`、`snip_test.py`（高 DPI 截屏浮窗与主窗模式）、`preserve_format_test.py`（DOCX 行内图、PDF 保真/双语/复杂表格、扫描 PDF、图片渐变抹底嵌字）、`long_text_test.py`、`glossary_test.py`、`dedup_test.py`、`split_test.py`、`nllb_test.py`、`speed_probe.py`、`m0_benchmark.py`

---

## 四、刚完成 ✅ M3-2：长单元切分 + 失败兜底

**事故背景**：翻译《The-Memory-Tithe-v02.txt》时崩溃——
`No position encodings are defined for positions >= 512, but got position 597`
Marian 位置编码上限 512，某个句级单元达 597 token（pysbd 对某些标点/长对话未切开），整文件中途失败且无输出。

**方案（两层均已闭环）**：
1. **根因防御**：`Translator.split_overlong()` —— 编码后超过软/硬 token 预算（marian 软 240 / 硬 440；nllb 软 400 / 硬 900）时，按「强子句标点 → 弱子句标点 → 空格 → 字符二分」分层切分并贪心回拼，接入 `translate_stream` / `translate_batch` / `translate`。
2. **失败兜底**：`translate_stream` 增加批量 `try/except` —— 整批异常时逐段重试，仍失败的单元**以原文顶替**并记入 `errors` 列表；`TranslateWorker` / `FileWorker` 统计失败段数并在状态栏/文件列表标注「`完成（N 段失败，保留原文）`」，译本照常输出，不再出现"整体失败零输出"。

**验收结果**：
- ✅ 1200+ 词无句号单行 txt 端到端翻译无异常且正常输出译文
- ✅ 极端无标点无空格长串二分兜底无位置编码越界
- ✅ 构造单段异常场景：正常段翻译成功，失败段以原文顶替，文件照常输出，`errors` 精准记录
- ✅ 全部 6 套回归测试（`dedup` / `split` / `file` / `long_text` / `nllb` / `m15_smoke`）全部通过，且 `m15_smoke.py` 已改用临时数据库

---

## 五、路线图

| 里程碑 | 内容 | 状态 |
|---|---|---|
| M0 | 引擎验证（opus-mt-en-zh，速度/质量基准） | ✅ |
| M1 | 最小 GUI + 一键启动 | ✅ |
| M1.5~M1.12 | 流式/中断/置顶/历史/多语言对/文件翻译 | ✅ |
| M1.13 | 日间/夜间双主题 + 文件页语言方向同步 + 引擎质量与交互升级 | ✅ |
| M3-2 | 长单元切分 + 失败兜底输出 | ✅ |
| M2-1 | 自定义术语表 / 专有名词词典（JSON 持久化 + TSV/TXT 导入导出 + NMT 锚点保护） | ✅ |
| M2-2 | 系统托盘 + Windows 原生全局热键 / 剪贴板快翻 | ✅ |
| M2-3 | ⚙ 设置与本地模型管理页（热键录制/冲突检测/托盘偏好/HF 镜像/模型删除） | ✅ |
| M3-3 | docx 适配器（python-docx，段落/表格/页眉页脚/样式回写） | ✅ |
| **M3-4** | **图片 OCR（RapidOCR：图片文件队列 + 贴图/拖图 + `Ctrl+Alt+T` 截图快翻）** | ✅ |
| M3-5 | PDF 提取翻译（PyMuPDF 按阅读顺序提取 + 软换行合并 → `.translated.txt`） | ✅ |
| M3-6 | xlsx（openpyxl，保护公式）/ pptx（python-pptx，含表格与备注） | ✅ |
| 远期/开源池 | md 富文本预览、`requirements.txt`/`pyproject.toml`、`README.md`、`LICENSE`、`.gitignore`、单目录打包 | 备选（按需开启） |

---

## 六、关键技术决策记录

1. **NLLB 集成**（M1.10 / M1.13）
   - 必须用 facebook 官方分词器（第三方仓库自带的不兼容转换词表，输出 `<unk>` 洪流）
   - **不注入源语言代码**：transformers 5.x 的 `NllbTokenizer` 语言代码处理已损坏，且实测源端前置语言代码会诱发幻觉；源语言靠文字系统自识，目标语言由 `target_prefix` 锁定
   - `beam_size=4`（nllb）/ `3`（marian）+ 动态 `max_decoding_length`（兼顾速度与短词抗幻觉）；全部中文目标方向统一做复读折叠与半角→全角标点规整
   - 同模型目录的底层 CTranslate2 引擎与分词器通过 `_BACKEND_CACHE` 共享，切换 12 个 NLLB 语言对不重复占内存
   - 许可证 **CC-BY-NC：个人自用 OK，禁止商用**；开源发布需在 README 注明

2. **透传判定**（三次事故的教训，顺序敏感）
   1. 纯符号装饰行（无字母 **且** 无任何 CJK 字符）→ 透传
      —— 字母检测必须用 Unicode `isalpha()`（西里尔曾被 ASCII 正则误判为装饰线）
   2. CJK 互斥（中日韩共享汉字区段）：中文目标含假名/谚文 → 必须翻译；日文目标不含假名 → 大概率中文 → 必须翻译
   3. 目标文字占比 ≥40% → 透传
   防回归断言已固化在 `file_test.py` 头部

3. **行内分段 vs 占位符**：占位符（`⟦0⟧`）会被 NMT 破坏导致 URL 丢失，改为行内分段——行切成 raw/翻译交替序列，只翻文本段并保留前后空白，URL/代码永远原样

4. **译本输出**：默认集中到 `translations/<来源文件夹名>/`（分组+避免同名冲突），重翻=覆盖更新；可取消勾选保存到原文件旁（字幕必须与视频同目录的场景）

5. **历史去重**：`direction+source` 的 sha256 指纹做 `UNIQUE`，重复翻译原地更新并按 `created DESC, id DESC` 置顶；旧库自动迁移合并

6. **流式自适应分块**：目标 ~2s/块（块越大 CTranslate2 排序凑批越高效，实测 37→24 段/秒 的差距），兼顾 UI 刷新与停止响应

7. **双主题与 Windows 11 兼容性**（M1.13）：PySide6 在 Windows 11 深色系统下默认继承白字调色板，局部写浅色 QSS 极易出现“白字白底”。统一改用 `Fusion` 样式 + 完整 `QPalette` + 全控件显式 QSS + SVG 矢量图标 + DWM 原生标题栏深浅色同步，确保日间/夜间双模式对比度一致

8. **术语表 NMT 安全锚点**（M2-1）：实测对比纯数字/括号/字母数字占位符，短字母数字锚点 `ZTRM00` 在 Opus-MT 与 NLLB 4 个方向存活率 100% 且不诱发额外量词幻觉；拉丁词条自动加词边界防误伤、长词优先匹配、整段精确命中直接跳过模型、偶发锚点丢失自动回退无锚点重译确保零占位符泄漏

9. **零依赖 Windows 全局热键**（M2-2）：基于 `ctypes` 调用 Win32 `RegisterHotKey(hwnd=None, ...)` + PySide6 `QAbstractNativeEventFilter` 监听 `WM_HOTKEY`，无需管理员权限或全局键盘钩子（不触发杀软误报），线程级注册在最小化到托盘或切换置顶重建 HWND 后仍保持有效

---

## 七、已知问题与限制

| 问题 | 影响 | 缓解/计划 |
|---|---|---|
| NLLB-600M 偶发歧义错误（如"机→飞机"） | 译文小瑕疵 | 可在「术语表」页配置如 `机 → 书桌` 直接纠偏 |
| md 预览为纯文本 | 无富文本渲染 | 远期池 |
| 首次加载引擎 ~2.5s | 启动后首翻延迟 | 已后台加载，同权重切换已瞬时化 |
| 历史库中旧测试残留记录 | 观感 | 记录页可「清空全部」；`m15_smoke.py` 已改用临时库不再产生新脏数据 |

---

## 八、测试与运维命令

```bash
# GUI 全链路回归（离屏，临时库隔离，含透传/流式/中断/去重/导航/语言对切换）
.venv\Scripts\python.exe -I scripts\m15_smoke.py

# M3-2 专项回归（1200+词超长单行/二分兜底/异常重试原文顶替/短词防复读）
.venv\Scripts\python.exe -I scripts\long_text_test.py

# M2-1 术语表全链路测试（JSON/TSV导入导出/锚点匹配/真实翻译/GUI联动）
.venv\Scripts\python.exe -I scripts\glossary_test.py

# 离线图片 OCR 端到端（中文路径图片文件翻译 + 截图粘贴自动 OCR 翻译）
.venv\Scripts\python.exe -I scripts\ocr_test.py

# 多格式文档端到端（docx/pdf/xlsx/pptx 样式保留、公式保护、软换行合并与预览）
.venv\Scripts\python.exe -I scripts\office_pdf_test.py

# 文件翻译端到端（txt/md/srt 真实翻译 + CJK 透传防回归断言）
.venv\Scripts\python.exe -I scripts\file_test.py

# 其他：dedup_test.py / split_test.py / nllb_test.py / speed_probe.py / m0_benchmark.py

# 手动下载模型
.venv\Scripts\python.exe src\model_manager.py <HF仓库> <目标文件夹名>

# 启动应用
桌面 ZTranslate 快捷方式   或   start.bat   （调试用 start-debug.bat）
```

---

## 九、许可证

- 项目本体代码：建议 **MIT**
- NLLB 权重（`models/nllb-200-distilled-600M-ct2-int8`）：**CC-BY-NC 4.0，禁止商用**，开源发布需注明
- Opus-MT 权重：宽松（可商用）
- 引擎/依赖：CTranslate2 (MIT)、PySide6 (LGPL)、pysbd (MIT)、transformers (Apache)
