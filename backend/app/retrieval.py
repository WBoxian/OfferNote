"""Offline, workspace-independent question retrieval. No candidates contain private material."""

import csv
import logging
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from functools import lru_cache
from importlib.util import find_spec
from math import log
from pathlib import Path
import re
from threading import Lock
from time import perf_counter

import numpy as np

CATALOG = Path(__file__).with_name("questions.psv")
MODEL = CATALOG.parents[2] / "data" / "bge-small-zh-v1.5"


class EncodingError(RuntimeError):
    pass


def encode_local(fn, value):
    try:
        return fn(value)
    except Exception as exc:
        # Normalize native ONNX, tokenizer and BLAS exceptions at the model boundary.
        logging.getLogger(__name__).warning(
            "local encoding failed (%s)", type(exc).__name__
        )
        raise EncodingError(
            "本地向量计算失败，请检查模型文件，或选用关键词查询。"
        ) from None


@dataclass(frozen=True)
class Card:
    id: str
    area: str
    scenario: str
    anchors: str
    intent: str
    text: str

    @property
    def document(self):
        return f"{self.area} {self.scenario} {self.anchors} {self.intent} {self.text}"


def cards(path=CATALOG):
    with path.open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source, delimiter="|"):
            for column, intent in (("implementation", "实现"), ("validation", "验证")):
                yield Card(
                    row["id"] + "-" + column[0],
                    row["area"],
                    row["scenario"],
                    row["anchors"],
                    intent,
                    row[column],
                )


def tokenize(text):
    # Keep identifiers such as HNSW intact and avoid a server-side segmentation service.
    for token in re.findall(r"[a-z0-9][a-z0-9_.+#@-]*|[\u3400-\u9fff]+", text.lower()):
        if token[0].isascii() or len(token) == 1:
            yield token
        else:
            yield from (token[i : i + 2] for i in range(len(token) - 1))


def unit(matrix):
    return matrix / np.maximum(np.linalg.norm(matrix, axis=-1, keepdims=True), 1e-9)


class BGE:
    name = "bge-small-zh-v1.5-int8"

    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.model = ort.InferenceSession(
            str(MODEL / "model_quantized.onnx"),
            opts,
            providers=["CPUExecutionProvider"],
        )

    def encode(self, texts):
        vectors = []
        for start in range(0, len(texts), 16):
            enc = self.tokenizer.encode_batch(texts[start : start + 16])
            inputs = {
                k: np.asarray([getattr(e, attr) for e in enc], dtype=np.int64)
                for k, attr in (
                    ("input_ids", "ids"),
                    ("attention_mask", "attention_mask"),
                    ("token_type_ids", "type_ids"),
                )
            }
            vectors.append(self.model.run(None, inputs)[0][:, 0, :])
        return unit(np.concatenate(vectors))

    def query(self, text):
        return self.encode(["为这个句子生成表示以用于检索相关文章：" + text])[0]


class LatentIndex:
    """Small local LSA fallback for installations without downloaded model weights."""

    name = "lsa-64"

    def __init__(self, docs):
        frequencies = [Counter(tokenize(x)) for x in docs]
        df = Counter(k for counts in frequencies for k in counts)
        self.vocab = {
            word: (i, log((1 + len(docs)) / (1 + freq)) + 1)
            for i, (word, freq) in enumerate(df.items())
        }
        matrix = np.stack([self.features(row) for row in frequencies])
        _, proj = np.linalg.eigh(matrix @ matrix.T)
        self.basis = unit(proj[:, -64:].T @ matrix)
        self.vectors = unit(matrix @ self.basis.T)

    def features(self, counts):
        out = np.zeros(len(self.vocab), dtype=np.float32)
        for word, tf in counts.items():
            if word in self.vocab:
                i, idf = self.vocab[word]
                out[i] = (1 + log(tf)) * idf
        return unit(out)

    def query(self, text):
        return unit(self.features(Counter(tokenize(text))) @ self.basis.T)


class BM25:
    def __init__(self, terms):
        self.terms = terms
        self.length = np.asarray([sum(d.values()) for d in terms])
        self.avg = max(1.0, float(self.length.mean()))
        self.df = Counter(t for d in terms for t in d)

    def __call__(self, text):
        terms = {
            word: log(
                1 + (len(self.terms) - self.df[word] + 0.5) / (self.df[word] + 0.5)
            )
            for word in set(tokenize(text))
            if word in self.df
        }
        scores = []
        for counts, length in zip(self.terms, self.length):
            norm = 1.2 * (0.25 + 0.75 * length / self.avg)
            scores.append(
                sum(
                    idf * 2.2 * counts[w] / (counts[w] + norm)
                    for w, idf in terms.items()
                    if counts[w]
                )
            )
        return np.array(scores)


def fuse(ids, sparse, dense, limit, exclude=()):
    # Reciprocal rank fusion over bounded lists. Never fuse incomparable raw scores.
    votes = defaultdict(float)
    ranks = defaultdict(dict)
    for label, scores in (("bm25", sparse), ("dense", dense)):
        if scores is None:
            continue
        for pos, i in enumerate(
            np.argsort(-scores, kind="stable")[: max(30, limit)], 1
        ):
            if scores[i] <= 0 or ids[i] in exclude:
                continue
            votes[i] += 1 / (20 + pos)
            ranks[i][label] = pos
    order = sorted(votes, key=lambda i: (-votes[i], ids[i]))
    return [(i, ranks[i], round(votes[i], 6)) for i in order[:limit]]


class QuestionBank:
    def __init__(self, kind="auto"):
        self.cards = list(cards())
        docs = [c.document for c in self.cards]
        if len(set(c.text for c in self.cards)) != len(docs):
            raise ValueError("Duplicate question")
        self.bm25 = BM25([Counter(tokenize(doc)) for doc in docs])
        if (
            kind == "bge"
            or kind == "auto"
            and all(find_spec(name) for name in ("onnxruntime", "tokenizers"))
            and all(
                (MODEL / file).is_file()
                for file in ("tokenizer.json", "model_quantized.onnx")
            )
        ):
            try:
                self.encoder = BGE()
                self.vectors = encode_local(self.encoder.encode, docs)
                return
            except Exception:
                if kind != "auto":
                    raise
                logging.getLogger(__name__).warning(
                    "BGE unavailable, falling back to LSA"
                )
        self.encoder = LatentIndex(docs)
        self.vectors = self.encoder.vectors

    def rank(self, text, mode="hybrid", limit=5, exclude=()):
        query = text.strip()[:1800]
        if not query:
            return []
        sparse = self.bm25(query) if mode != "dense" else None
        dense = (
            self.vectors @ encode_local(self.encoder.query, query)
            if mode != "bm25"
            else None
        )
        ranked = fuse([c.id for c in self.cards], sparse, dense, limit, exclude)
        return [
            {**asdict(self.cards[i]), "ranks": ranks, "score": score}
            for i, ranks, score in ranked
        ]

    def search(self, text, limit=5, mode="hybrid"):
        start = perf_counter()
        try:
            results = self.rank(text, mode, limit)
        except EncodingError:
            if mode != "hybrid":
                raise
            mode = "bm25"
            results = self.rank(text, mode, limit)
        return {
            "total": len(self.cards),
            "areas": len({x.area for x in self.cards}),
            "scenarios": len({x.scenario for x in self.cards}),
            "encoder": self.encoder.name,
            "mode": mode,
            "results": results,
            "ms": round((perf_counter() - start) * 1000, 2),
        }


_load_lock = Lock()


@lru_cache(maxsize=1)
def _load_bank():
    return QuestionBank()


def bank():
    with _load_lock:
        return _load_bank()


def practice_question(text, options, used=()):
    """For flows without an LLM reranker, require literal support for a practice prompt."""
    query = text.casefold()
    terms = set(re.findall(r"[a-z][a-z0-9+#.]*", query))

    def relevance(card):
        hits = 0
        for marker in [card["scenario"], card["area"], *card["anchors"].split()]:
            term = marker.casefold()
            if term.isascii():
                if term.split("@")[0] in terms:
                    hits += 2
            elif len(term) > 1 and term in query:
                hits += 1
        return hits, card["score"]

    matches = [c for c in options if c["id"] not in used and relevance(c)[0]]
    return max(matches, key=relevance, default=None)


def plan_topics(session, workspace):
    """Freeze retrieved IDs per topic. Prefer unused cards while retaining a cold-start fallback."""
    index = bank()
    analysis = session["snapshot"]["analysis"]
    prior = {
        q.get("card_id")
        for s in workspace.get("sessions", [])
        for q in s.get("questions", [])
    }
    selected = set()
    plan = {}
    fallback = []
    for topic in session["topics"]:
        parts = [topic["title"]]
        parts.extend(
            c["quote"] for c in analysis["claims"] if c["id"] in topic["claim_ids"]
        )
        parts.extend(
            r["requirement_quote"]
            for r in analysis["requirements"]
            if r["topic"] == topic["title"]
        )
        if len(parts) < 3:
            parts.append(workspace["job"][:300])
        query = " ".join(parts)
        try:
            options = index.rank(query, limit=10, exclude=selected)
        except EncodingError:
            fallback.append(topic["id"])
            options = index.rank(query, mode="bm25", limit=10, exclude=selected)
        options.sort(key=lambda c: c["id"] in prior)
        choices = []
        for card in options:
            if any(card["scenario"] == q["scenario"] for q in choices):
                continue
            choices.append(card)
            selected.add(card["id"])
            if len(choices) == 3:
                break
        plan[topic["id"]] = choices
    return {"encoder": index.encoder.name, "candidates": plan, "lexical_only": fallback}
