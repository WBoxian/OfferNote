"""Compare three rankers on the same labelled queries. Does not access any personal workspaces."""

import csv
import json
import sys
from pathlib import Path
from statistics import mean
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.retrieval import QuestionBank  # noqa: E402


def read_queries(paired):
    if not paired:
        with Path(__file__).with_suffix(".psv").open(encoding="utf8") as f:
            return list(csv.DictReader(f, delimiter="|"))
    with Path(__file__).with_name("retrieval-pairs.psv").open(encoding="utf8") as f:
        return [
            {"id": row[key], "profile": row["context"] + row[detail]}
            for row in csv.DictReader(f, delimiter="|")
            for key, detail in (("first", "left"), ("second", "right"))
        ]


def evaluate(kind, paired=False):
    index = QuestionBank(kind)
    queries = read_queries(paired)
    assert len({q["id"] for q in queries}) == len(queries)
    result = {
        "encoder": index.encoder.name,
        "queries": len(queries),
        "questions": len(index.cards),
        "areas": len({c.area for c in index.cards}),
        "scenarios": len({c.scenario for c in index.cards}),
    }
    records = []
    for mode in ("bm25", "dense", "hybrid"):
        hits = []
        for query in queries:
            labels = {
                card.id for card in index.cards if card.id.startswith(query["id"] + "-")
            }
            assert len(labels) == 2
            t = perf_counter()
            ranked = [c["id"] for c in index.rank(query["profile"], mode, 10)]
            ms = (perf_counter() - t) * 1000
            pos = [i for i, k in enumerate(ranked, 1) if k in labels]
            hits.append(
                dict(
                    recall3=sum(i <= 3 for i in pos) / 2,
                    recall5=sum(i <= 5 for i in pos) / 2,
                    mrr10=1 / pos[0] if pos else 0,
                    ms=ms,
                )
            )
            records.append({"mode": mode, "id": query["id"], "top10": ranked})
        result[mode] = {k: round(mean(row[k] for row in hits), 6) for k in hits[0]}
        if paired:
            result[mode]["both_scenarios_at3"] = sum(
                a["recall3"] > 0 and b["recall3"] > 0
                for a, b in zip(hits[::2], hits[1::2], strict=True)
            )
    print(json.dumps(result, indent=2))
    return {"metrics": result, "rankings": records}


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--encoder", choices=["bge", "lsa"], default="bge")
    p.add_argument(
        "--paired",
        action="store_true",
        help="Two distinct problems sharing one project context",
    )
    p.add_argument("--output", type=Path)
    opt = p.parse_args()
    data = evaluate(opt.encoder, opt.paired)
    if opt.output:
        opt.output.write_text(
            json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
