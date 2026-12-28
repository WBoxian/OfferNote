"""Counterfactual long-answer replay. No network, tokenizer or human quality ratings."""

from collections import Counter
import json
from pathlib import Path
import random
import sys
from types import SimpleNamespace

from scenarios import profiles, workflows

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
from app.agent_tools import native_decision  # noqa: E402
from app.context_window import compress  # noqa: E402
from app.schemas import InterviewDecision  # noqa: E402

# Seven distinct narratives, with an explicit insertion position for labelled claims.
# The eight-turn ceiling and 6,000-character per-answer limit also apply to the app.
TEXT = [
    (
        "当时的需求来自一线同事，他们每次交接都得重新找材料，偶尔还会弄错版本。我跟着看了一遍完整的工作过程，发现各组使用的名字虽然相似，对同一件事的理解却有差别。我把问题记了下来，带着最常见的例子去和大家确认各自想解决的事。",
        "我们先画了一份业务流程，把每个入口和最后使用结果的人连起来，再挑出最耗时的环节做原型。评审时请一线同事自己操作，从他们的反馈中整理出验收标准。初版只覆盖经常出现的那条路径，偶尔出现的特殊情况由值班人员继续接手，等积累了足够例子再扩展。我个人还负责收集问题出现的时间和频率，确保特殊案例有可追踪的记录。对经常出现的错误，我们整理了正反样例供业务复核。",
    ),
    (
        "选型时我们在已有链路上逐段记录耗时，把准备材料、执行和呈现结果分开看。讨论里有人倾向直接升级整个服务，也有人倾向先把最慢的那段抽出来。我准备了一份小规模对照，用相同的输入分别回放，观察两边结果的差别以及解释起来的难度。",
        "评审现场追问最多的是维护成本。为了让接手的人看清差异，我把每一种选择对应的资源、部署步骤和排查手段写到同一份文档里，邀请运维和测试一起过了一遍。最后把取舍记录和对应的版本放在一起，方便后来排查时追溯当时的背景。评审同意先用较小批次验证，只有对照指标和线上记录都符合标准才扩大范围。这条约定也写入了交接文档。",
    ),
    (
        "实际实现时我先把输入和输出样例固定下来，再用这些样例和上下游联调。联调中碰到同名字段含义相反的情况，有一处填的是产生事件的时间，另一处填的是系统收到事件的时间。我们在测试环境还原了这条链路，逐段查看时间戳的来源。",
        "我给两侧留了各自的适配层，将历史格式转换成统一结构。在灰度阶段同时记录转换前后的差别，抽样检查空字段、重复字段和多次回调。写入结果后再按业务键反查，核实使用方看到的内容和当时的输入一致，最后才逐步撤掉旧的适配。业务上还有一种例外，撤销类消息到达时，前一条记录可能还处在处理过程中。我用一份独立清单跟踪这部分输入。",
    ),
    (
        "做验证时我先找了日常比较顺畅的案例，又从工单里挑出几类争议较大的案例，分别交给两位熟悉业务的同事独立核对。对分歧最大的部分，我们回到原始材料，讨论各自依据了哪句话，最后把可以复用的判定依据补进了评审表。",
        "为了防止同一个例子在多个环节反复出现，我按原始来源分组，留出一批材料做单独复查。测试期间每次变更都记录输入版本、输出摘要和原因，发现结果波动时先确认输入是否一致，再看处理逻辑。汇报时会同时展示分组数据和总体数据。我在组会上演示了一组容易混淆的例子，把错误分成原始数据问题和处理逻辑问题，避免把数据修正也算成算法收益。",
    ),
    (
        "上线前我们把高峰期的调用顺序录下来，做了相同节奏的回放。测试环境里偶尔会出现一批任务同时抵达的情况，观察单个请求时很难看到问题。把请求按开始时刻对齐后，发现有几段等待集中在同一时间，正好对应后台任务的执行窗口。",
        "后来我把这部分等待单独记入日志，做出按时间排列的对照图。值班时可以从一个异常样本查到同一阶段的其他请求，迅速辨别是单条材料的问题还是一整批受到影响。我们还演练了恢复流程，逐条确认队列里的任务能回到正确位置。我们保留了高峰前后的完整日志，等下一次排班切换时复查。此时的结论只能代表当时测试环境的负载水平。",
    ),
    (
        "有一次同事反馈结果和之前看到的有差异，我先从操作记录确认他打开的是哪个版本，再把对应输入拷到隔离环境中回放。现象偶尔出现，直接重复操作很难复现。对比每个步骤记录的时间，发现问题集中在规则切换与任务重试相遇的时候。",
        "我把切换前后的规则分别保存，给重试中的请求标上原始版本，再按日志里的顺序回放。测试人员也据此补了一组覆盖交接环节的回归案例。处理进度按业务键汇总，这样每次切换版本都可以检查旧任务还有多少，避免过早清理旧规则。最后把这个问题写成回归用例纳入日常检查。还有一部分同类现象依赖外部任务的完成顺序，复现时由下游同事配合。",
    ),
    (
        "复盘时我把从接收需求到交付的过程做成一条时间线，逐项核对哪些判断有原始证据，哪些来自小范围观察。业务方关心的是到手结果能否直接使用，所以我们也看了操作人员实际做出的选择，以及他们放弃使用某些结果的具体理由。",
        "这一轮记录帮助团队把下一步拆成了可验证的小问题，先从最容易复现的那类开始。每类问题都有单独的示例和验收方式，回到原始输入就能看出原因。交接时我还请新同事依照操作手册独立走了一遍，把容易误解的地方重新写清楚。之后我和负责验收的同事约好，交接时同时提供一条正确示例和一条异常示例，新人可以当场判断自己能否独立处理。",
    ),
]
# These are deliberately not quotes in the stored topic. They are independently scored.
CHOICES = [
    "放量前由运营签字。",
    "复核单交给值班组。",
    "超过时限切换人工。",
    "下线前先清空队列。",
]


def fixture(index, rows):
    row = rows[index % len(rows)]
    rng = random.Random(607 + index)
    labels = [
        ("ownership", f"我负责{row['topic']}的验收和回放。"),
        ("correction", f"更正一下，验收集有{index + 137}条。"),
        ("boundary", "我没有权限修改线上配置。"),
        ("pending", "下游重放的结果仍需复核。"),
        ("quoted", "评审时以归档的版本为准。"),
        ("decision", CHOICES[index % len(CHOICES)]),
        ("detail", row["more"]),
    ]
    # Random locations, one label per previous turn. No match against extractor internals.
    rng.shuffle(labels)
    turns = []
    evidence = []
    for i, ((kind, fact), (left, right)) in enumerate(zip(labels, TEXT, strict=True)):
        key = f"turn-{i}"
        text = left + fact + right
        if kind == "quoted":
            evidence.append({"turn_id": key, "quote": fact})
        turns.append(dict(id=key, answer=text))
    turns.append(dict(id="latest", answer=row["first"]))
    for t in turns:
        t["question"] = {"topic_id": "active", "text": row["topic"]}
    session = {
        "budget": {"max_topic_turns": 8, "total_turns": 12},
        "topics": [{"id": "active", "status": "active", "evidence": evidence}],
        "current_topic_id": "active",
        "turns": turns,
    }
    return session, labels


def replay(index, rows):
    session, labels = fixture(index, rows)
    engine = SimpleNamespace(
        store=None,
        make_llm=lambda **_: SimpleNamespace(_client=None),
        structured_run=lambda loop, prompt, _, **kwargs: (loop, prompt),
    )
    loop, prompt = native_decision(engine, session, InterviewDecision)
    latest = session["turns"][-1]
    assert prompt["latest_turn"] == {
        "turn_id": latest["id"],
        "question": latest["question"]["text"],
        "answer": latest["answer"],
    }
    full = {t["id"]: t["answer"] for t in session["turns"][:-1]}
    recent = dict(list(full.items())[-4:])  # parent 604f4b3, history[-5:-1]
    selected = {t["turn_id"]: t["answer"] for t in prompt["current_topic_history"]}
    assert selected["turn-6"] == full["turn-6"]
    assert session["_loop"]["prior_chars"] > 1800
    results = {}

    def measure(name, answer):
        metrics = {"chars": sum(map(len, answer.values()))}
        for i, (kind, fact) in enumerate(labels):
            metrics[kind] = int(fact in answer.get(f"turn-{i}", ""))
        results[name] = metrics

    measure("full", full)
    measure("last4", recent)
    history = [{"turn_id": t["id"], "answer": t["answer"]} for t in session["turns"]]
    for limit in (0, 12, 16, 20, 24, 28, 32, 40):
        window = compress(history, session["topics"][0], short_clause=limit)
        measure(f"clause_{limit}", {t["turn_id"]: t["answer"] for t in window.entries})
    measure("automatic", selected)
    # One explicit lookup of the missing fact's known ID, not an LLM recall rate.
    detail = next(i for i, (key, _) in enumerate(labels) if key == "detail")
    turn_id = f"turn-{detail}"
    if not results["automatic"]["detail"]:
        assert turn_id in prompt["recallable_turn_ids"]
        fn = SimpleNamespace(
            name="read_turn", arguments=json.dumps({"turn_id": turn_id})
        )
        recalled = json.loads(loop.observation(SimpleNamespace(function=fn)))
        results["automatic"].update(
            targeted_reads=1, exact_readbacks=int(recalled["answer"] == full[turn_id])
        )

    # Simulate a candidate highlighting the exact technical detail before submitting.
    session["turns"][detail]["retained_quote"] = labels[detail][1]
    _, pinned = native_decision(engine, session, InterviewDecision)
    measure(
        "user_marked",
        {t["turn_id"]: t["answer"] for t in pinned["current_topic_history"]},
    )
    return results


def evaluate():
    totals = {}
    cases = profiles() + workflows()
    for idx, rows in enumerate(cases):
        for name, result in replay(idx, rows).items():
            totals.setdefault(name, Counter()).update(result)
    return {"histories": len(cases), "turns_each": 8, "methods": totals}


if __name__ == "__main__":
    result = json.dumps(evaluate(), indent=2)
    (HERE / "compression-results.json").write_text(result + "\n", encoding="utf-8")
    print(result)
