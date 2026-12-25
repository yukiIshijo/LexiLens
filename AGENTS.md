# AGENTS.md — LexiLens 开发约定

本文件供在此项目目录工作的 AI 编程代理（OpenCode、DeepSeek Harness 等）阅读。默认用中文与用户交流；先读本文件，再按任务阅读 `README.md`、相关源码和测试。

## 项目概览

- 项目：**译镜 LexiLens**，当前版本见 `lexilens/__init__.py` 的 `__version__`（目前为 `1.5.0`）。
- 会话交接与最近一轮改动摘要见根目录 `SESSION_ARCHIVE.md`；继续开发前先读该文件可快速恢复上下文。
- 类型：本地优先的 Windows 桌面翻译工具，Python 3.10+、PySide6。界面和用户提示以中文为主。
- 两个程序共用 `lexilens/service.py` 的 `TranslationService`：
  - **翻译工作台**：`lexilens/translator_app.py` / `translator_window.py`。
  - **实时选区翻译**：`lexilens/ocr_app.py` / `ocr_window.py`，由 `app_launcher.py` 生成的两个 EXE 启动。
- 产品功能、用户操作、数据目录、已有限制以 `README.md` 为准；代码与 README 不一致时，以可运行行为和测试为准，并在交付说明里指出差异。

## 常用命令（PowerShell，项目根目录）

项目已有 `.venv`，优先使用它，不要随意重建或升级环境。

```powershell
# 运行全部测试（当前基线 76 项全部通过，见 SESSION_ARCHIVE.md）
.\.venv\Scripts\python.exe -m pytest -q

# 只跑相关测试
.\.venv\Scripts\python.exe -m pytest -q tests\test_live_pages.py

# 从源码启动（会打开桌面 GUI）
.\start_translator.cmd
.\start_ocr.cmd
.\start_all.cmd

# DeepSeek 联调用的本地模拟服务，不消耗真实额度
.\.venv\Scripts\python.exe tools\mock_deepseek_server.py --port 8765

# 仅在需要验证打包或用户明确要求重新打包时运行
.\.venv\Scripts\python.exe tools\build_portable.py
```

- 临时缺少依赖时先说明原因，再按 `requirements-dev.txt` 安装；不要把开发依赖加进 `requirements.txt`。
- `tests/conftest.py` 默认使用 Qt 的 `offscreen` 平台。GUI 自动测试优先走 pytest；除非用户要求，不要直接操作其桌面或启动真实翻译窗口。
- 打包产物在 `dist\LexiLens-<version>\` 和 `dist\LexiLens-Portable-<version>.zip`；只有打包相关任务或用户明确要求时才重新构建。

## 代码地图

- `lexilens/service.py`：两个程序共用的翻译门面，统一处理翻译模式与回退。
- `lexilens/modes.py`：模式键与中文名称的唯一来源（`smart` 智能、`neural` 本地神经、`deepseek`、`local`/`dictionary` 本地词典）。
- `lexilens/deepseek.py`：DeepSeek / OpenAI 兼容 HTTP 客户端。
- `lexilens/neural_engine.py`：OPUS-MT / CTranslate2 本地神经翻译；英→中，日语经英语两阶段。
- `lexilens/local_engine.py`：本地词典查词、词形/活用还原、逐词对照。
- `lexilens/config.py`、`security.py`、`paths.py`、`history.py`、`dictionaries.py`、`languages.py`、`textnorm.py`：设置、DPAPI、路径、历史、词典和语言处理。
- `lexilens/translator_window.py`、`ocr_window.py`：两个主窗口。
- `lexilens/region_frame.py`、`floating_ball.py`：实时选区半透明边框、左上角 0 基编号角标、边框外取消键，以及可吸附屏幕边缘的半透明悬浮球（菜单复用主窗口原功能）。
- `lexilens/ui/`：主题、控件与自定义对话框。`lexilens/ocr_engine.py`：RapidOCR 懒加载。
- `resources/`：运行资源（内置词典、`mt` 模型、图标、许可、版本信息）；`tests/`：自动化测试；`tools/`：数据/图标/模型/打包工具；`screenshots/`：README 截图。
- `app_launcher.py`：PyInstaller 单入口，根据 EXE 名称或 `ocr` 参数选择翻译器或 OCR 程序。

## 不能破坏的行为约定

- **本地优先**：本地词典、OCR、本地神经翻译不能新增联网依赖或后台自动调用 DeepSeek。只有显式 `deepseek` 模式或 `smart` 模式且已配置 Key 时才可联网。
- **模式语义不可悄悄改变**：
  - `smart`：有 Key 优先 DeepSeek；没有 Key 用本地神经；DeepSeek 调用失败时回退本地神经并记录说明；本地神经不支持时可回退本地词典。
  - `deepseek`：显式在线模式，失败不能静默回退成其他引擎。
  - `neural`：只走本地神经，不调用 DeepSeek。
- **密钥安全**：真实 Key 只能通过界面输入或 `DEEPSEEK_API_KEY` 环境变量提供；界面保存时用 Windows DPAPI 加密。不要把真实 Key、解密结果或 Authorization 头写进日志、测试、文档或提交内容；README 示例和测试只能用假 Key。
- **用户数据隔离**：正式数据目录在 `%LOCALAPPDATA%\LexiLens`（路径模块包含回退逻辑）。测试必须使用 pytest 的 `app_home`、`tmp_path` 或 `LEXILENS_HOME`，不要读写用户真实配置、历史、词典或截图。不要因为调试擅自清空用户数据。
- **实时选区语义**：一个 OCR 主窗口管理多个页面；每页有独立监听、字幕窗、识别/翻译结果和历史。删除页面后，剩余页面及字幕、框架、主窗口页签要同步重排；后台页面不能因切换页签而停止；截图录屏保护默认开启，是产品功能，不要当成 bug 移除。
- **Windows 细节**：保留高 DPI 物理像素裁剪、多显示器定位、字幕避让、鼠标穿透、窗口捕获保护等既有行为；修改相关 UI 时优先补充状态级或离屏 Qt 测试，不要只靠肉眼判断。

## 修改与交付

1. 先读任务相关的源码、测试和 README 对应段落；不要凭模块名猜测结构。
2. 保持改动最小且聚焦，不顺手重写无关模块、调整全局格式或替换既有依赖。
3. 修 bug 或加功能时补对应回归测试；改完先跑相关测试，再跑全量 `.\.venv\Scripts\python.exe -m pytest -q`。
4. 用户可见行为、启动方式、依赖、数据格式或许可发生变化时，同步更新 `README.md`、`requirements*.txt` 或 `THIRD_PARTY_NOTICES.md`。
5. 涉及版本号/发布时检查 `lexilens/__init__.py`、`resources/version_info.txt` 和 README；打包脚本从 `__version__` 读取版本。
6. 交付时说明改了什么、验证了什么、哪些没有验证；不要把“测试通过”写成没有实际运行过的结论。

## 不要提交或直接修改的生成物

- `.venv/`、`.cache/`、`.pytest_cache/`、`__pycache__/`、`*.py[cod]`、`.test-home*/`、`.demo-*/`
- `build/`、`dist/`、`*.spec`（包括 `build/pyinstaller/` 与 `build/portable_build.log`）
- 不要手动编辑 `dist/` 中的 EXE、ZIP 或便携目录；修改源码后需要重新打包时用 `tools/build_portable.py`。
- 模型权重（`resources/mt/`）、内置词典成品、图标等二进制资源不要随手替换；确需更新时先确认任务范围，并优先使用 `tools/` 下对应的生成脚本，同时说明来源与许可影响。
