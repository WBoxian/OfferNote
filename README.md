# OfferNote

**从一份简历和一份岗位说明出发，练习面试官最可能追问的细节。**

OfferNote 是一个面向技术求职者的本地面试工作台。先把岗位要求和项目原文对齐，再通过混合检索准备问题。回答后，面试官可以继续深挖、转向新主题或结束。独立评审根据已提交的回答给出可回查的依据和复练建议。

[快速开始](#快速开始) · [评测数据与复算](benchmarks/README.md) · [运行与隐私](docs/runtime.md) · [MIT](LICENSE)

| 评测任务 | 本次结果 | 对照与范围 |
| --- | --- | --- |
| 决定继续追问或切换主题 | 79 / 80 条路径符合预期 | 固定三轮规则命中 40 / 80。40 组合成对话共用开场和首次追问 |
| 每步读齐必要材料与历史 | 初版 41 / 80 步，新版 80 / 80 步 | 选取相同的 20 组合成材料。新版从当前作答绑定历史，79 步也选对了动作 |
| 找到相关的项目问题 | Hybrid RAG 的 Recall@3 为 84.17% | 同一批 120 条查询上，纯向量 73.33%，BM25 80.42% |
| 并行执行评审与下一轮决策 | 平均 14.28 秒降至 10.02 秒，缩短 29.8% | GPT-5.3-Codex，20 组相同输入配对。包含网络与模型生成时间 |
| 从简历和 JD 到面试复盘 | 32 / 32 场合成面试完成，28 场六维均有得分 | 共 120 次作答，120 次幂等重放无重复模型请求。12 场多主题面试中有 11 场收到间接边界信号后立即转题 |
| 核对模型工具参数 | 77 / 77 次执行成功，77 / 77 次主题参数命中 | 直接检查 SDK 收到的调用参数，排除程序自动读取历史的步骤 |
| 复用已认可的追问 | 40 条改写中采用 37 条，120 条反例中误用 0 条 | 固定材料、提问与历史反馈的受控回放 |

这些结果来自自编合成任务。它们只验证指定动作、检索和流程，不衡量真实求职者的技术能力或求职成功率。[查看失败样本和完整分母](benchmarks/README.md)。

![项目题库，可对照关键词、向量与混合检索的结果](docs/images/library.png)

## 先试一题

在「准备概览」选择「离线练习」，使用内置的虚构知识库项目。进入模拟面试后提交一段你自己的回答。例如，解释如何定位文档版本、判断引用已失效，并准备一次失败时的处理记录。离线模式演示固定规则和保存流程，不提供能力评分。

| 想完成的事 | 入口与结果 |
| --- | --- |
| 准备岗位 | 在「材料与岗位」导入文字版 PDF、DOCX、TXT 或 Markdown，粘贴 JD，核对原文与证据缺口 |
| 对照选题 | 在「项目题库」输入项目场景或选择简历主张，切换 BM25、向量和混合检索，查看两路排名 |
| 练习追问 | 在「模拟面试」设置整场和单主题预算。真实模式结合最新回答、主题历史与冻结材料决定下一步 |
| 复盘及复练 | 查看逐题原文、六维评分的引证、改进任务和决策记录。可导出 Markdown 报告或仅含结构化事件的 JSON，标记有效追问和复练弱项 |
| 复盘真实面试 | 在「实战复盘」粘贴、导入逐字稿或用 MCP 预览。识别漏答并匹配练习，另行勾选才会发送给模型 |
| 练算法 | 在「代码判题」选择 Python、JavaScript、C++17 或 Java 17，用 Docker 隔离执行。修正解法或切换语言后，可复跑同组用例 |

<details>
<summary>查看多轮决策、实战复盘和判题界面</summary>

第 21 场合成面试中，候选人说明底层方案由平台组实现。面试官仍追问了一次调用层细节，下一次才转题。这一场在[边界转题检查](benchmarks/README.md#2-从材料到复盘)中记作未及时转题。

![五轮合成面试的动作、取材工具和评审耗时](docs/images/trace.png)

![本地示例逐字稿的问答与待补答标记](docs/images/transcript.png)

![隔离执行后的判题结果](docs/images/coding.png)

</details>

## 快速开始

推荐 Python 3.12、Node.js 24 和 Docker Desktop 或 Docker Engine。只练面试无需 Docker。首次安装需要联网。以下命令从独立仓库根目录运行。

```sh
git clone https://github.com/WBoxian/OfferNote.git
cd OfferNote
python -m venv .venv
```

激活环境。Windows PowerShell 用 `.\.venv\Scripts\Activate.ps1`，macOS 和 Linux 用 `. .venv/bin/activate`。也可以直接用虚拟环境中的 Python。

```sh
python -m pip install -r requirements.txt
npm ci --prefix frontend
npm run build --prefix frontend
python scripts/install_embeddings.py
python main.py
```

浏览器打开 [127.0.0.1:8765](http://127.0.0.1:8765)。再次使用可以运行 `python main.py`，也可在 Windows 使用 `start.cmd` 或在 Linux 使用 `sh start.sh`。用 Ctrl+C 停止本次前台进程。运行 `python main.py --demo` 可在临时数据库走完四轮离线面试、复盘和弱项复练。

**轻量安装**可只安装 `backend/requirements.txt`，跳过权重安装。此时 BM25 与本地 LSA 配合，界面标明实际编码器。BGE 对照数据只适用于完整安装。下载脚本从固定版本获取 [BGE 小型中文模型的 ONNX 量化文件](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)，核对文件摘要。模型权重和许可证由对应发布者提供。

## 从选题到复练

| 阶段 | 机制 | 实现 |
| --- | --- | --- |
| 材料与规划 | 提取岗位要求和简历原句，按项目主题冻结材料、轮次上限及评分量表 | [engine.py](backend/app/engine.py)、[interview.py](backend/app/interview.py) |
| Hybrid RAG | 对同一题库做 BM25 和本地 BGE 召回，RRF 合并排名。优先未问题目，按场景去重，将候选 ID 与证据提供给面试官 | [retrieval.py](backend/app/retrieval.py)、[题库](backend/app/questions.psv) |
| 动态决策 | 面试官读取主题证据。程序绑定历史主题，校验动作、证据、题库 ID、重复问题和预算 | [agent_tools.py](backend/app/agent_tools.py)、[interview.py](backend/app/interview.py) |
| 并行评审 | 单轮评审与下一步决策并发运行。评审必须引用原回答。终评独立读取问答，缺少证据的维度可留空 | [turns.py](backend/app/turns.py)、[review.py](backend/app/review.py) |
| 反馈复用 | 已回答的追问保留触发回答、意图、问题和深度。仅在同一工作区、相同材料和模式下考虑用户明确认可的追问 | [memory.py](backend/app/memory.py) |
| 会话可靠性 | SQLite 事务、工作区版本、请求幂等与会话租约。可选 Redis 快照和本地原子文件。SSE 流式示范，WebSocket 通知版本变化 | [store.py](backend/app/store.py)、[runtime.py](backend/app/runtime.py) |

## 连接模型和工具

- **模型**　在「模型与设置」填写基础地址、模型和密钥后检测工具调用，再选择真实模式。名称含 `codex` 的模型走 Responses API，其余使用支持原生工具调用的 OpenAI 兼容 Chat Completions。真实调用计费。离线模式和示例服务均不需要 API 密钥。
- **判题**　在能运行 Docker 的同一环境执行 `docker build -t offernote-judge:1 judge`。不挂载宿主目录或 Docker 套接字，不给容器传参考答案。缺少镜像时拒绝执行。限本地个人练习。
- **MCP**　另开终端执行 `python scripts/demo_mcp.py`。在工作台的 `.env` 中设 `OFFERNOTE_MCP_URL=http://127.0.0.1:8799/mcp` 后重启工作台。在「实战复盘」输入 `sample` 并预览。接真实会议服务前请核对[工具契约与数据流](docs/runtime.md)。
- **快照**　SQLite 和本地文件默认开启。需要 Redis 时使用专用可信实例，填写 `OFFERNOTE_REDIS_URL`。完整工作区会出现在该实例，保留期为 24 小时。

## 开发与验证

```sh
python -m pip install -r requirements-dev.txt
npm ci --prefix frontend
python scripts/check.py
python -m playwright install --only-shell chromium
python scripts/check_browser.py
python scripts/verify_live_adapter.py
python benchmarks/score.py
```

`check.py` 执行后端测试、Ruff、Prettier 和前端生产构建。浏览器测试用临时工作区跑四轮离线面试、追问反馈、题库对比、逐字稿复盘和窄屏刷新。已装 Chrome 时可设置 `OFFERNOTE_BROWSER=chrome` 并跳过 Chromium 安装。协议测试使用本地模拟服务。设置 `OFFERNOTE_TEST_REDIS` 指向一次性实例可覆盖 Redis 集成测试。

开发时让后端监听 8765，另开终端执行 `npm run dev --prefix frontend`。CI 不持有模型密钥，也不发起付费评测。完整对照、失败记录、计价公式和重跑步骤见[评测说明](benchmarks/README.md)。

## 项目来源

OfferNote 初版由 WBoxian 提交至 [Datawhale Hello-Agents PR #990](https://github.com/datawhalechina/hello-agents/pull/990)。本仓库从作者的 [原始贡献](https://github.com/datawhalechina/hello-agents/tree/0ba03a91a69b36b342850808a2a92fa1c6bed24b/Co-creation-projects/WBoxian-OfferNote) 独立维护。新版本参照 [OfferBuddy](https://github.com/nickhuuu/OfferBuddy) 的面试流程设计，采用本地混合检索与自编题库。

本仓库中作者的代码和自编数据按 [MIT License](LICENSE) 发布。上游仓库的协议保持不变。依赖、模型和第三方服务适用各自的许可和使用条款。请勿在公开 Issue 中附上个人简历、密钥或真实面试记录。
