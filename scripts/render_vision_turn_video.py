"""Replay genuine captured frames with timestamp-aligned evidence overlays.

Optional export utility: requires system OpenCV with H.264 encoder, numpy and Pillow.
No simulator, ROS or model calls occur here. Missing frames are held, never synthesized.
"""

import argparse
import bisect
import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def render(run):
    scene = records(run / "scene-events.jsonl")
    frames = [e for e in scene if e["kind"] == "video_frame"]
    events = records(run / "events.jsonl")
    by_kind = {e["kind"]: e for e in events}
    result = json.loads((run / "result.json").read_text())
    if not result.get("demo_success") or not frames:
        raise ValueError("Export requires a successful recorded episode")
    start_event = by_kind["turn_started"]
    verified = by_kind["turn_verified"]
    decision_event = by_kind["visual_decision"]
    start = max(frames[0]["captured_monotonic_s"], decision_event["monotonic_s"] - 3)
    end = min(frames[-1]["captured_monotonic_s"], verified["monotonic_s"] + 2)
    times = [f["captured_monotonic_s"] for f in frames]
    odom = json.loads((run / "motion-trace.json").read_text())["odom"]
    odom_times = [s["received_at"] for s in odom]
    decision = json.loads((run / "decision.json").read_text())
    output = run / "vision-turn-demo.mp4"
    writer = cv2.VideoWriter(str(output), cv2.VideoWriter_fourcc(*"avc1"), 10, (1280, 800))
    if not writer.isOpened():
        raise RuntimeError("OpenCV H.264 encoder unavailable")
    font_path = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
    font = ImageFont.truetype(font_path, 23)
    small = ImageFont.truetype(font_path, 19)
    heading = ImageFont.truetype(font_path, 32)
    previous_index, cached = None, None
    try:
        for step in range(math.ceil((end - start) * 10) + 1):
            now = min(start + step / 10, end)
            index = max(0, bisect.bisect_right(times, now) - 1)
            if index != previous_index:
                cached = [
                    Image.open(run / file).convert("RGB").resize((640, 480))
                    for file in frames[index]["files"]
                ]
                previous_index = index
            image = Image.new("RGB", (1280, 800), "#111827")
            draw = ImageDraw.Draw(image)
            draw.text((24, 12), "視覺觸發動作｜Carter 模擬實錄", font=heading, fill="white")
            draw.text((24, 63), f"原速回放  {now - start:05.1f} 秒", font=font, fill="#cbd5e1")
            draw.text((24, 98), "外部觀察相機：車輛實際動作", font=small, fill="white")
            draw.text((664, 98), "車載相機：機器人看到的畫面", font=small, fill="white")
            for x, frame in zip((0, 640), cached, strict=True):
                image.paste(frame, (x, 130))
            if now < decision_event["monotonic_s"]:
                status = "擷取影像／等待視覺決策"
                json_text = "尚未收到決策 JSON"
            else:
                json_text = json.dumps(decision, ensure_ascii=False)
                status = "決策已回傳：前方有障礙物，準備右轉"
                if now >= start_event["monotonic_s"]:
                    status = "執行右轉，持續接收里程計回授"
                if now >= verified["monotonic_s"]:
                    status = "完成：轉向及停止均已確認"
            draw.text((24, 622), status, font=font, fill="#86efac")
            draw.text((24, 661), json_text, font=small, fill="white")
            sample_index = bisect.bisect_right(odom_times, now) - 1
            if sample_index >= 0 and now >= start_event["monotonic_s"]:
                sample = odom[sample_index]
                delta = sample["yaw"] - start_event["initial"]["yaw"]
                rotation = math.degrees(math.atan2(math.sin(delta), math.cos(delta)))
                draw.text(
                    (24, 699),
                    f"右轉角度：{abs(rotation):.1f}°   回授角速度：{sample['angular_rps']:.3f} rad/s",
                    font=font,
                    fill="#93c5fd",
                )
            draw.text(
                (24, 754),
                "實際影像＋紀錄疊字｜至多 2 Hz 擷取、10 fps 保持前幀｜最小轉向展示，尚非完整繞障導航",
                font=small,
                fill="#94a3b8",
            )
            writer.write(cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR))
    finally:
        writer.release()
    metadata = {
        "run_id": run.name,
        "output": output.name,
        "start_monotonic_s": start,
        "end_monotonic_s": end,
        "playback_speed": 1,
        "fps": 10,
        "captured_frame_pairs": len(frames),
        "frame_policy": "latest captured pair held; no interpolated or generated images",
        "overlays": "same-run timestamp-aligned decision/events/ROS odometry",
    }
    (run / "video-export.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    render(parser.parse_args().run)
