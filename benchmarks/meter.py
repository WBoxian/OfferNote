"""Preauthorise requests in integer nanodollars with one ledger for all live suites."""

import json
from pathlib import Path
import sys
from threading import Lock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pricing import BASE_URL, BILLION, MODEL, charge  # noqa: E402
from app.prompts import PROMPT_VERSION  # noqa: E402

FOLDER = Path(__file__).resolve().parents[1] / "data" / "eval" / MODEL
RUN_FOLDER = FOLDER / PROMPT_VERSION


class Meter:
    def __init__(self, path, usd):
        self.path = path
        self.limit = int(usd * BILLION)
        self.lock = Lock()
        self.spent = 0
        self.stop = False
        self.hard_stop = False
        self.network_failure = False
        self.samples = []
        self.raw_calls = []
        self.scope = "setup"
        if path.exists():
            ledger = {}
            for line in path.read_text(encoding="utf8").splitlines():
                item = json.loads(line)
                ledger[item["id"]] = item["cost"]
            self.spent = sum(ledger.values())

    def record(self, data):
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(data, separators=(",", ":")) + "\n")

    def request(self, create, client, kwargs):
        if (
            str(client._client.base_url).rstrip("/") != BASE_URL
            or kwargs["model"] != MODEL
            or kwargs.get("stream")
        ):
            raise ValueError("Unexpected provider or request type")
        # The request contains only text, tools and encrypted continuation items.
        size = (
            len(
                json.dumps(
                    kwargs, ensure_ascii=False, default=lambda x: x.model_dump()
                ).encode()
            )
            + 4096
        )
        if (
            size > 272000
            or kwargs.get("service_tier", "default") != "default"
            or kwargs.get("prompt_cache_options")
        ):
            raise ValueError("Expected a short, standard request with default caching")
        reserve = charge(size, 0, kwargs["max_output_tokens"], size)
        token = uuid4().hex
        with self.lock:
            if self.spent + reserve > self.limit:
                self.hard_stop = True
            if self.hard_stop or self.stop:
                self.stop = True
                raise RuntimeError("Budget exhausted")
            self.record(
                {"id": token, "scope": self.scope, "cost": reserve, "state": "hold"}
            )
            self.spent += reserve
        try:
            r = create(client, **kwargs)
            if not r.model.startswith(MODEL) or not r.usage:
                raise ValueError("Unexpected response")
            usage = [
                r.usage.input_tokens,
                r.usage.input_tokens_details.cached_tokens,
                r.usage.output_tokens,
                getattr(r.usage.input_tokens_details, "cache_write_tokens", 0),
            ]
            amount = charge(*usage)
            with self.lock:
                self.record(
                    {
                        "id": token,
                        "scope": self.scope,
                        "cost": amount,
                        "state": "settled",
                        "usage": usage,
                    }
                )
                self.spent += amount - reserve
                self.samples.append(usage)
                # Kept in memory just long enough to check the raw arguments against the session.
                self.raw_calls.extend(
                    (item.name, item.arguments)
                    for item in r.output
                    if item.type == "function_call"
                )
            return r
        except Exception as exc:
            # Unknown spend remains reserved, never silently retry a billable request.
            with self.lock:
                self.stop = True
                if type(exc).__name__ in ("APIConnectionError", "APITimeoutError"):
                    self.network_failure = True
                else:
                    self.hard_stop = True
            print(
                "Stopped:",
                type(exc).__name__,
                getattr(exc, "status_code", None),
                getattr(exc, "code", None),
                file=sys.stderr,
                flush=True,
            )
            raise

    def install(self):
        from openai.resources.responses import Responses

        original = Responses.create

        def guarded(client, **kwargs):
            return self.request(original, client, kwargs)

        Responses.create = guarded
