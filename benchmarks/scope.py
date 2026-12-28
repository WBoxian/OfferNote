"""Post-hoc recovery-question diagnostic. File selection supplies extra information."""

import json
from pathlib import Path
from passages import BGE, Library, Layout, TEST, corpus, index, metrics

OUTPUT = Path(__file__).with_name("scope-results.json")


def summarize(docs, labels, results, selected):
    run = next(r for r in results["runs"] if r["method"] == "hybrid")
    cases = [
        (q, p)
        for q, p in zip(labels, run["top3"], strict=True)
        if q.field == "recovery"
    ]
    queries, baseline = zip(*cases, strict=True)
    if any(
        doc != q.doc
        for q, hits in zip(queries, selected, strict=True)
        for doc, _ in hits
    ):
        raise ValueError("source selection crossed the file boundary")
    return {
        "queries": len(cases),
        "any_hit_in_right_file": sum(
            any(doc == q.doc for doc, _ in hits) for q, hits in cases
        ),
        "unassisted": metrics(docs, queries, baseline, Layout(), "hybrid"),
        "correct_file_given": metrics(docs, queries, selected, Layout(), "hybrid"),
    }


def run():
    docs, _, test = corpus()
    model = BGE()
    results = json.loads(TEST.read_text(encoding="utf8"))
    if results["encoder"] != model.name:
        raise ValueError("wrong encoder")
    predictions = []
    for q in test:
        if q.field != "recovery":
            continue
        lib = Library([index(q.doc, docs[q.doc], model)], model)
        for pos, paragraph in enumerate(lib.parents):
            paragraph["ordinal"] = pos
        hits = lib.search(q.query, "hybrid")
        predictions.append([[hit["name"], hit["ordinal"]] for hit in hits])
    summary = summarize(docs, test, results, predictions)
    print(summary)
    OUTPUT.write_text(
        json.dumps(dict(summary, top3=predictions), indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    run()
