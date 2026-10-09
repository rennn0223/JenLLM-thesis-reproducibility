import json
import math
import threading

import pytest

from jenllm.workbench import ROOT, BusyError, Workbench


def make_board(path):
    return Workbench(path, mode="carter", enable_sim_motion=True)


def test_saved_destination_restarts_and_job_uses_frozen_config(tmp_path, monkeypatch):
    board = make_board(tmp_path / "one")
    gate = threading.Event()
    monkeypatch.setattr(board, "_execute", lambda *args: gate.wait(3))
    try:
        place = board.add_destination("入口", -4.05, -1.0, math.pi)
        assert place["custom"] and place["label"] == "入口"
        restarted = make_board(tmp_path / "two")
        assert restarted.navigation_goals[-1] == place
        job = board.start_navigation(place["id"])
        directory = board.root / "jobs" / job["id"]
        from jenllm.config import navigation_config
        config, _ = navigation_config(directory / "navigation-config.toml")
        assert config["goals"][place["id"]] == place["pose"]
        assert config["assets"]["scene"] == str(ROOT.parent / "Documents/IsaacData/JenAI.usd")
        assert json.loads((directory / "destinations.json").read_text())["map_sha256"] == (
            board.destination_map.key)
        with pytest.raises(BusyError):
            board.add_destination("另一點", -4.05, -1.0, math.pi)
    finally:
        gate.set()
        board.close()


@pytest.mark.parametrize("label,x,y,yaw", [
    ("", -4.05, -1, 0), ("x" * 41, -4.05, -1, 0),
    ("點", float("nan"), -1, 0), ("點", True, -1, 0),
    ("點", -4, -1, 4), ("點", 999, 999, 0),
])
def test_invalid_place_does_not_mutate_catalog(tmp_path, label, x, y, yaw):
    board = make_board(tmp_path / "one")
    before = list(board.navigation_goals)
    with pytest.raises(ValueError):
        board.add_destination(label, x, y, yaw)
    assert board.navigation_goals == before
    assert not board.places_path.exists()


def test_obstacle_unknown_and_duplicate_are_rejected(tmp_path):
    board = make_board(tmp_path / "one")
    image = board.destination_map.image
    for value in (0, 127):
        found = next((x, y) for y in range(image.height) for x in range(image.width)
                     if image.getpixel((x, y)) == value)
        x = board.destination_map.origin[0] + (found[0] + .5) * .05
        y = board.destination_map.origin[1] + (image.height - found[1] - .5) * .05
        with pytest.raises(ValueError):
            board.add_destination("不可用", x, y, 0)
    board.add_destination("入口", -4.05, -1, 0)
    with pytest.raises(ValueError, match="同名"):
        board.add_destination(" 入口 ", -4.05, -1, 0)


def test_mock_has_no_map_editor(tmp_path):
    board = Workbench(tmp_path / "one")
    assert board.snapshot()["navigation_map"] is None
    with pytest.raises(ValueError, match="Carter"):
        board.add_destination("點", 0, 0, 0)


def test_map_replaced_after_open_is_rejected(tmp_path):
    from PIL import Image

    from jenllm.destinations import DestinationMap

    image = tmp_path / "map.png"
    Image.new("L", (60, 60), 255).save(image)
    metadata = tmp_path / "map.yaml"
    metadata.write_text("resolution: 0.05\norigin: [0, 0, 0]\nfree_thresh: 0.196\nnegate: 0\n")
    map_data = DestinationMap({"map_yaml": str(metadata), "map_image": str(image)})
    map_data.validate({"x": 1.5, "y": 1.5, "yaw": 0})
    Image.new("L", (60, 60), 0).save(image)
    with pytest.raises(ValueError, match="變更"):
        map_data.validate({"x": 1.5, "y": 1.5, "yaw": 0})
