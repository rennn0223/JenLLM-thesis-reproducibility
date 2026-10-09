"""Map-bound saved places. Static free space is not proof of Nav2 reachability."""

import hashlib
import math
from pathlib import Path

import yaml
from PIL import Image


class DestinationMap:
    def __init__(self, assets):
        self.available = bool(assets.get("map_yaml") and assets.get("map_image"))
        if not self.available:
            self.info = None
            self.key = "no-map"
            return
        self.yaml_path, self.image_path = Path(assets["map_yaml"]), Path(assets["map_image"])
        metadata = yaml.safe_load(self.yaml_path.read_text())
        self.image_png = self.image_path.read_bytes()
        self.image = Image.open(self.image_path).convert("L")
        self.resolution = float(metadata["resolution"])
        self.origin = metadata["origin"]
        self.free = float(metadata["free_thresh"])
        self.negate = bool(metadata.get("negate", 0))
        self.key = hashlib.sha256(self.yaml_path.read_bytes() + self.image_png).hexdigest()
        self.info = {"width": self.image.width, "height": self.image.height,
                     "resolution": self.resolution, "origin": self.origin,
                     "sha256": self.key, "frame": "map", "clearance_m": 0.3}

    def assert_current(self):
        if self.available and hashlib.sha256(
                self.yaml_path.read_bytes() + self.image_path.read_bytes()).hexdigest() != self.key:
            raise ValueError("導航地圖已變更，請重新啟動工作台後再操作")

    def pixel(self, x, y):
        dx, dy = x - self.origin[0], y - self.origin[1]
        angle = self.origin[2]
        mx = math.cos(angle) * dx + math.sin(angle) * dy
        my = -math.sin(angle) * dx + math.cos(angle) * dy
        return math.floor(mx / self.resolution), self.image.height - 1 - math.floor(
            my / self.resolution)

    def validate(self, pose):
        self.assert_current()
        if not self.available:
            raise ValueError("此模式沒有導航地圖，請在 Carter 模式新增目的地")
        if set(pose) != {"x", "y", "yaw"} or any(
                type(v) not in (int, float) or not math.isfinite(v) for v in pose.values()):
            raise ValueError("位置與朝向需要有效數值")
        if not -math.pi <= pose["yaw"] <= math.pi:
            raise ValueError("朝向需要介於 -180 與 180 度")
        px, py = self.pixel(pose["x"], pose["y"])
        radius = math.ceil(0.3 / self.resolution)
        for row in range(py - radius, py + radius + 1):
            for col in range(px - radius, px + radius + 1):
                if (col - px) ** 2 + (row - py) ** 2 > radius ** 2:
                    continue
                if not (0 <= col < self.image.width and 0 <= row < self.image.height):
                    raise ValueError("目的地太靠近地圖邊界，請選擇其他位置")
                value = self.image.getpixel((col, row)) / 255
                occupancy = value if self.negate else 1 - value
                if occupancy >= self.free:
                    raise ValueError("位置附近有障礙或未知區域，請選擇較空曠的位置")
