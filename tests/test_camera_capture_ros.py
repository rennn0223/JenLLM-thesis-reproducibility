"""Real ROS image transport with synthetic pixels; no Isaac or vehicle claims."""

import threading
from uuid import uuid4

import pytest

from jenllm.vision import capture_ros_frame

rclpy = pytest.importorskip("rclpy")
from rclpy.executors import SingleThreadedExecutor  # noqa: E402
from rclpy.qos import qos_profile_sensor_data  # noqa: E402
from sensor_msgs.msg import Image  # noqa: E402


@pytest.mark.parametrize("stale", [False, True])
def test_single_frame_and_stale_rejection(stale):
    context = rclpy.context.Context()
    rclpy.init(context=context, domain_id=201)
    node = rclpy.create_node("synthetic_camera", context=context)
    topic = "/jenllm_camera_test_" + uuid4().hex
    publisher = node.create_publisher(Image, topic, qos_profile_sensor_data)

    def publish():
        message = Image()
        message.header.stamp = node.get_clock().now().to_msg()
        if stale:
            message.header.stamp.sec -= 10
        message.header.frame_id = "test_optical"
        message.width, message.height, message.step = 2, 2, 6
        message.encoding = "rgb8"
        message.data = [255, 0, 0] * 4
        publisher.publish(message)

    node.create_timer(.05, publish)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    thread = threading.Thread(target=executor.spin)
    thread.start()
    try:
        if stale:
            with pytest.raises(TimeoutError, match="fresh"):
                capture_ros_frame(topic, domain_id=201, use_sim_time=False, timeout_s=2)
        else:
            frame = capture_ros_frame(topic, domain_id=201, use_sim_time=False, timeout_s=3)
            assert frame.frame_id == "test_optical"
            assert frame.stamp_s > 0
            assert frame.captured_age_s < 2
    finally:
        executor.shutdown()
        thread.join(timeout=3)
        node.destroy_node()
        rclpy.shutdown(context=context)
