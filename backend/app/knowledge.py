"""Local file indexing and retrieval. Search never calls a remote language model."""

from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json
from threading import BoundedSemaphore
from time import perf_counter

import numpy as np
from .files import extract_text
from .passages import Layout, child_texts, split_document
from .retrieval import BGE, BM25, EncodingError, bank, encode_local, fuse, tokenize
from .store import Conflict
from .operations import committing

MAX_FILES = 8
MAX_WINDOWS = 600
BUILD_SLOTS = BoundedSemaphore(1)
DEFAULT = Layout()


def encoder():
    local = bank().encoder
    return local if isinstance(local, BGE) else None


@dataclass
class Document:
    name: str
    parents: list
    children: list
    counts: list
    vectors: np.ndarray | None


def index(name, text, model, layout=DEFAULT, *, structured=True):
    parents = split_document(text, layout, structured=structured)
    if not parents:
        raise ValueError("未找到可索引的段落。请在标题下添加正文。")
    children = [
        (i, window) for i, p in enumerate(parents) for window in child_texts(p, layout)
    ]
    if len(children) > MAX_WINDOWS:
        raise ValueError("此文件的分段过多，请按章节拆分后上传。")
    texts = [x[1] for x in children]
    return Document(
        name,
        [asdict(p) for p in parents],
        [x[0] for x in children],
        [Counter(tokenize(x)) for x in texts],
        encode_local(model.encode, texts).astype("<f4") if model is not None else None,
    )


class Library:
    def __init__(self, documents, model):
        self.model = model if all(d.vectors is not None for d in documents) else None
        self.parents = []
        self.mapping = []
        counts = []
        for doc in documents:
            self.mapping.extend(len(self.parents) + i for i in doc.children)
            self.parents.extend(dict(p, name=doc.name) for p in doc.parents)
            counts.extend(doc.counts)
        self.ids = list(range(len(counts)))
        self.lexical = BM25(counts) if counts else None
        self.vectors = (
            np.vstack([d.vectors for d in documents]) if self.model and counts else None
        )

    def search(self, q, mode="hybrid", limit=3, *, embedding=None):
        if not self.ids or not q.strip():
            return []
        sparse = self.lexical(q) if mode != "dense" else None
        dense = None
        if self.model and mode != "bm25":
            vector = (
                encode_local(self.model.query, q) if embedding is None else embedding
            )
            dense = self.vectors @ vector
        ranked = fuse(self.ids, sparse, dense, 30)
        hits = {}
        for i, ranks, score in ranked:
            parent = self.mapping[i]
            if parent not in hits:
                hits[parent] = dict(self.parents[parent], ranks=ranks, score=score)
            if len(hits) >= limit:
                break
        return list(hits.values())


def describe(store, wid):
    store.get(wid)
    with store.connect() as con:
        return [
            dict(row)
            for row in con.execute(
                "SELECT id, name, encoder, parents, children FROM sources WHERE wid=? ORDER BY name",
                (wid,),
            )
        ]


def ingest(store, wid, name, content):
    store.get(wid)
    if not BUILD_SLOTS.acquire(blocking=False):
        raise Conflict("另一份资料正在建索引，请稍后重试。")
    try:
        text = extract_text(name, content, structured=True)
        model = encoder()
        try:
            doc = index(name, text, model)
        except EncodingError:
            model = None
            doc = index(name, text, None)
        version = model.name if model else "bm25"
        key = hashlib.sha256((version + str(DEFAULT) + text).encode()).hexdigest()
        body = json.dumps(
            [doc.parents, doc.children, doc.counts],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        with committing(), store.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if not con.execute(
                "SELECT 1 FROM workspaces WHERE id=?", (wid,)
            ).fetchone():
                raise KeyError(wid)
            known = con.execute(
                "SELECT id,name FROM sources WHERE wid=?", (wid,)
            ).fetchall()
            if any(x["id"] == key for x in known):
                return
            if any(x["name"] == name for x in known):
                raise Conflict("同名文件已存在。请改名或移除旧版本后重新上传。")
            if len(known) >= MAX_FILES:
                raise Conflict(f"每个工作区最多保存 {MAX_FILES} 份项目资料。")
            con.execute(
                "INSERT INTO sources(wid,id,name,encoder,parents,children,body,vectors) VALUES (?,?,?,?,?,?,?,?)",
                (
                    wid,
                    key,
                    name,
                    version,
                    len(doc.parents),
                    len(doc.children),
                    body,
                    doc.vectors.tobytes() if doc.vectors is not None else None,
                ),
            )
    finally:
        BUILD_SLOTS.release()


def search(store, wid, q, mode, source_id=None):
    store.get(wid)
    start = perf_counter()
    documents = []
    with store.connect() as con:
        rows = con.execute(
            "SELECT * FROM sources WHERE wid=? AND (? IS NULL OR id=?) ORDER BY name",
            (wid, source_id, source_id),
        ).fetchall()
    if source_id and not rows:
        raise Conflict("所选资料已失效，请重新选择可用资料。")
    model = encoder() if rows and mode != "bm25" else None
    for row in rows:
        parents, children, counts = json.loads(row["body"])
        vectors = None
        if model and row["encoder"] == model.name and row["vectors"]:
            vectors = np.frombuffer(row["vectors"], dtype="<f4").reshape(
                len(children), -1
            )
        documents.append(
            Document(
                row["name"], parents, children, [Counter(c) for c in counts], vectors
            )
        )
    library = Library(documents, model)
    if mode == "dense" and not library.model:
        raise Conflict("纯向量查询需要本地 BGE 权重和完整的向量索引。")
    actual = mode if library.model else "bm25"
    try:
        hits = library.search(q, actual)
    except EncodingError:
        if mode != "hybrid":
            raise
        actual = "bm25"
        hits = library.search(q, actual)
    stamp = hashlib.sha256(
        json.dumps([q, actual, source_id, hits], sort_keys=True).encode()
    ).hexdigest()
    return dict(
        results=hits,
        stamp=stamp,
        mode=actual,
        encoder=library.model.name if actual != "bm25" else "bm25",
        ms=round((perf_counter() - start) * 1000, 2),
    )


def confirmed(store, wid, selection):
    bundle = search(store, wid, selection.q, selection.mode, selection.source_id)
    if bundle["stamp"] != selection.stamp or not bundle["results"]:
        raise Conflict("项目资料或问题已变更，请重新检索并确认要发送的片段。")
    return bundle
