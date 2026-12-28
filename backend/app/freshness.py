"""Opt-in verification of a typed, public technical question. No workspace material is accepted."""

import os
import re
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from .operations import attach, check
from .store import now

DOMAINS = (
    "docs.python.org",
    "pypi.org",
    "fastapi.tiangolo.com",
    "docs.pydantic.dev",
    "redis.io",
    "www.postgresql.org",
    "docs.docker.com",
    "kubernetes.io",
    "developers.openai.com",
    "docs.tavily.com",
    "react.dev",
    "www.sqlite.org",
    "docs.langchain.com",
    "huggingface.co",
)
PRIVATE = re.compile(
    r"@|(?:\+?86[- ]?)?1[3-9](?:[ -]?\d){9}|(?:[A-Za-z]:)?[\\/]|"
    r"[\w.-]{32,}|(?:api.?key|password|token|bearer|secret)\s*(?:[=:]|\s+\S{10})|"
    r"身份证|家庭住址|联系方式|手机号|密钥|简历原文|(?:sk-|ghp_|tvly-)\S+",
    re.I | re.ASCII,
)
PACKAGE = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9._-]{0,69}[a-zA-Z0-9])?")
LIMIT = 5 * 1024 * 1024


def allowed(link):
    if not isinstance(link, str) or any(ord(c) < 33 or c == "\\" for c in link):
        return False
    try:
        url = urlsplit(link)
        return url.scheme == "https" and url.netloc.lower() in DOMAINS
    except ValueError:
        return False


def request(client, method, url, **options):
    check()
    with client.stream(method, url, **options) as response:
        if response.status_code == 429:
            raise HTTPException(
                429, "公开检索已限流。请稍后再试，或切换到 PyPI 核实包版本。"
            )
        if response.status_code == 404:
            raise HTTPException(404, "未找到对应资源。请检查包名或查询词。")
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes():
            check()
            if len(data) + len(block) > LIMIT:
                raise ValueError("oversized")
            data.extend(block)
        import json

        return json.loads(data)


def package(client, name):
    if not PACKAGE.fullmatch(name) or PRIVATE.search(name):
        raise HTTPException(422, "仅填写公开的 Python 包名，例如 fastapi。")
    raw = request(client, "GET", f"https://pypi.org/pypi/{name}/json")
    version = raw["info"]["version"]
    published = min(f["upload_time_iso_8601"] for f in raw["urls"])
    return [
        {
            "name": "PyPI · " + name,
            "url": f"https://pypi.org/project/{name}/",
            "kind": "release",
            "text": f"查询时 PyPI 展示的 {name} 版本为 {version}，该版本首个文件的上传时间为 {published}。",
        }
    ]


def docs(client, question, *, use_account=False):
    if (
        len(question) < 3
        or PRIVATE.search(question)
        or "\n" in question
        or "\r" in question
    ):
        raise HTTPException(
            422, "仅提交公开技术问题。请去除路径、联系方式、标识符及密钥。"
        )
    headers = {"X-Tavily-Access-Mode": "keyless"}
    if use_account:
        key = os.getenv("OFFERNOTE_TAVILY_API_KEY", "").strip()
        if not key:
            raise HTTPException(409, "尚未配置 Tavily 密钥，请使用免密检索。")
        headers = {"Authorization": f"Bearer {key}"}
    result = request(
        client,
        "POST",
        "https://api.tavily.com/search",
        headers=headers,
        json={
            "query": question,
            "search_depth": "basic",
            "include_domains": list(DOMAINS),
            "max_results": 5,
            "include_answer": False,
            "include_raw_content": False,
        },
    )
    out = {}
    for hit in result["results"]:
        href = hit.get("url")
        text = hit.get("content")
        if allowed(href) and isinstance(text, str) and text.strip():
            out[href] = {
                "name": str(hit.get("title") or urlsplit(href).hostname)[:150],
                "text": text.strip()[:850],
                "url": href,
                "kind": "documentation",
            }
    return list(out.values())[:3]


def verify(source, query, *, use_account=False):
    if use_account and source != "tavily":
        raise HTTPException(422, "仅官方文档搜索可使用 Tavily 账号。")
    try:
        with httpx.Client(
            timeout=httpx.Timeout(10, connect=4), follow_redirects=False
        ) as client:
            attach(client)
            results = (
                package(client, query)
                if source == "pypi"
                else docs(client, query, use_account=use_account)
            )
            check()
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
        RecursionError,
    ):
        check()
        raise HTTPException(
            502,
            "未取得可核对的公开资料。请稍后重试或亲自查阅官方文档，系统不会猜测当前版本。",
        ) from None
    return {"results": results, "mode": source, "checked_at": now()}
