import json
import math

import pytest

from jenllm.vision_turn import TurnFeedback, parse_decision


def sample(yaw, stamp, t=0.0, x=0.0, speed=0.0, angular=0.0):
    return {
        "yaw": yaw,
        "stamp_ns": stamp,
        "received_at": t,
        "x": x,
        "y": 0.0,
        "speed_mps": speed,
        "angular_rps": angular,
    }


@pytest.mark.parametrize(
    "decision",
    [
        {"obstacle_ahead": True, "action": "hold", "angle_deg": 0},
        {"obstacle_ahead": False, "action": "turn_right", "angle_deg": 90},
        {"obstacle_ahead": True, "action": "turn_right", "angle_deg": 180},
        {"obstacle_ahead": True, "action": "turn_right", "angle_deg": 90, "topic": "/cmd_vel"},
    ],
)
def test_reject_inconsistent_or_unbounded_decisions(decision):
    with pytest.raises(Exception):
        parse_decision(json.dumps(decision))


def test_uncertain_observation_holds():
    assert (
        parse_decision('{"obstacle_ahead":null,"action":"hold","angle_deg":0}')["action"] == "hold"
    )


def test_right_turn_handles_yaw_wrap_without_counting_repeated_samples():
    feedback = TurnFeedback(sample(-3.0, 1))
    for i in range(1, 16):
        yaw = math.atan2(math.sin(-3.0 - i * 0.1), math.cos(-3.0 - i * 0.1))
        observation = sample(yaw, i + 1)
        assert feedback.update(observation)
        assert not feedback.update(observation)
    assert feedback.rotation_rad == pytest.approx(-1.5)
    assert feedback.velocity() == 0.0


def test_turn_rejects_translation_and_discontinuous_odometry():
    with pytest.raises(ValueError, match="translated"):
        TurnFeedback(sample(0.0, 1)).update(sample(-0.1, 2, x=0.2))
    with pytest.raises(ValueError, match="Discontinuous"):
        TurnFeedback(sample(0.0, 1)).update(sample(-1.0, 2))


def test_turn_requires_fresh_advancing_stopped_feedback():
    feedback = TurnFeedback(sample(0.0, 1))
    for i in range(1, 17):
        feedback.update(sample(-i * math.pi / 32, i + 1))
    feedback.begin_stop(10.0)
    assert not feedback.verified(sample(-math.pi / 2, 18, t=9.9), 10.0)
    assert not feedback.verified(sample(-math.pi / 2, 19, t=10.1, angular=0.1), 10.1)
    assert not feedback.verified(sample(-math.pi / 2, 20, t=10.2), 10.2)
    assert not feedback.verified(sample(-math.pi / 2, 20, t=10.2), 10.3)
    assert not feedback.verified(sample(-math.pi / 2, 21, t=10.45), 10.45)
    assert feedback.verified(sample(-math.pi / 2, 22, t=10.75), 10.75)


def test_visual_proposal_uses_actual_frame_and_rejects_stale_input(tmp_path, monkeypatch):
    import io

    from PIL import Image

    from jenllm.vision import Frame
    from jenllm.vision_turn import propose

    image_bytes = io.BytesIO()
    Image.new("RGB", (100, 100), "red").save(image_bytes, format="PNG")
    png = image_bytes.getvalue()

    class Log:
        path = tmp_path

        def write(self, name, value):
            (self.path / name).write_text(json.dumps(value))

        def event(self, *_args, **_kwargs):
            pass

    class Model:
        calls = 0

        def chat(self, messages, tools):
            import base64

            self.calls += 1
            assert tools == []
            assert base64.b64decode(messages[1]["images"][0]) == png
            assert Image.open(io.BytesIO(base64.b64decode(messages[1]["images"][1]))).size == (
                50,
                45,
            )
            return {"content": '{"obstacle_ahead":true,"action":"turn_right","angle_deg":90}'}

    monkeypatch.setattr("jenllm.vision_turn.time.monotonic", lambda: 10.0)
    model = Model()
    frame = Frame(png, "/camera", received_at=9.9, captured_age_s=0.01)
    assert propose(model, frame, Log())["action"] == "turn_right"
    assert model.calls == 1 and (tmp_path / "observation.png").read_bytes() == png
    with pytest.raises(ValueError, match="Live camera"):
        propose(model, Frame(b"old-frame", "/camera", received_at=1.0, captured_age_s=0.0), Log())
    assert model.calls == 1
