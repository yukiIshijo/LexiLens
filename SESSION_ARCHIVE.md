# LexiLens 会话归档与交接说明

> 归档日期：2026-12-25（Asia/Shanghai）  
> 目的：下次继续开发时先读本文件 + `AGENTS.md` + `README.md` 即可快速恢复上下文，不必重新翻看聊天记录。

## 1. 当前项目状态

- 项目：译镜 LexiLens（Windows 桌面本地优先翻译 + 实时选区 OCR）
- 当前版本：`1.5.0`（`lexilens/__init__.py`、`resources/version_info.txt`）
- 分支：`main`
- GitHub 远程：`https://github.com/yukiIshijo/LexiLens.git`
- 提交身份：`yukiIshijo <159560810+yukiIshijo@users.noreply.github.com>`（仓库级配置）
- Git/环境注意事项：
  - Git 位于 `C:\Program Files\Git\cmd\git.exe`，新 PowerShell 会话如找不到 `git`，先刷新 PATH：
    ```powershell
    $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
    ```
  - 仓库 local config 设置了 `http.proxy=http://127.0.0.1:7897`、`http.postBuffer=524288000`、`http.version=HTTP/1.1`
  - **代理注意**：`127.0.0.1:7897` 可能未运行；若 `git push` 报 `Failed to connect to github.com ... over proxy`，可直接绕过代理推送：
    ```powershell
    git -c http.proxy= push origin main
    ```
  - 凭据由 Windows Credential Manager（`credential.helper=manager`）保存，GitHub 账号为 `yukiIshijo`；无 `gh` CLI
  - 之前已推送到 `origin/main` 的提交：
    - `cca6eb2` chore: 初始化仓库（1.4.0 基线）
    - `3578a60` feat: 发布 LexiLens 1.5.0
    - `6f8642a` docs: 更新 1.5.0 便携版说明
  - 本次归档提交包含：半透明选区边框 / 悬浮球 / 0 基编号 / 会话归档（`git log -1` 查看当前 HEAD）

## 2. 已完成的主要功能（相对 1.4.0）

### 翻译
- `lexilens/neural_engine.py`
  - 日语→中文优先直译模型 `guxiangzhuier/opus-mt-ja-zh-ct2-int8`（资源在 `resources/mt/ja-zh/`，约 80 MB，MIT/Apache-2.0 上游）
  - 直译结果出现异常（纯日文译文中夹杂英文词、短句双字词重复 ≥3 次）或直译模型缺失时，回退 `ja-en → en-zh` 两阶段
  - 多句批量推理、中文标点与空格清理
  - 模型调研表见 README「翻译模型调研与本地选型」
- 新增工具：`tools/download_ct2_ja_zh.py`；许可说明：`resources/licenses/OPUS-MT-JA-ZH-NOTICE.txt`
- DeepSeek 客户端与本地词典引擎未大改

### OCR 结果整理
- `lexilens/ocr_engine.py` 的 `merge_ocr_lines()`
  - 同视觉行多检测框按 y 抖动容忍归组、按 x 排序合并；英文补空格、中日文不连空格
  - 软换行续行重组（英文看小写开头/逗号/连字符/未完句词；中日文直接连接）
  - 句末标点、列表/编号项、明显段落间距保留换行
  - `OcrResult.lines` 现在是整理后的逻辑行

### 界面（1.5.0 最终形态）
- 两个主窗口均为**单行菜单栏**（第二行工具栏已移除）
- OCR 左侧栏：恢复 1.4.0 设计，仅去掉「截图录屏保护」与底部「实时监听」之间部分（最近取词列表、打开翻译器按钮）
  - 左侧栏包含：实时选区翻译按钮、快捷键提示、多框翻译/单次截屏、打开图片、识别语言、自动翻译开关、截图录屏保护开关
- 最近取词：独立对话框（`lexilens/ui/recent_lookups.py`），入口「视图 → 最近取词…」/`Ctrl+H`
- 字幕字体：独立对话框，入口「设置 → 字幕字体…」；字号增减也在设置菜单；外观栏恢复单行（背景色/不透明度/选区框颜色）
- 字幕窗：拖拽边缘/四角缩放（最小 300×104）、字体型号/字号/颜色配置（`subtitle_font_size`、`subtitle_font_color`、`subtitle_font_family`）
- 选区边框（`lexilens/region_frame.py`）
  - 边框视觉层与把手改为半透明分层窗口（`WA_TranslucentBackground`），`setMask` 仍保留边框带 + 编号徽标，框内点击穿透
  - `PAD = 20`；编号徽标压在边框左上角顶点；× 取消键移到边框外右上角（带屏幕边界约束）
  - 框架号/字幕号/页面页签/多框预览/删除后重排统一 **从 0 开始**
- 悬浮球（`lexilens/floating_ball.py`）
  - `BALL_SIZE = 52`、`PEEK_SIZE = 22`，半透明圆形、置顶无边框
  - 默认停靠主屏右侧边缘并收起；悬停滑出，移开收回
  - 可拖动到任意屏幕边缘，松手按最近边缘吸附并收起
  - 点击菜单直接复用 `OcrWindow` 的原 QAction / 方法：
    实时选区翻译、多框翻译、单次截屏、打开图片、字幕字体…、字体颜色…、增大/减小字号、字幕背景色…、选区框颜色…、恢复默认外观、最近取词…、显示主窗口
  - 与 OCR 窗口协作：框选浮层期间隐藏，结束后回到边缘；截取选区时若悬浮球与选区重叠会短暂隐藏；截图录屏保护开关同样作用于悬浮球
  - 测试：`tests/test_floating_ball.py`（小尺寸/半透明像素 alpha/四边吸附展开收起/菜单复用原动作/框选隐藏恢复/保护开关）

## 3. 验证与构建

- 测试基线：**76 项全部通过**（`.\\.venv\\Scripts\\python.exe -m pytest -q`，约 90–100 秒，offscreen Qt）
- 本轮打包成功：
  - 命令：`.\.venv\Scripts\python.exe tools\build_portable.py`
  - 产物：`dist\LexiLens-1.5.0\`（`LexiLens.exe`、`LexiLens-OCR.exe` 版本 1.5.0）
  - 压缩包：`dist\LexiLens-Portable-1.5.0.zip`（约 373.6 MB，508 个条目，`testzip()` 通过）
  - 打包版 OCR 启动冒烟：进程正常启动并显示窗口
- 注意：`dist/`、`build/`、`.venv/`、`*.spec` 被 `.gitignore` 忽略，不提交到 Git；ZIP 目前只在本地 `dist/`，未上传为 GitHub Release 资产
- 现有 `dist\LexiLens-1.4.0\` / `LexiLens-Portable-1.4.0.zip` 为旧版本保留产物

## 4. 无法提交的运行时文件

`.gitignore` 已忽略：
```
.venv/
.cache/
.pytest_cache/
.test-home*/
.demo-*/
__pycache__/
*.py[cod]
build/
dist/
*.spec
lexilens/config.json
lexilens/history.json
lexilens/captures/
```
注意：本机某些 shell 环境下 `%TEMP%` 异常会让应用把运行时数据写到仓库附近（`lexilens/` 下或项目根的 `config.json`/`captures`/`dictionaries`），不要 `git add` 这些数据；测试或启动后如出现请清理。

## 5. 常用命令

```powershell
# 刷新 PATH 后使用 git
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')

# 全量测试
.\.venv\Scripts\python.exe -m pytest -q

# 启动两个程序（源码）
.\start_all.cmd

# 重新打包 1.5.0 便携版
.\.venv\Scripts\python.exe tools\build_portable.py

# 提交并推送到 GitHub（凭据由 Windows Credential Manager 提供）
git add <files>
git commit -m "..."
git push origin main
```

## 6. 已知问题 / 后续可做

1. **实时选区监测不够及时**：当前逻辑在 `OcrWindow.LIVE_POLL_MS = 500`、`LIVE_STABLE_FRAMES = 2`；每 500ms 全屏抓取一次，连续两次指纹相同才 OCR；OCR 与翻译在途时 `busy=True` 阻塞；多页面共享 OCR 锁串行。已向用户解释过逻辑，尚未优化（可考虑缩短轮询、首帧单次确认+二次校验、只抓取变化区域/增量哈希、OCR 并行、在途时预抓取等）。
2. **半透明选区边框与截图录屏保护**：视觉层改为分层窗口后，Windows 捕获排除对分层窗口在不同录屏工具上的效果可能不一致；程序内部抓取时仍会短暂隐藏与选区重叠的框架/字幕。
3. **真实 DeepSeek 服务**：自动化测试只用本地 mock；真实 Key 端到端未在当前环境验证。
4. **GitHub Release / 标签**：目前没有 `v1.5.0` git tag，也没有把 ZIP 传到 GitHub Releases（无 gh CLI；如需要可使用 API/Token 或手动创建）。
5. **版本号**：1.5.0 后续又加入了半透明边框/悬浮球等改动，版本仍保持 1.5.0；若准备正式发版可考虑 1.5.1 并同步 `README.md`、`resources/version_info.txt`、`lexilens/__init__.py` 并重新打包。
6. **OCR 行整理边界**：极小字号/艺术字/竖排等极端场景仍可能识别不准；当前规则优先保证正文整句不被拆行。

## 7. 本轮新增/重点文件

- `lexilens/floating_ball.py`（新增）
- `lexilens/region_frame.py`（半透明边框、角标位置、外置取消键、PAD=20）
- `lexilens/overlay.py`（多框预览编号从 0 开始）
- `lexilens/live_panel.py`（默认页号 0）
- `lexilens/ocr_window.py`（悬浮球集成、0 基重排、与原有菜单/侧栏/字体对话框协作）
- `tests/test_floating_ball.py`（新增）
- `tests/test_live_pages.py`（更新 0 基编号、半透明边框/角标/外置取消键断言）
- `README.md`、`AGENTS.md`（同步说明）
- `SESSION_ARCHIVE.md`（本文件）
