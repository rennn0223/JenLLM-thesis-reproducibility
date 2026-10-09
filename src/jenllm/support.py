"""Common read-only entry point for knowledge and vision SubAgents."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .config import model_config
from .knowledge import DEFAULT_CORPUS, KnowledgeAgent, KnowledgeStore
from .model import OllamaModel
from .recording import RunLog
from .vision import VisionAgent, capture_ros_frame, file_frame


def main(argv=None):
    parser = argparse.ArgumentParser(description="ROS知識檢索與單張視覺觀察，無動作工具")
    parser.add_argument("command", choices=["ask", "search", "look", "mcp-server"])
    parser.add_argument("text", nargs="?")
    parser.add_argument("--distro", choices=["humble", "jazzy"], default="humble")
    parser.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    parser.add_argument("--mcp", action="store_true", help="透過真MCP stdio檢索")
    parser.add_argument("--extractive", action="store_true", help="只回傳檢索段落，不呼叫模型")
    parser.add_argument("--model-config", default="configs/model.toml")
    parser.add_argument("--runs-dir", default="runs/support")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--image")
    source.add_argument("--topic")
    parser.add_argument("--domain-id", type=int)
    parser.add_argument("--sim-time", action="store_true")
    parser.add_argument("--compressed", action="store_true")
    parser.add_argument("--seconds", type=float, default=10)
    parser.add_argument("--max-age", type=float, default=2)
    args = parser.parse_args(argv)
    model = None
    log = None
    try:
        if args.command == "mcp-server":
            from .knowledge_mcp import create_server
            create_server(args.corpus).run(transport="stdio")
            return 0
        log = RunLog(args.runs_dir, {"mode": "read_only_support", "command": args.command,
                                   "distro": args.distro, "motion_enabled": False})
        if args.command in {"ask", "search"}:
            if not args.text:
                raise ValueError("請提供ROS 2問題")
            # Freeze the exact corpus used by both direct and subprocess retrieval.
            snapshot = log.path / "knowledge-corpus.json"
            snapshot.write_bytes(Path(args.corpus).read_bytes())
            store = KnowledgeStore(snapshot)
            if args.mcp:
                from .knowledge_mcp import search_over_mcp
                def retrieve(q, d):
                    return asyncio.run(search_over_mcp(q, d, snapshot.resolve()))
            else:
                retrieve = store.search
            if args.command == "ask" and not args.extractive:
                config, digest = model_config(args.model_config)
                model = OllamaModel(config, log)
                log.write("model.json", {**model.metadata(), "config_sha256": digest})
            result = KnowledgeAgent(retrieve, model, log).ask(args.text, args.distro)
        else:
            if args.image:
                frame = file_frame(args.image)
            elif args.topic and args.domain_id is not None:
                frame = None
            else:
                raise ValueError("看圖需指定--image或--topic加--domain-id")
            config, digest = model_config(args.model_config)
            model = OllamaModel(config, log)
            log.write("model.json", {**model.metadata(), "config_sha256": digest})
            model.require_capability("vision")
            # Do model discovery before acquisition so it cannot age the live frame.
            if frame is None:
                frame = capture_ros_frame(args.topic, domain_id=args.domain_id,
                                          use_sim_time=args.sim_time, compressed=args.compressed,
                                          timeout_s=args.seconds, max_age_s=args.max_age)
            agent = VisionAgent(model, log)
            result = agent.describe(frame, args.text) if args.text else agent.describe(frame)
        log.write("result.json", result)
        print(json.dumps({**result, "run_path": str(log.path)}, ensure_ascii=False))
        return 0 if result["state"] != "INSUFFICIENT_EVIDENCE" else 2
    except Exception as error:
        failure = {"state": "ERROR", "error_type": type(error).__name__,
                   "motion_published": False}
        if isinstance(error, (ValueError, TimeoutError)):
            failure["detail"] = str(error)
        if log:
            log.write("result.json", failure)
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        if model:
            model.close()


if __name__ == "__main__":
    raise SystemExit(main())
