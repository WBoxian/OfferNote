"""Local practice judge. Only an isolated Docker worker may compile or run submissions."""

import json
import random
import shutil
import subprocess
import threading
from time import perf_counter
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

IMAGE = "offernote-judge:1"
SLOT = threading.BoundedSemaphore(2)
PROBLEMS = {
    "peak": {
        "title": "高峰请求窗口",
        "tag": "滑动窗口",
        "prompt": "第一行给出 n、k，第二行给出 n 个整数。输出长度恰好为 k 的连续区间的最大和。数据可能全为负。",
        "example": "5 3\n-2 4 3 -1 2",
        "output": "6",
    },
    "trend": {
        "title": "持续增长区间",
        "tag": "线性扫描",
        "prompt": "第一行给出 n，第二行给出 n 个整数。输出最长连续非递减区间的长度。相等的数可以相邻。",
        "example": "6\n1 1 4 2 3 0",
        "output": "3",
    },
    "unique": {
        "title": "不重复的浏览序列",
        "tag": "哈希表",
        "prompt": "第一行给出 n，第二行给出 n 个笔记编号。输出不含重复编号的最长连续区间长度。",
        "example": "6\n1 3 1 2 3 4",
        "output": "4",
    },
}


class Submission(BaseModel):
    problem: Literal["peak", "trend", "unique"]
    language: Literal["python", "javascript", "java", "cpp"]
    source: str = Field(min_length=1, max_length=16000)
    seed: int | None = Field(default=None, strict=True, ge=0, lt=2**31)


def solve(problem, nums, k):
    if problem == "peak":
        best = value = sum(nums[:k])
        for pos in range(k, len(nums)):
            value += nums[pos] - nums[pos - k]
            best = max(best, value)
        return best
    if problem == "trend":
        run = best = 1
        for left, right in zip(nums, nums[1:]):
            run = run + 1 if left <= right else 1
            best = max(best, run)
        return best
    seen = {}
    start = best = 0
    for i, v in enumerate(nums):
        start = max(start, seen.get(v, -1) + 1)
        seen[v] = i
        best = max(best, i - start + 1)
    return best


def cases(problem, seed):
    sample = PROBLEMS[problem]
    yield sample["example"], sample["output"], "sample"
    rng = random.Random(seed)
    for nums, k in (([-4], 1), ([-5, -1, -9, -2], 2), ([2, 2, 2], 3)):
        yield encode(problem, nums, k), str(solve(problem, nums, k)), "edge"
    for n in (7, 10, 16, 29, 50, 91, 128, 300, 20000):
        nums = [rng.randrange(-30, 31) for _ in range(n)]
        k = rng.randint(1, n)
        yield (
            encode(problem, nums, k),
            str(solve(problem, nums, k)),
            ("stress" if n == 20000 else "random"),
        )


def encode(problem, nums, k):
    header = f"{len(nums)} {k}" if problem == "peak" else str(len(nums))
    return header + "\n" + " ".join(map(str, nums))


def worker(body, inputs):
    docker = shutil.which("docker")
    if not docker:
        raise HTTPException(503, "未检测到 Docker，请按 README 安装并构建判题镜像。")
    name = "offernote-" + uuid4().hex
    args = [
        docker,
        "run",
        "--name",
        name,
        "--rm",
        "--pull=never",
        "-i",
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,exec,nosuid,nodev,size=96m,mode=1777",
        "--user=65534:65534",
        "--cpus=1",
        "--pids-limit=64",
        "--memory=384m",
        "--memory-swap=384m",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--log-driver=none",
        IMAGE,
    ]
    payload = {
        "language": body.language,
        "source": body.source,
        "inputs": [t + "\n" for t in inputs],
    }
    try:
        p = subprocess.run(
            args, input=json.dumps(payload).encode(), capture_output=True, timeout=34
        )
        if p.returncode:
            failure = p.stderr.lower()
            if b"pipe" in failure and (
                b"access is denied" in failure or "拒绝访问".encode() in failure
            ):
                raise HTTPException(
                    503,
                    "当前后端无法访问 Docker Desktop 管道。请核对运行环境，或在已启用 Docker 集成的 WSL 中运行后端。",
                )
            if b"no such image" in failure:
                raise HTTPException(
                    503,
                    "缺少判题镜像，请在项目根目录执行 docker build -t offernote-judge:1 judge。",
                )
            raise HTTPException(
                503,
                "判题容器不可用或超出资源限制。检查 Docker 和 offernote-judge:1 镜像。",
            )
        return json.loads(p.stdout)
    except subprocess.TimeoutExpired:
        try:
            stopped = subprocess.run(
                [docker, "rm", "-f", name], capture_output=True, timeout=8
            )
        except (subprocess.TimeoutExpired, OSError):
            stopped = None
        if stopped and not stopped.returncode:
            raise HTTPException(504, "本次运行已超时，判题容器已停止。") from None
        raise HTTPException(
            504, f"判题超时，无法确认容器 {name} 是否已停止。请检查 Docker。"
        ) from None
    except (ValueError, OSError):
        raise HTTPException(503, "无法读取判题结果。") from None


def grade(body):
    seed = (
        body.seed if body.seed is not None else random.SystemRandom().randrange(2**31)
    )
    suite = list(cases(body.problem, seed))
    start = perf_counter()
    if not SLOT.acquire(blocking=False):
        raise HTTPException(429, "判题队列已满，请稍后重试。")
    try:
        data = worker(body, [item[0] for item in suite])
    finally:
        SLOT.release()
    result = dict(
        problem=body.problem,
        language=body.language,
        passed=0,
        total=len(suite),
        seed=seed,
        ms=round((perf_counter() - start) * 1000),
        verdict="runtime_error",
    )
    if data.get("build_error"):
        return {
            **result,
            "verdict": "compile_error",
            "message": data["build_error"][:500],
        }
    for record, (sample, expected, kind) in zip(data.get("results", []), suite):
        if record["status"] != "ok":
            return {
                **result,
                "verdict": record["status"],
                "message": record["error"][:500],
            }
        if record["stdout"].split() != expected.split():
            return {
                **result,
                "verdict": "wrong_answer",
                "input": sample[:320],
                "truncated": len(sample) > 320,
                "expected": expected,
                "actual": record["stdout"][:160],
                "case_kind": kind,
            }
        result["passed"] += 1
        if kind == "stress":
            result["stress_ms"] = record["ms"]
    if result["passed"] == len(suite):
        result["verdict"] = "accepted"
    return result
