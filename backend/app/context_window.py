"""Extractive interview memory. Private text never goes into telemetry."""

from dataclasses import dataclass
import re


# Keep negations, ownership, numbers, named systems and unfinished checks intact.
ANCHOR = re.compile(
    r"\d|[A-Za-z]{2,}|未|没|不|只能|仅|负责|负责方|限制|边界|待|需要|仍|冲突|更正|改为|必须|不能|依赖|约定|例外|失败|相关方|「|《|“"
)


@dataclass
class History:
    entries: list
    omitted: list
    metrics: dict


def sentences(text):
    return [s for s in re.split(r"(?<=[。！？；\n])", text) if s.strip()]


def anchors(turn, evidence, short_clause):
    text = turn["answer"]
    clauses = sentences(text)
    if not clauses:
        return []
    required = [r["quote"] for r in evidence if r["turn_id"] == turn["turn_id"]]
    # First and last clauses preserve the setup and outstanding work.
    return list(
        dict.fromkeys(
            [
                clauses[0],
                # Terse decisions often have neither numbers nor words such as "负责".
                *(
                    s
                    for s in clauses[1:-1]
                    if len(s.strip()) <= short_clause or ANCHOR.search(s)
                ),
                clauses[-1],
                *required,
            ]
        )
    )


def extract(text, keep):
    """Merge exact source spans in source order, including overlapping quotations."""
    spans = []
    for clause in keep:
        pos = text.find(clause)
        if pos < 0:
            return text
        spans.append((pos, pos + len(clause)))
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return "\n[…]\n".join(text[a:b] for a, b in merged)


def compress(history, topic, *, threshold=1800, short_clause=24, marked=()):
    """Latest answer travels separately. Retain the preceding turn verbatim as well."""
    earlier = history[:-1]
    evidence = [*(topic or {}).get("evidence", []), *marked]
    before = sum(len(row["answer"]) for row in earlier)
    entries, omitted = [], []
    pins = restored = 0
    for i, turn in enumerate(earlier):
        text = turn["answer"]
        if before > threshold and i < len(earlier) - 1:
            keep = anchors(turn, evidence, short_clause)
            pins += len(keep)
            candidate = extract(text, keep)
            # Check the rendered excerpt, not just the list of extracted strings.
            if not candidate or any(
                part not in candidate or part not in text for part in keep
            ):
                restored += 1
            elif len(candidate) < len(text):
                text = candidate
                omitted.append(turn["turn_id"])
        entries.append({**turn, "answer": text})
    return History(
        entries,
        omitted,
        {
            "prior_chars": before,
            "sent_chars": sum(len(row["answer"]) for row in entries),
            "pinned": pins,
            "compressed": len(omitted),
            "restored": restored,
        },
    )
