"""Non-motion request/reply probe on isolated ROS domains; RTT uses one host clock."""

import argparse
import json
import math
import time
import uuid
from pathlib import Path


def summarize(samples, sent):
    rtts = sorted(s["rtt_ms"] for s in samples)
    return {
        "sent": sent,
        "received": len(rtts),
        "missing_replies": sent - len(rtts),
        "rtt_ms": {
            key: rtts[max(0, math.ceil(p * len(rtts)) - 1)] if rtts else None
            for key, p in [("p50", 0.5), ("p95", 0.95), ("p99", 0.99)]
        },
        "percentile_method": "empirical nearest rank",
        "meaning": "application RTT and missing replies, not one-way latency or packet loss",
    }


def main():
    import rclpy
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from std_msgs.msg import String

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["initiator", "responder"])
    parser.add_argument("--domain", type=int, choices=[44, 45], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--period", type=float, default=0.2)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--duration", type=float, default=60)
    args = parser.parse_args()
    if not 1 <= args.count <= 1000 or not all(
        math.isfinite(x) and 0.05 <= x <= 300
        for x in [args.period, args.timeout, args.duration]
    ):
        parser.error("Invalid bounded probe settings")
    if args.count * args.period > args.duration:
        parser.error("Probe duration must cover the send schedule")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    # Reserve before any ROS publication; never overwrite prior evidence.
    stream = args.output.open("x")
    run_id = uuid.uuid4().hex
    samples, sent_at = [], {}
    received = set()
    rclpy.init(domain_id=args.domain)
    node = rclpy.create_node("jenllm_link_probe_" + run_id[:8])
    qos = QoSProfile(
        depth=10, reliability=ReliabilityPolicy.RELIABLE,
        durability=DurabilityPolicy.VOLATILE,
    )
    base = "/jenllm/network_probe/"
    pub = node.create_publisher(String, base + (
        "request" if args.role == "initiator" else "reply"
    ), qos)

    def receive(msg):
        if len(msg.data) > 1024:
            return
        try:
            value = json.loads(msg.data)
            if not isinstance(value, dict) or set(value) != {"run_id", "seq", "sent_ns"}:
                return
            if (not isinstance(value["run_id"], str) or len(value["run_id"]) != 32
                    or type(value["seq"]) is not int or type(value["sent_ns"]) is not int):
                return
            if args.role == "responder":
                pub.publish(msg)
            elif (value["run_id"] == run_id and value["seq"] in sent_at
                    and value["seq"] not in received
                    and sent_at[value["seq"]] == value["sent_ns"]):
                received.add(value["seq"])
                samples.append({
                    "seq": value["seq"],
                    "rtt_ms": (time.monotonic_ns() - value["sent_ns"]) / 1e6,
                })
        except (ValueError, TypeError):
            return

    node.create_subscription(String, base + (
        "reply" if args.role == "initiator" else "request"
    ), receive, qos)
    status = "interrupted"
    started = time.monotonic()
    try:
        if args.role == "responder":
            while time.monotonic() - started < args.duration:
                rclpy.spin_once(node, timeout_sec=0.05)
            status = "responder_window_complete"
        else:
            ready_until = started + args.timeout
            while pub.get_subscription_count() == 0 and time.monotonic() < ready_until:
                rclpy.spin_once(node, timeout_sec=0.05)
            if pub.get_subscription_count() == 0:
                status = "discovery_timeout"
            else:
                begin = time.monotonic()
                next_send = begin
                finish = min(begin + args.duration, begin + args.count * args.period + args.timeout)
                while time.monotonic() < finish:
                    if len(sent_at) < args.count and time.monotonic() >= next_send:
                        seq = len(sent_at)
                        sent_at[seq] = time.monotonic_ns()
                        pub.publish(String(data=json.dumps({
                            "run_id": run_id, "seq": seq, "sent_ns": sent_at[seq],
                        })))
                        next_send += args.period
                    if len(received) == args.count:
                        break
                    rclpy.spin_once(node, timeout_sec=0.02)
                status = "complete" if len(received) == args.count else "missing_replies"
    finally:
        node.destroy_node()
        rclpy.shutdown()
        with stream:
            json.dump({
                "run_id": run_id, "role": args.role, "domain": args.domain,
                "status": status, "elapsed_s": time.monotonic() - started,
                "summary": summarize(samples, len(sent_at)), "samples": samples,
                "scope": "ROS messaging only; topology and Tailscale path require separate evidence",
            }, stream, indent=2)
            stream.write("\n")
    return 0 if status in {"complete", "responder_window_complete"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
