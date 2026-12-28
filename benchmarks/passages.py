"""Fit on 40 synthetic development queries. Keep the locked file to run the unseen 120."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import statistics
import sys
import time

os.environ["OPENBLAS_NUM_THREADS"] = "1"
from manuals import corpus, RECORDS  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
from app.knowledge import Library, index  # noqa: E402
from app.passages import Layout, split_document  # noqa: E402
from app.retrieval import BGE  # noqa: E402

LOCK = HERE / "passage-tuning.json"
TEST = HERE / "passage-results.json"
BASELINE = Layout(128, 16, 448)


def structure(name):
    return name in ("hybrid", "dense", "bm25")


def compare_text(text, layout, position):
    # Control: same fix-sized child search but give each hit the same raw character
    # allowance as the chosen parent and no structural hints.
    start = position * (layout.size - layout.overlap)
    left = max(
        0, min(start - (layout.parent - layout.size) // 2, len(text) - layout.parent)
    )
    return text[left : left + layout.parent]


def contexts(docs, layout, name):
    values = {}
    for doc, text in docs.items():
        for p, part in enumerate(
            split_document(text, layout, structured=structure(name))
        ):
            values[doc, p] = (
                compare_text(text, layout, p) if name == "expanded" else part.text
            )
    return values


def rank_for(item, hits, texts):
    unseen = set(item.required)
    for k, (doc, p) in enumerate(hits, 1):
        if doc == item.doc:
            unseen = {span for span in unseen if span not in texts[doc, p]}
            if not unseen:
                return k
    return 0


def metrics(docs, labels, rows, layout, method):
    if len(rows) != len(labels):
        raise ValueError("Missing predictions")
    texts = contexts(docs, layout, method)
    ranks = []
    lengths = []
    fields = {}
    for item, hits in zip(labels, rows):
        keys = [(doc, p) for doc, p in hits]
        if len(keys) > 3 or len(keys) != len(set(keys)):
            raise ValueError("Invalid top K")
        position = rank_for(item, keys, texts)
        ranks.append(position)
        lengths.append(sum(len(texts[key]) for key in keys))
        fields.setdefault(item.field, [0, 0])
        fields[item.field][0] += int(position > 0)
        fields[item.field][1] += 1
    return dict(
        hits=sum(r > 0 for r in ranks),
        top1=ranks.count(1),
        n=len(ranks),
        mrr3=round(statistics.mean(1 / r if r else 0 for r in ranks), 5),
        mean_context_chars=round(statistics.mean(lengths), 1),
        by_field=fields,
    )


def experiment(docs, questions, model, embeddings, layout, method, retain=False):
    start = time.perf_counter()
    documents = [
        index(k, v, model, layout, structured=structure(method))
        for k, v in docs.items()
    ]
    lib = Library(documents, model)
    built = round((time.perf_counter() - start) * 1000)
    offset = {}
    for parent in lib.parents:
        name = parent["name"]
        parent["ordinal"] = offset[name] = offset.get(name, -1) + 1
    predictions = []
    elapsed = []
    for item in questions:
        begin = time.perf_counter()
        result = lib.search(
            item.query,
            method if structure(method) else "hybrid",
            embedding=embeddings[item.query],
        )
        elapsed.append((time.perf_counter() - begin) * 1000)
        predictions.append([[hit["name"], hit["ordinal"]] for hit in result])
    out = dict(
        layout=asdict(layout),
        method=method,
        parents=len(lib.parents),
        vectors=len(lib.ids),
        build_ms=built,
        rank_p50_ms=round(statistics.median(elapsed), 3),
        rank_p95_ms=round(
            statistics.quantiles(elapsed, n=100, method="inclusive")[94], 3
        ),
        **metrics(docs, questions, predictions, layout, method),
    )
    if retain:
        out["top3"] = predictions
    print(
        method,
        layout,
        out["hits"],
        out["mrr3"],
        out["vectors"],
        out["mean_context_chars"],
        flush=True,
    )
    return out


def quality(row):
    # Maximize exact evidence coverage, then reciprocal rank, minimize text and vectors on ties.
    return row["hits"], row["mrr3"], -row["mean_context_chars"], -row["vectors"]


def grid():
    for size in (64, 128, 192):
        for overlap in (0, size // 8, size // 4):
            for parent in (256, 448):
                yield Layout(size, overlap, parent)


def main(stage):
    docs, dev, test = corpus()
    questions = dev if stage == "tune" else test
    model = BGE()
    embeddings = {q.query: model.query(q.query) for q in questions}
    tests = dict(
        encoder=model.name,
        documents=len(docs),
        record_sha256=sha256(RECORDS.read_bytes()).hexdigest(),
        questions=len(questions),
    )
    if stage == "tune":
        results = [
            experiment(docs, dev, model, embeddings, layout, "hybrid")
            for layout in grid()
        ]
        tests.update(grid=results, chosen=max(results, key=quality)["layout"])
        print("Development selection", tests["chosen"])
        path = LOCK
    else:
        frozen = json.loads(LOCK.read_text(encoding="utf8"))
        assert frozen["record_sha256"] == tests["record_sha256"]
        assert frozen["encoder"] == model.name
        assert frozen["chosen"] == max(frozen["grid"], key=quality)["layout"]
        best = Layout(**frozen["chosen"])
        assert best == Layout(), (
            "Make the development selection the product default first."
        )
        tests["tuning_sha256"] = sha256(LOCK.read_bytes()).hexdigest()
        tests["runs"] = [
            experiment(docs, test, model, embeddings, layout, name, True)
            for name, layout in [
                ("flat", BASELINE),
                ("expanded", Layout(128, 16, best.parent)),
                ("bm25", best),
                ("dense", best),
                ("hybrid", best),
            ]
        ]
        path = TEST
    path.write_text(
        json.dumps(tests, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf8",
        newline="\n",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["tune", "test"])
    main(parser.parse_args().stage)
