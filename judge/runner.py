"""Unprivileged, isolated container worker. Expected answers stay in the supervisor."""

import json
import os
import resource
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


LANGUAGES = {
    "python": ("main.py", [], ["python3", "-I", "main.py"]),
    "javascript": ("main.js", [], ["node", "--max-old-space-size=128", "main.js"]),
    "cpp": (
        "main.cpp",
        ["g++", "-std=c++17", "-O2", "-pipe", "main.cpp", "-o", "main"],
        ["./main"],
    ),
    "java": (
        "Main.java",
        ["javac", "-J-Xmx160m", "-encoding", "UTF-8", "Main.java"],
        [
            "java",
            "-Xmx128m",
            "-Xss512k",
            "-XX:ActiveProcessorCount=1",
            "-XX:-UsePerfData",
            "Main",
        ],
    ),
}
MAX_OUTPUT = 8192


def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024**2, 16 * 1024**2))
    resource.setrlimit(resource.RLIMIT_NOFILE, (80, 80))


def execute(cmd, content, timeout):
    start = time.perf_counter()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=err,
            start_new_session=True,
            preexec_fn=limits,
        )
        status = "ok"
        try:
            p.communicate(content.encode(), timeout=timeout)
            if p.returncode:
                status = "runtime_error"
        except subprocess.TimeoutExpired:
            status = "time_limit"
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        ms = round(1000 * (time.perf_counter() - start), 2)
        out.seek(0)
        data = out.read(MAX_OUTPUT + 1)
        err.seek(0)
        if len(data) > MAX_OUTPUT:
            status = "output_limit"
        return {
            "status": status,
            "ms": ms,
            "stdout": data[:MAX_OUTPUT].decode("utf-8", "replace"),
            "error": err.read(500).decode("utf-8", "replace"),
        }


def run(request):
    filename, compile_cmd, cmd = LANGUAGES[request["language"]]
    Path(filename).write_text(request["source"], encoding="utf8")
    if compile_cmd:
        build = execute(compile_cmd, "", 10)
        if build["status"] != "ok":
            return {"build_error": build["error"] or build["status"]}
    results = []
    for value in request["inputs"]:
        result = execute(cmd, value, 2)
        results.append(result)
        if result["status"] != "ok":
            break
    return {"results": results}


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=True))
