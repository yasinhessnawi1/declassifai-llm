"""A minimal OpenAI-compatible chat endpoint over a Hugging Face model, localhost only.

It stands in for the self-hosted endpoint the service's `custom` advanced mode would call (vLLM, Ollama...):
POST /v1/chat/completions with system + user messages, greedy decoding (the service asks temperature 0.1),
`max_tokens` honoured, one request at a time. Thinking is switched off in the chat template (decided here, stated
in the report): a served non-thinking deployment. Every request is logged for the report.
"""

import threading
import time

from llm_models import generate


class Shim:
    def __init__(self, model, tok, thinking=False, port=8765):
        from fastapi import FastAPI
        import uvicorn

        self.model, self.tok, self.thinking, self.port = model, tok, thinking, port
        self.log = []
        self._lock = threading.Lock()
        app = FastAPI()

        @app.post("/v1/chat/completions")
        def chat(body: dict):
            with self._lock:
                t0 = time.perf_counter()
                text, ntok, cap = generate(self.model, self.tok, body["messages"], int(body.get("max_tokens") or 4096), thinking=self.thinking)
                self.log.append({"seconds": time.perf_counter() - t0, "completion_tokens": ntok, "finish_reason": "length" if cap else "stop", "think_in_output": "<think>" in text, "head": text[:200], "tail": text[-120:]})
            return {"id": "shim", "object": "chat.completion", "model": body.get("model", "shim"),
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "length" if cap else "stop"}],
                    "usage": {"completion_tokens": ntok}}

        cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self):
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                return
            time.sleep(0.1)
        raise RuntimeError("shim did not start")

    def stop(self):
        self.server.should_exit = True
