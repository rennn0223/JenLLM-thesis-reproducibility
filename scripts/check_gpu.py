"""Replay a fixed request against Ollama; optional cold trials unload the selected model.

GPU completion and tool-schema validity are separate results. Never executes model tools.
"""

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
from jsonschema import ValidationError, validate


def summarize_response(response):
    body = response.json()
    result = {
        "http_status": response.status_code,
        "cuda_illegal_access": "illegal memory access" in str(body.get("error", "")).lower(),
        "completed": response.is_success and body.get("done") is True,
    }
    if response.is_success:
        result.update({key: body.get(key) for key in (
            "prompt_eval_count", "eval_count", "done_reason", "load_duration")})
        # Assistant text, thinking and server error bodies are excluded.
        # The caller validates tool arguments in memory and removes them before recording.
        result["tool_calls"] = body.get("message", {}).get("tool_calls", [])
    return result


def schema_valid(calls, tools):
    if not tools:
        return None
    if len(calls) != 1:
        return False
    function = calls[0].get("function", {})
    schema = next((tool["function"]["parameters"] for tool in tools
                   if tool["function"]["name"] == function.get("name")), None)
    if schema is None:
        return False
    try:
        validate(function.get("arguments"), schema)
    except ValidationError:
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", default="docs/evidence/gpu-cold-start/original-request.json")
    parser.add_argument("--base-url", default="http://127.0.0.1:11439")
    parser.add_argument("--output", required=True, help="New result file; existing files rejected")
    parser.add_argument("--repeat", type=int, default=3, choices=range(1, 21))
    parser.add_argument("--batch", type=int)
    parser.add_argument("--cold", action="store_true",
                        help="Unload selected model before each trial; use a dedicated service")
    args = parser.parse_args()
    url = urlparse(args.base_url)
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("Only a local Ollama endpoint is allowed")
    if url.username or url.password:
        parser.error("Do not put credentials in the endpoint")
    if args.batch is not None and args.batch < 1:
        parser.error("batch must be positive")
    output = Path(args.output)
    if output.exists():
        parser.error("output exists; choose a new result path")
    raw = Path(args.request).read_bytes()
    payload = json.loads(raw)
    if args.batch:
        payload.setdefault("options", {})["num_batch"] = args.batch
    report = {"scope": "GPU request completion; not navigation or decision accuracy",
              "created_at": datetime.now(UTC).isoformat(), "cold": args.cold,
              "request_sha256": hashlib.sha256(raw).hexdigest(),
              "effective_request_sha256": hashlib.sha256(json.dumps(
                  payload, sort_keys=True).encode()).hexdigest(),
              "options": payload.get("options", {}), "base_url": args.base_url, "trials": []}
    try:
        with httpx.Client(base_url=args.base_url, timeout=90, trust_env=False) as client:
            response = client.get("/api/version")
            response.raise_for_status()
            report["ollama_version"] = response.json()["version"]
            response = client.get("/api/tags")
            response.raise_for_status()
            installed = next(item for item in response.json()["models"]
                             if item["name"] == payload["model"])
            report["model"] = {"name": installed["name"], "digest": installed["digest"]}
            for attempt in range(args.repeat):
                if args.cold:
                    response = client.post("/api/generate", json={
                        "model": payload["model"], "keep_alive": 0})
                    response.raise_for_status()
                    for _ in range(100):
                        response = client.get("/api/ps")
                        response.raise_for_status()
                        if all(item["name"] != payload["model"]
                               for item in response.json()["models"]):
                            break
                        time.sleep(.1)
                    else:
                        raise RuntimeError("selected model did not unload")
                started = time.monotonic()
                trial = {"attempt": attempt, "completed": False}
                try:
                    response = client.post("/api/chat", json=payload)
                    trial.update(summarize_response(response))
                    calls = trial.pop("tool_calls", [])
                    trial["tool_schema_valid"] = schema_valid(calls, payload.get("tools", []))
                    trial["tool_call_count"] = len(calls)
                except Exception as error:
                    trial["error_type"] = type(error).__name__
                trial["elapsed_s"] = time.monotonic() - started
                report["trials"].append(trial)
                print(json.dumps(trial), flush=True)
    except Exception as error:
        report["error_type"] = type(error).__name__
    report["passed"] = len(report["trials"]) == args.repeat and all(
        trial["completed"] for trial in report["trials"])
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
