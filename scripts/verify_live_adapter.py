"""真实 LangChain / LangGraph 与本机模拟模型服务。验证协议，不评估模型效果。"""

import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from mock_provider import Handler, verify


if __name__ == "__main__":
    with (
        TemporaryDirectory(prefix="offernote-adapter-") as tmp,
        ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
    ):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        os.environ.update(
            OFFERNOTE_API_KEY="local-test-key",
            OFFERNOTE_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
            OFFERNOTE_REDIS_URL="",
            OFFERNOTE_DB=str(Path(tmp) / "startup.sqlite3"),
        )
        try:
            for model in ("local-check", "gpt-6-luna"):
                os.environ["OFFERNOTE_MODEL"] = model
                print("Loopback model fixture", model)
                verify()
        finally:
            server.shutdown()
            thread.join()
