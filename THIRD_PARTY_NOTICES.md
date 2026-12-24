# 第三方组件与数据来源

译镜 LexiLens 自身代码采用 MIT License（见 `LICENSE`）。随附的词典、模型与
Python 依赖遵循各自的开源许可；本文件列出主要来源，便于分发时保留归属。

## 内置词典数据

### ECDICT — 英汉综合词典

- 项目：<https://github.com/skywind3000/ECDICT>
- 作者：Linwei / skywind3000 及贡献者
- 许可：MIT License（全文见 `resources/licenses/ECDICT-LICENSE.txt`）
- 使用方式：从 `ecdict.csv` 中按词频与考试标签筛选 32,097 条常用词条，并对
  部分常用会话表达和计算机词汇作了人工补充；保留词形变换索引。词条中文
  释义与音标来自 ECDICT，筛选与补充由 LexiLens 完成。

### Japanese-Chinese-thesaurus — 日汉综合词典

- 项目：<https://github.com/lxl66566/Japanese-Chinese-thesaurus>
- 作者：lxl66566 及上游词库贡献者
- 许可：The Unlicense（全文见 `resources/licenses/JP-THESAURUS-LICENSE.txt`）
- 使用方式：从 `final.json` 中筛选并整理 12,229 条日汉词条，另补充常用助词、
  句型、动词活用及日常表达；部分释义经过格式清理。

内置词典的商标与著作权归原项目及贡献者所有；LexiLens 与上述项目没有关联
或背书关系。

## 本地神经整句翻译模型

从 1.4.0 起，「本地神经」与「智能翻译」的离线整句翻译使用以下 OPUS-MT /
Marian 模型，由本项目从 Hugging Face 的原始权重转换为 CTranslate2 INT8
格式并随便携版分发（只包含推理所需文件）：

| 模型 | 用途 | 来源 | 许可 |
| --- | --- | --- | --- |
| `Helsinki-NLP/opus-mt-en-zh` | 英语 → 简体中文 | <https://huggingface.co/Helsinki-NLP/opus-mt-en-zh> | Apache-2.0 |
| `guxiangzhuier/opus-mt-ja-zh-ct2-int8`（基于 `shun89/opus-mt-ja-zh`） | 日语 → 简体中文（直译，首选） | <https://huggingface.co/guxiangzhuier/opus-mt-ja-zh-ct2-int8>（微调来源 <https://huggingface.co/shun89/opus-mt-ja-zh>） | MIT（转换件）/ Apache-2.0（上游） |
| `Helsinki-NLP/opus-mt-ja-en` | 日语 → 英语（直译异常或缺失时回退，再经 `opus-mt-en-zh` 转为中文） | 官方权重 <https://huggingface.co/Helsinki-NLP/opus-mt-ja-en>；随包使用同源 CTranslate2 INT8 转换件 <https://huggingface.co/sankity/opus-mt-ja-en-ct2-int8> | Apache-2.0 |

日语 → 中文优先使用 `ja-zh` 直译 CTranslate2 INT8 转换件；当直译模型缺失，
或短句输出出现明显异常（夹杂英文残留、短语不自然重复）时，自动回退到
`ja-en` → `en-zh` 两阶段推理。Apache License 2.0 全文见
`resources/licenses/OPUS-MT-APACHE-2.0.txt`，`ja-zh` 的归属说明见
`resources/licenses/OPUS-MT-JA-ZH-NOTICE.txt`。`en-zh` 由本项目从官方权重转换并
量化为 INT8；`ja-en` 使用 `sankity` 发布的同源 CTranslate2 INT8 转换件（README
注明由 CTranslate2 4.9.4 从 `Helsinki-NLP/opus-mt-ja-en` 转换）；`ja-zh` 使用
`guxiangzhuier` 发布的预转换件。模型权重的著作权归原作者及 OPUS-MT 项目贡献者
所有；本项目未修改训练数据或模型结构，与上述模型作者没有关联或背书关系。
模型输出可能存在错误，请勿用于医疗、法律等高风险的唯一决策依据。

## OCR 与运行时

| 组件 | 用途 | 许可 / 项目 |
| --- | --- | --- |
| RapidOCR | 离线文字检测与识别封装 | Apache-2.0 · <https://github.com/RapidAI/RapidOCR> |
| PP-OCRv6 / PaddleOCR 模型 | 日、英、中多语种 OCR 权重（随 RapidOCR 包提供） | Apache-2.0 · <https://github.com/PaddlePaddle/PaddleOCR> |
| ONNX Runtime | CPU 推理引擎 | MIT · <https://github.com/microsoft/onnxruntime> |
| PySide6 / Qt | 桌面界面 | LGPL-3.0 / Qt 商业许可 · <https://www.qt.io/> |
| Pillow | 图片读取、绘制与格式转换 | HPND · <https://python-pillow.org/> |
| requests | HTTPS 调用 DeepSeek / OpenAI 兼容接口 | Apache-2.0 · <https://requests.readthedocs.io/> |
| CTranslate2 | 本地神经整句翻译的 CPU 推理引擎 | MIT · <https://github.com/OpenNMT/CTranslate2> |
| SentencePiece | 本地神经模型的文本分词 | Apache-2.0 · <https://github.com/google/sentencepiece> |
| NumPy、OpenCV、Shapely、PyClipper、OmegaConf 等 | RapidOCR 传递依赖 | 各自的开源许可（见相应发行包） |
| PyInstaller | 便携版打包工具（仅构建时） | GPL-2.0（带打包例外）· <https://pyinstaller.org/> |

PyInstaller 目录版中保留了上述组件的许可文件（如发行包自带）；若再分发，
请同时保留本说明、`LICENSE` 与 `resources/licenses/` 目录。

## DeepSeek

本软件不包含 DeepSeek 的模型或 API Key，也不代表 DeepSeek 官方。选择
DeepSeek 模式时，用户使用自己的账号和 API Key 向用户配置的接口发送待翻译
文字。DeepSeek 服务受其自身条款与隐私政策约束：<https://www.deepseek.com/>。
