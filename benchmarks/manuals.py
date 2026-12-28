"""Controlled, synthetic Chinese runbooks. The numbers here are fixtures, not product results."""

from dataclasses import dataclass
import csv
from pathlib import Path

RECORDS = Path(__file__).with_name("cases") / "manuals.psv"
DEV_DOMAINS = {"交易", "内容"}


@dataclass(frozen=True)
class Question:
    doc: str
    field: str
    query: str
    required: tuple


def manual(row, i):
    """Two text pages, a repeated table header, a caption and a rollback instruction."""
    name = row["title"]
    surface = row["surface"]
    change = row["change"]
    fallback = row["fallback"]
    metric = row["metric"]
    trigger = row["trigger"]
    cause = row["cause"]
    observed = f"{(i * 13 % 43 + 2) / 10:.1f}%"
    header = f"| 观察阶段 | {metric} | 样本说明 |"
    lead = (
        "变更前先抽取一批能回放的业务记录，核对问题是否发生在相同时间段。以请求到达时能看到的信息为准。",
        "在最近一次灰度中，值班人员先比对聚合报表与逐条记录，再从用户反馈中抽取了三组典型场景。",
        "上线前需要重放既往异常，核实入口、处理节点和结果是否一致。注意区分请求次数和实际完成次数。",
        "排查从一笔有完整路径的记录开始，随后按发生时间比对上下游的变更日志。关闭测试通道再复核。",
    )
    guard = (
        "对照组继续走原流程，实验组保持相同的流量窗口和样本条件。分组后再统计主指标和保护指标。",
        "先由两位同事独立标注异常，再核对两边不一致的记录。若无法确认责任环节，则不将该条记录用于判定。",
        "对照组和灰度组使用相同的处理额度。临时改变额度时必须在交接记录中注明，并从汇总结果里单列出来。",
    )
    intro = lead[i % 4] + (guard[i % 3] if i % 2 else "")
    note = guard[(i + 1) % 3] if i % 3 else ""
    extra = lead[(i + 1) % 4] if i % 5 < 2 else ""
    body = f"""# {row["domain"]}值班手册 · {name}
{intro}
现场反馈，{surface}。核对上游输入、状态变更和最终结果后，确认{cause}。{note}
针对这项偏差，团队决定{change}。{extra}
在观察结束前保留完整的对照记录，分别统计请求、成功和异常三组明细。演练中的故障不能计入线上周报，需另附复现步骤。
## {name}灰度对照
所有比例保留一位小数。高峰窗口为业务量最大的连续时段，表内为合成回放样本。
{header}
| --- | --- | --- |
| 变更前 | {(i * 7 % 30 + 60) / 10:.1f}% | 历史分组 |
| 小范围验证 | {(i * 5 % 22 + 31) / 10:.1f}% | 控制配额 |
\f{header}
| 高峰复核 | {observed} | 相同流量 |
| 低峰复核 | {(i * 11 % 17 + 1) / 10:.1f}% | 非连续时段 |
## {name}趋势与范围
图 1 {name}的分时结果，{row["caption"]}。
横轴按本地业务时间排列，纵轴使用同一口径的{metric}。范围限制为{row["qualification"]}。趋势图呈现观察结果，不能证明因果关系。
## {name}异常处置
收到告警时，先确认是否属于演练，随后对照变更时间线。{note}
如果{trigger}，值班同事需{fallback}。执行后按同一批记录核对结果，并记录交接时间。
恢复流量前，抽样检查相邻时间段以及重复到达的请求。若问题仍可复现，保持原有保护措施并请求人工复核。"""
    # A query never includes the target explanation or the expected numeric cell.
    labels = [
        ("cause", f"{surface}是怎么造成的，具体调整了什么？", (cause, change)),
        (
            "table",
            f"{name}的灰度对照中，高峰复核时{metric}是多少？",
            (metric, f"高峰复核 | {observed}"),
        ),
        (
            "caption",
            f"{name}的分时趋势图说明什么，统计范围有什么限制？",
            (row["caption"], row["qualification"]),
        ),
        (
            "recovery",
            f"做{row['ask']}时触发什么条件要回退，值班人员如何处置？",
            (trigger, fallback),
        ),
    ]
    name = f"manual-{i:02}.md"
    return name, body, [Question(name, *item) for item in labels]


def corpus():
    with RECORDS.open(encoding="utf8") as f:
        rows = list(csv.DictReader(f, delimiter="|"))
    assert len(rows) == len({r["title"] for r in rows}) == 40
    docs = {}
    dev, test = [], []
    for i, row in enumerate(rows, 1):
        name, body, questions = manual(row, i)
        assert all(span in body for item in questions for span in item.required)
        assert all(item.required[-1] not in item.query for item in questions)
        docs[name] = body
        (dev if row["domain"] in DEV_DOMAINS else test).extend(questions)
    assert (len(dev), len(test)) == (40, 120)
    return docs, dev, test
