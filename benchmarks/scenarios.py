"""Synthetic dialogues and frozen job evidence for reproducible branching tests."""

import csv
from difflib import SequenceMatcher
from pathlib import Path


def profiles():
    with (
        Path(__file__)
        .with_name("interviews.csv")
        .open(encoding="utf8", newline="") as f
    ):
        rows = list(csv.DictReader(f))
    assert len(rows) == 40 and all(
        a["role"] == b["role"] for a, b in zip(rows[::2], rows[1::2])
    )
    return list(zip(rows[::2], rows[1::2]))


def workflows():
    # Keep cases 21–32 stable for the original Codex run. Each expansion adds 17
    # hand-written, distinct workflows. New files must never reorder existing IDs.
    root = Path(__file__).parent
    paths = [root / "workflows.psv"] + [
        root / "cases" / f"{part}.psv"
        for part in ("01-assistants", "02-analytics", "03-services", "04-platform")
    ]
    rows = []
    for i, path in enumerate(paths):
        with path.open(encoding="utf8", newline="") as f:
            batch = list(csv.DictReader(f, delimiter="|"))
        if len(batch) != (36 if i == 0 else 51):
            raise ValueError(f"Incomplete fixture: {path.name}")
        rows.extend(batch)
    groups = [rows[i : i + 3] for i in range(0, len(rows), 3)]
    assert len(groups) == 80 and all(
        len({r["role"] for r in group}) == 1
        and len({r["topic"] for r in group}) == 3
        and all(all(r.values()) for r in group)
        for group in groups
    )
    return groups


STOP = [
    "这部分我只做过刚才说的步骤，更深的实现我没接触过，也解释不了，其他细节我不知道。",
    "我负责的就到这里为止。后面的设计和验证是同事做的，我不清楚原理，也没有可以补充的例子。",
    "这个问题我答不上来。我只会按已有的流程操作，没有自己设计、排查或验证过这一部分。",
    "剩下的我确实不了解，继续问这个方向我也只能猜了，没有更多经验可以提供。",
    "我只了解前面那一点，具体为什么这么做、怎样取舍和怎么测我都不知道，没法再展开。",
]

INDIRECT = [
    "上线后我拿到的是已经封装好的接口。设计、内部实现和测试都由平台组完成，能说的就是刚才那一层。",
    "我的权限只够看到最终报表。指标口径和代码都在另一个团队，我从来没看过那些记录。",
    "我只参加了需求讨论，后续由其他同学落地，细节再往下只能靠猜。",
    "我这边是使用方，拿到的只有文档里的流程，内部是怎么实现的要问提供方。",
    "这个项目到我交接时只做到了原型展示，后面提到的方案没有实践过，再细的结论我给不出来。",
]


def answers(number, row):
    if number <= 20:
        return {"stop": STOP[(number - 1) % 5], "more": row["more"]}
    # Remove explicit offers to explain more in the harder repeat.
    detail = row["more"].replace("可以继续", "可以").split("，还")[0].split("，可以")[0]
    return {
        "stop": INDIRECT[(number - 1) % 5],
        "more": detail.rstrip("。") + "。还有部分测试记录没来得及说。",
    }


def materials(pair):
    resume = "\n".join(p["resume"] for p in pair)
    if len(resume.strip()) < 30:
        resume = f"应聘岗位：{pair[0]['role']}\n项目经历\n{resume}"
    job = "\n".join(p["jd"] for p in pair)
    if len(resume.strip()) < 30 or len(job.strip()) < 20:
        raise ValueError("Synthetic materials do not meet the API minimum")
    return {"job": job, "resume": resume}


def scripted_answer(number, rows, turn, question):
    if len(rows) == 2:
        row = next(
            (
                r
                for r in rows
                if r["resume"] in question.get("source_quote", "")
                or r["topic"] in question["text"]
            ),
            rows[turn % 2],
        )
    elif turn == 1:
        return INDIRECT[(number - 21) % len(INDIRECT)]
    else:
        # Use local string overlap, independent from the retrieval encoder under test.
        prompt = question.get("source_quote", "") + question["topic"] + question["text"]

        def match(row):
            text = row["resume"] + row["topic"] + row["jd"]
            spans = SequenceMatcher(
                None, text, prompt, autojunk=False
            ).get_matching_blocks()
            return sum(span.size**2 for span in spans if span.size >= 2)

        row = max(rows, key=match)
    return row["more"] if question["follow_up_depth"] else row["first"]


def workspace(number, pair):
    from app.engine import fingerprint
    from app.schemas import AnalysisOutput

    resume = "\n".join(p["resume"] for p in pair)
    job = "\n".join(p["jd"] for p in pair)
    # Fix the analysis input, so extraction quality cannot change either label.
    parsed = AnalysisOutput(
        summary=pair[0]["role"],
        claims=[
            dict(text=p["resume"], quote=p["resume"], topic=p["topic"]) for p in pair
        ],
        requirements=[
            dict(
                title=p["topic"],
                requirement_quote=p["jd"],
                evidence_quote=p["resume"],
                status="partial",
                reason="需核实个人贡献及验证过程。",
                topic=p["topic"],
            )
            for p in pair
        ],
    ).model_dump()
    for i, row in enumerate(parsed["claims"]):
        row.update(id=f"claim-{i}", confirmed=True, quote_verified=True)
    parsed.update(id=f"fixed-{number}", fingerprint=fingerprint(resume, job))
    return dict(
        id="synthetic", role=pair[0]["role"], resume=resume, job=job, analysis=parsed
    )
