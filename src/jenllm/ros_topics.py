"""Bounded ROS graph discovery only; never publishes or subscribes to topic data."""

import argparse
import json
import time
import uuid


def endpoint_summary(info):
    qos = info.qos_profile
    return {
        "node": (info.node_namespace.rstrip("/") + "/" + info.node_name),
        "type": info.topic_type,
        "qos": {"reliability": qos.reliability.name, "durability": qos.durability.name,
                "history": qos.history.name, "depth": qos.depth,
                "deadline_ns": qos.deadline.nanoseconds,
                "lifespan_ns": qos.lifespan.nanoseconds},
    }


def graph_snapshot(node, domain_id, elapsed_s):
    topics = []
    for name, types in sorted(node.get_topic_names_and_types()):
        publishers = [endpoint_summary(info) for info in node.get_publishers_info_by_topic(name)
                      if info.node_name != node.get_name()]
        subscribers = [endpoint_summary(info) for info in node.get_subscriptions_info_by_topic(name)
                       if info.node_name != node.get_name()]
        if not publishers and not subscribers:
            continue  # Exclude the inspector's own parameter events / graph endpoints.
        topics.append({"name": name, "types": sorted(types),
                       "publishers": publishers, "subscribers": subscribers})
    return {"state": "DISCOVERED", "domain_id": domain_id, "topics": topics,
            "observed_at": time.time(), "discovery_s": elapsed_s,
            "scope": "local ROS graph snapshot; no topic payload received",
            "motion_published": False, "payload_subscribed": False}


def discover(domain_id, *, duration_s=2.5):
    if type(domain_id) is not int or not 0 <= domain_id <= 232:
        raise ValueError("ROS Domain ID 需要介於 0 與 232")
    import rclpy
    from rclpy.executors import SingleThreadedExecutor

    context = rclpy.context.Context()
    rclpy.init(context=context, domain_id=domain_id)
    node, executor = None, None
    try:
        node = rclpy.create_node("jenllm_topics_" + uuid.uuid4().hex[:12], context=context,
                                 enable_rosout=False, start_parameter_services=False)
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)
        started = time.monotonic()
        while time.monotonic() - started < duration_s:
            executor.spin_once(timeout_sec=0.1)
        return graph_snapshot(node, domain_id, time.monotonic() - started)
    finally:
        if executor is not None:
            executor.shutdown()
        if node is not None:
            node.destroy_node()
        rclpy.shutdown(context=context)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain-id", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(discover(args.domain_id), ensure_ascii=False))


if __name__ == "__main__":
    main()
