import time

import httpx


class OllamaModel:
    def __init__(self, config, log):
        self.config, self.log = config, log
        self.client = httpx.Client(
            base_url=config["base_url"], timeout=config["timeout_s"], trust_env=False
        )

    def metadata(self):
        response = self.client.get("/api/tags")
        response.raise_for_status()
        for item in response.json()["models"]:
            if item["name"] == self.config["model"]:
                return {"model": item["name"], "digest": item["digest"]}
        raise ValueError("Configured model is not installed; no implicit pull or fallback")

    def require_capability(self, capability):
        response = self.client.post("/api/show", json={"model": self.config["model"]})
        response.raise_for_status()
        capabilities = response.json().get("capabilities", [])
        if capability not in capabilities:
            raise ValueError(f"Configured model does not advertise {capability} capability")
        return capabilities

    def chat(self, messages, tools):
        started = time.monotonic()
        usage = {"model": self.config["model"], "input_tokens": None, "output_tokens": None}
        try:
            response = self.client.post(
                "/api/chat",
                json={
                    "model": self.config["model"],
                    "messages": messages,
                    "tools": tools,
                    "stream": False,
                    "think": False,
                    "options": {
                        "temperature": 0,
                        "num_ctx": self.config["num_ctx"],
                        "num_predict": self.config["num_predict"],
                        **(
                            {"num_batch": self.config["num_batch"]}
                            if "num_batch" in self.config
                            else {}
                        ),
                    },
                },
            )
            response.raise_for_status()
            body = response.json()
            message = body["message"]
            # Never persist or forward hidden thinking.
            result = {"role": "assistant", "content": message.get("content", "")}
            if message.get("tool_calls"):
                result["tool_calls"] = message["tool_calls"]
            calls = message.get("tool_calls")
            reason = body.get("done_reason")
            usage.update(
                done_reason=reason
                if reason in ("stop", "length", "load", "unload", None)
                else "other",
                response_done=body.get("done") is True,
                tool_call_count=len(calls)
                if isinstance(calls, list)
                else 0
                if calls is None
                else None,
                content_present=bool(message.get("content")),
                output_at_limit=(
                    type(body.get("eval_count")) is int
                    and body["eval_count"] >= self.config["num_predict"]
                ),
                input_tokens=body.get("prompt_eval_count"),
                output_tokens=body.get("eval_count"),
                load_duration_ns=body.get("load_duration"),
            )
            return result
        except Exception as error:
            usage["error_type"] = type(error).__name__
            if isinstance(error, httpx.HTTPStatusError):
                usage["http_status"] = error.response.status_code
            raise
        finally:
            usage["elapsed_s"] = time.monotonic() - started
            self.log.usage(usage)

    def close(self):
        self.client.close()
