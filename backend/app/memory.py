"""Workspace-scoped follow-up cards derived from *answered* interview turns."""

from collections import Counter
import re
from .retrieval import bank, tokenize


def signals(answer):
    return set(tokenize(answer[:1200]))


def collect(workspace, session):
    if session.get("demonstration"):
        return []
    nodes = {}
    shown = Counter()
    used = Counter()
    ratings = {}
    for prior in workspace.get("sessions", []):
        if (
            prior.get("status") != "completed"
            or prior.get("demonstration")
            or prior.get("workspace_id") != workspace["id"]
            or prior.get("material_fingerprint") != session["material_fingerprint"]
            or prior.get("mode") != session["mode"]
        ):
            continue
        for event in prior.get("trace", []):
            if event.get("exposed"):
                shown[event["exposed"]] += 1
            if event.get("reused"):
                used[event["reused"]] += 1
        turns = prior["turns"]
        for before, after in zip(turns, turns[1:]):
            prev, q = before["question"], after["question"]
            if not q.get("follow_up_depth") or q["topic_id"] != prev["topic_id"]:
                continue
            key = q.get("origin_id") or q["id"]
            vote = prior.get("feedback", {}).get(q["id"])
            if vote:
                ratings[key] = vote
            if not q.get("origin_id"):
                nodes[key] = {
                    "id": key,
                    "topic": q["topic"],
                    "depth": q["follow_up_depth"],
                    "intent": q["intent"],
                    "text": q["text"],
                    "criteria": q["criteria"],
                    "prompt": prev["text"],
                    "trigger_text": before["answer"][:600],
                    "trigger": sorted(signals(before["answer"]))[:160],
                }
    cards = []
    for key, node in nodes.items():
        exposure = shown[key]
        # Small-sample cards stay available, but automatic adoption requires affirmative feedback.
        if ratings.get(key) == "dismiss" or (
            exposure >= 5 and used[key] / exposure < 0.2
        ):
            continue
        cards.append(
            {
                **node,
                "approved": ratings.get(key) == "keep",
                "shown": exposure,
                "used": used[key],
            }
        )
    cards.sort(
        key=lambda c: (c["approved"], (c["used"] + 1) / (c["shown"] + 2)), reverse=True
    )
    return cards[:48]


def candidate(session, *, semantic=True):
    if not session.get("memory") or not session["turns"]:
        return None, None
    turn = session["turns"][-1]
    q = turn["question"]
    if re.search(
        r"没[有做接学参看]|不[会懂清知熟]|不太|不了解|答不上|换[个题]|只负责|到这里|不能|无法|同事负责|不是我|不是由我|只参加|使用方|只能靠猜|给不出来|平台组完成|don't know|no idea",
        turn["answer"],
        re.I,
    ):
        return None, None
    terms = signals(turn["answer"])
    asked = {row["text"] for row in session["questions"]}

    def sim(card):
        tokens = set(card["trigger"])
        return len(terms & tokens) / max(len(terms | tokens), 1)

    available = [
        c
        for c in session["memory"]
        if c["topic"] == q["topic"]
        and c["depth"] == q.get("follow_up_depth", 0) + 1
        and c["text"] not in asked
    ]
    if not available or len(terms) < 4:
        return None, None
    ranked = sorted(((sim(c), c) for c in available), key=lambda x: x[0], reverse=True)
    eligible = [
        (score, c)
        for score, c in ranked
        if c["approved"] and score >= 0.12 and c.get("prompt")
    ]
    for score, c in eligible:
        if score >= 0.55 and c["prompt"] == q["text"]:
            return c["id"], c
    if semantic and eligible and bank().encoder.name.startswith("bge"):
        # Never send private answer text to an embedding service. Compare question and trigger
        # independently: a generic answer must not pull in an unrelated question.
        pairs = eligible[:5]
        texts = [q["text"], turn["answer"][:600]]
        for _, card in pairs:
            texts.extend([card["prompt"], card["trigger_text"]])
        from .retrieval import encode_local, EncodingError

        try:
            vectors = encode_local(bank().encoder.encode, texts)
        except EncodingError:
            return None, None
        matches = []
        for i, (score, c) in enumerate(pairs, 1):
            prompt = vectors[0] @ vectors[2 * i]
            trigger = vectors[1] @ vectors[2 * i + 1]
            if prompt >= 0.85 and trigger >= 0.84:
                matches.append((float(trigger) + 0.1 * score, c))
        if matches:
            best = max(matches, key=lambda m: m[0])[1]
            return best["id"], best
    score, best = ranked[0]
    return (best["id"], None) if score >= 0.2 else (None, None)
