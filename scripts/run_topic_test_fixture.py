"""Finite, no-vehicle ROS graph fixture for the read-only Topics page."""

import argparse
import io
import json
import time
from pathlib import Path

import rclpy
from PIL import Image as PillowImage
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage, Image
from std_msgs.msg import String


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain-id", type=int, default=211)
    parser.add_argument("--duration", type=float, default=180)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    context = rclpy.context.Context()
    rclpy.init(context=context, domain_id=args.domain_id)
    node = rclpy.create_node("jenllm_topic_fixture", context=context)
    raw = node.create_publisher(Image, "/jenllm_topic_fixture/image", qos_profile_sensor_data)
    compressed = node.create_publisher(CompressedImage, "/jenllm_topic_fixture/compressed",
                                       qos_profile_sensor_data)
    text = node.create_publisher(String, "/jenllm_topic_fixture/status", 5)
    node.create_subscription(String, "/jenllm_topic_fixture/status", lambda _: None,
                             qos_profile_sensor_data)
    encoded = io.BytesIO()
    PillowImage.new("RGB", (8, 8), (30, 100, 150)).save(encoded, format="JPEG")

    def publish():
        image = Image()
        image.header.stamp = node.get_clock().now().to_msg()
        image.header.frame_id = "topic_test_only"
        image.height, image.width, image.step, image.encoding = 8, 8, 24, "rgb8"
        image.data = bytes((30, 100, 150)) * 64
        raw.publish(image)
        message = CompressedImage()
        message.header = image.header
        message.format, message.data = "jpeg", encoded.getvalue()
        compressed.publish(message)
        text.publish(String(data="topic test fixture; no robot or control"))

    node.create_timer(0.2, publish)
    (args.output / "fixture.json").write_text(json.dumps({
        "domain_id": args.domain_id, "state": "READY", "vehicle": False,
        "topics": ["/jenllm_topic_fixture/image", "/jenllm_topic_fixture/compressed",
                   "/jenllm_topic_fixture/status"],
    }))
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    started = time.monotonic()
    try:
        while time.monotonic() - started < args.duration:
            executor.spin_once(timeout_sec=0.1)
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown(context=context)
        (args.output / "finished.json").write_text(json.dumps({"state": "FINISHED"}))


if __name__ == "__main__":
    main()
