# OfferNote · 简历与面试助手

把简历、岗位要求和项目资料放在一起练习技术面试。面试官根据回答决定追问还是切题，复盘时可以逐句回看评分依据，把答不清楚的地方记入笔记，再练一次。

[快速开始](#快速开始) · [工作台](#先试一题) · [检索实验](docs/retrieval.md) · [评测记录](benchmarks/README.md) · [运行与隐私](docs/runtime.md) · [MIT](LICENSE)

![从简历和 JD 召回问题，可选项目片段经确认后进入面试。追问决策和评分并行，校验后决定下一题或复盘。](docs/flow.svg)

## 先试一题

启动后在「准备概览」选「离线练习」。用示例中的知识库项目，试着回答“旧版制度还在被检索出来，你怎么定位原因？”先说明自己负责的环节，再给出验证步骤。可以圈选一段原话，要求后续压缩时保留它。

![准备概览，左侧对照简历与岗位要求，右侧记下待核对的项目细节](docs/images/overview.png)

离线模式可走完问答和复盘，不评分。真实模式默认使用 **GPT-6 Luna**，需要你自己的 API 密钥。比如下面这位虚构候选人只说“按订单状态过滤工具”。面试官接着追问一笔具体订单、拒绝原因和归属校验。复盘页可以展开单轮评审与参考答案，或把这段问答追加到笔记。

![合成面试第 1 场的逐题回顾、评分范围与复盘笔记](docs/images/review.png)

<details>
<summary>查看题库、资料、决策轨迹、逐字稿和判题界面</summary>

**项目题库**　切换关键词、向量和混合检索，查看同一道题在两条召回路径中的名次。

![对照题库排名](docs/images/library.png)

**项目资料**　先在本地核对文档名、页码和原文，确认后才允许把检索片段带入真实面试。实时问题有单独的公开查询入口。

![在限定资料内核实文档版本问题](docs/images/knowledge.png)

**决策记录**　查看每个已提交动作的工具来源、耗时、题号和追问理由。v4.0 还会标出工具往返和校验修正的顺序。可导出隐藏个人正文的 JSON，完整问答另存 Markdown。

![查看已提交决策的取材过程和分段耗时](docs/images/trace.png)

**实战复盘**　粘贴逐字稿或通过 MCP 预览会议记录，提取漏答题并匹配针对性练习。

![已答与待补答条目](docs/images/transcript.png)

**代码判题**　提交 Python、JavaScript、C++17 或 Java 17 解法，用本地容器运行测试。可以按同一种子重放失败用例。

![滑动窗口题的编辑与提交界面](docs/images/coding.png)

</details>

## 工程设计与验证

**当前运行时 · interview-v4.0**　LangChain 统一接入简历分析、面试、单轮评审和终评。LangGraph 编排 [ReAct 决策循环](docs/agent.md)。例如，候选人改口说自己只做过联调，面试官可回查被节选的回答，再决定追问职责边界还是换题。程序核对工具读取记录、主题和逐字引文，通过后才写入 SQLite。前端仍使用 React。

[100 场故障注入](benchmarks/runtime-results.json)使用脚本模拟模型响应。50 场格式错误或错引原文在一次修正后继续，另 50 场持续错引或工具编号冲突时均未提交，排除故障后显式重试完成。**460 次重复提交均未新增回答或触发模型调用**。[回放脚本](benchmarks/runtime.py)验证恢复和幂等，不测模型判断质量。

### 检索、并发与历史模型实测

[检索说明](docs/retrieval.md)列出切片、排序与失败分析。下表的 Luna 决策、时延、工具和整场数据来自迁移前的 **v3.2**，v3.3 仅复查失败决策。所有公开面试材料均为合成样本。v4.0 尚未重跑付费模型实验。

| 任务 | 对照与结果 |
| --- | --- |
| 选到相关题目 | 同一批 120 条查询，题库 Recall@3 从纯向量的 73.33% 提升到混合检索的 **84.17%**。BM25 为 80.42% |
| 找全回答依据 | 120 条保留问题，两处证据在前三段同时出现的比例从固定窗口的 60.83% 提升到结构化父子块的 **82.50%**。其中回退条件与操作仅 9 / 30 |
| 记住关键原话 | 100 份八轮历史，早期回答少发送 46.6% 的字符，保留六类标注 600 / 600 条。未标记的普通细节仍遗漏 51 处 |
| 防止重复提交 | 两个应用实例、200 个本地并发测试请求。100 对竞争中每对仅执行一次，额外 100 次重放没有重复执行 |
| 判断追问或转题 | 40 组面试各给出两种不同的后续回答。固定三轮切题命中 40 / 80，Luna 命中 **66 / 80**。其中该换题时命中 36 / 40，该继续时命中 30 / 40 |
| 减少首轮等待 | 20 组相同首轮回答，评审与决策从串行改为并行，平均耗时由 24.32 秒降至 **12.36 秒**，其中 15 组更快 |
| 跑完整场面试 | v3.2 首跑 **76 / 100** 场生成有总分、六维结构且参考答案齐全的报告。20 场提交回答失败，4 场缺少参考答案。405 次回答重放无重复提交 |
| 核对工具参数 | 模型发起的 487 次调用中 486 次执行成功。已提交的材料读取中 **417 / 439** 次命中最终主题，另有 16 次缺少可核对目标 |
| 复查失败决策 | 对相同的 20 个失败点重新采样。v3.2 通过 18 个，v3.3 通过 20 个。只复查下一步动作，首跑结果保持不变 |

**为什么会读错主题？** [第 94 场](benchmarks/gpt-6-luna/decisions.jsonl#L72)开场时，模型提供了合法的字符串，所指主题却不存在。工具拒绝这次读取。模型重新选取有效主题，取得证据后才获准出题。保留这条失败记录，才能区分“工具能调用”和“参数选对了”。

[完整评测与失败清单](benchmarks/README.md) · [文档切片与 PDF 对照](docs/retrieval.md) · [旧版失败回放方案](benchmarks/protocol.md) · [历史模型评测](benchmarks/history.md)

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

**轻量安装**只需 `backend/requirements.txt` 即可离线练习。接入真实模型请安装根目录的 `requirements.txt`。跳过权重安装时，题库用 BM25 与本地 LSA 检索，界面标明实际编码器。BGE 对照数据只适用于完整安装。下载脚本从固定版本获取 [BGE 小型中文模型的 ONNX 量化文件](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)，核对文件摘要。模型权重和许可证由对应发布者提供。

## 连接模型和工具

- **模型**　在「模型与设置」填写基础地址、模型和密钥后检测工具调用，再选择真实模式。默认的 `gpt-6-luna` 与名称含 `codex` 的模型使用 Responses API，其余使用支持原生工具调用的 OpenAI 兼容 Chat Completions。真实调用计费。离线模式和示例服务均不需要 API 密钥。
- **实时核实**　在「项目题库 → 实时核实」使用 PyPI 核对公开包版本，或用 Tavily 搜索官方文档。只发送手填的公开问题。免密检索受限时提供官网链接，另行配置密钥后可显式使用账号额度。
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
python benchmarks/runtime.py
python benchmarks/score.py
python benchmarks/study.py
```

`check.py` 执行后端测试、Ruff、Prettier 和前端生产构建。浏览器测试用临时工作区跑四轮离线面试、追问反馈、笔记与原话保留、项目检索、逐字稿复盘、网络限流、存储被禁用和窄屏刷新。已装 Chrome 时可设置 `OFFERNOTE_BROWSER=chrome` 并跳过 Chromium 安装。协议测试使用本地模拟服务验证 Chat Completions 和 Responses，故障回放用模拟传输核对已发布的汇总。设置 `OFFERNOTE_TEST_REDIS` 指向一次性实例可覆盖 Redis 集成测试。

开发时让后端监听 8765，另开终端执行 `npm run dev --prefix frontend`。CI 不持有模型密钥，也不发起付费评测。完整对照、失败记录、计价公式和重跑步骤见[评测说明](benchmarks/README.md)。

## 项目来源

OfferNote 初版由 WBoxian 提交至 [Datawhale Hello-Agents PR #990](https://github.com/datawhalechina/hello-agents/pull/990)。本仓库从作者的 [原始贡献](https://github.com/datawhalechina/hello-agents/tree/0ba03a91a69b36b342850808a2a92fa1c6bed24b/Co-creation-projects/WBoxian-OfferNote) 独立维护。上游合并记录只对应初版，独立版运行时已移除 HelloAgents 依赖。新版本参照 [OfferBuddy](https://github.com/nickhuuu/OfferBuddy) 的面试流程设计，采用本地混合检索与自编题库。

本仓库中作者的代码和自编数据按 [MIT License](LICENSE) 发布。上游仓库的协议保持不变。依赖、模型和第三方服务适用各自的许可和使用条款。请勿在公开 Issue 中附上个人简历、密钥或真实面试记录。
