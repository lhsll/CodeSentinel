"""A tiny local HTTP server that emulates OpenAI-compatible, Anthropic and Ollama endpoints."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeLLMServer:
    def __init__(self) -> None:
        self.content: str = json.dumps({"summary": "ok", "findings": []})
        self.content_fn: Callable[[dict[str, Any], str], str] | None = None
        self.status_override: list[int] = []
        self.requests: list[dict[str, Any]] = []
        self.fail_times = 0
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self))
        self._server.daemon_threads = True
        self.port: int = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    # ---- lifecycle --------------------------------------------------------
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    # ---- urls -------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    @property
    def root_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    # ---- helpers ----------------------------------------------------------
    def set_json(self, payload: Any) -> None:
        self.content = json.dumps(payload)

    def set_findings(self, findings: list[dict[str, Any]], summary: str = "model summary") -> None:
        self.content_fn = None
        self.set_json({"summary": summary, "findings": findings})

    def requests_to(self, suffix: str) -> list[dict[str, Any]]:
        with self._lock:
            return [r for r in self.requests if r["path"].endswith(suffix)]

    def respond(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._lock:
            self.requests.append({"path": path, "body": body})
            override = self.status_override.pop(0) if self.status_override else None
        if override is not None and override >= 400:
            return override, {"error": {"message": f"forced status {override}"}}
        if self.fail_times > 0:
            with self._lock:
                self.fail_times -= 1
            return 503, {"error": {"message": "temporary failure"}}
        content = self.content_fn(body, path) if self.content_fn else self.content
        model = body.get("model", "fake-model")
        if path.endswith("/chat/completions"):
            return 200, {
                "id": "chatcmpl-fake",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            }
        if path.endswith("/messages"):
            return 200, {
                "id": "msg-fake",
                "model": model,
                "content": [{"type": "text", "text": content}],
                "usage": {"input_tokens": 12, "output_tokens": 8},
                "stop_reason": "end_turn",
            }
        if path.endswith("/api/chat"):
            return 200, {
                "model": model,
                "message": {"role": "assistant", "content": content},
                "prompt_eval_count": 12,
                "eval_count": 8,
                "done": True,
                "done_reason": "stop",
            }
        if path.endswith("/models"):
            return 200, {"data": [{"id": model}]}
        if path.endswith("/api/tags"):
            return 200, {"models": [{"name": model}]}
        return 404, {"error": "not found"}


def _make_handler(server: FakeLLMServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            status, payload = server.respond(self.path, {})
            self._send(status, payload)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                body = {}
            status, payload = server.respond(self.path, body)
            self._send(status, payload)

    return Handler
