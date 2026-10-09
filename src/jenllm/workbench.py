"""Local operator session. Existing CLI adapters own model and robot execution."""

import base64
import copy
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from opencc import OpenCC

from .config import navigation_config
from .destinations import DestinationMap
from .mission import read_status, request_cancel
from .motion import validate_motion
from .vision import MAX_BYTES, normalize_image

ROOT = Path(__file__).resolve().parents[2]


class BusyError(ValueError):
    pass


class Workbench:
    def __init__(self, root, *, mode="mock", enable_sim_motion=False, image=None,
                 topic=None, domain_id=None, sim_time=False, distro="humble"):
        if mode not in {"mock", "carter"} or (mode == "carter" and not enable_sim_motion):
            raise ValueError("Carter 模式需明確加入 --enable-sim-motion")
        if image and topic:
            raise ValueError("請選擇圖片或相機 topic")
        if topic and (not topic.startswith("/") or type(domain_id) is not int
                      or not 0 <= domain_id <= 232):
            raise ValueError("相機 topic 需要明確指定 0–232 的 domain")
        if distro not in {"humble", "jazzy"}:
            raise ValueError("尚未支援此文件版本")
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=False)
        self.mode, self.topic, self.domain_id = mode, topic, domain_id
        self.nav_config_path = ROOT / "configs" / ("demo.toml" if mode == "carter" else "mock.toml")
        nav_config, self.nav_config_hash = navigation_config(self.nav_config_path)
        self.nav_template = self.nav_config_path.read_text()
        self.destination_map = DestinationMap(nav_config.get("assets", {}))
        self.places_path = self.root.parent / "destination-registry" / (
            f"{mode}-{self.destination_map.key}-{self.nav_config_hash}.json")
        names = {"demo_goal": "展示目的地", "demo_a": "示範 A 點", "demo_b": "示範 B 點"}
        self.navigation_goals = [{"id": goal, "label": names.get(goal, f"目的地 {index + 1}"),
                                  "pose": pose, "custom": False}
                                 for index, (goal, pose) in enumerate(nav_config["goals"].items())]
        self.nav_domain = nav_config["domain_id"]
        if self.places_path.exists():
            saved = json.loads(self.places_path.read_text())
            for place in saved:
                self._validate_place(place["label"], place["pose"])
                if not re.fullmatch(r"place_[0-9a-f]{32}", place["id"]):
                    raise ValueError("目的地登錄資料無效")
            self.navigation_goals.extend(saved)
        self.sim_time, self.distro = sim_time, distro
        self.compressed = False
        self.camera_revision = 0
        self.image = Path(image).resolve() if image else None
        if self.image and not self.image.is_file():
            raise ValueError("相機圖片不存在")
        self.lock = threading.RLock()
        self.topics_lock = threading.Lock()
        self.display_converter = OpenCC("s2tw")
        self.jobs = {}
        self.lanes = {}
        self.processes = {}
        self.threads = []
        self.nav_job = None
        self.nav_run = None
        self.closing = False
        self.token = uuid.uuid4().hex
        (self.root / "session.json").write_text(json.dumps({
            "source_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in [Path(__file__), ROOT / "src/jenllm/web.py",
                                        *list((ROOT / "src/jenllm/web_assets").glob("*"))]},
            "mode": mode, "navigation_config_sha256": self.nav_config_hash,
            "navigation_goals": self.navigation_goals, "navigation_domain": self.nav_domain,
            "camera_topic": topic, "camera_domain": domain_id,
            "sim_time": sim_time, "distro": distro, "real_motion_enabled": False,
        }, indent=2))

    def scan_topics(self, domain_id):
        if type(domain_id) is not int or not 0 <= domain_id <= 232:
            raise ValueError("ROS Domain ID 需要介於 0 與 232")
        if not self.topics_lock.acquire(blocking=False):
            raise BusyError("正在讀取Topics，請等候本次查詢完成")
        try:
            with self.lock:
                if self.closing:
                    raise BusyError("工作台正在關閉")
            directory = self.root / "topic-scans" / uuid.uuid4().hex
            directory.mkdir(parents=True)
            (directory / "request.json").write_text(json.dumps({
                "domain_id": domain_id, "time": time.time(),
                "source_sha256": hashlib.sha256((ROOT / "src/jenllm/ros_topics.py").read_bytes()).hexdigest(),
            }))
            command = ["bash", str(ROOT / "scripts/with_ros.sh"), sys.executable,
                       "-m", "jenllm.ros_topics", "--domain-id", str(domain_id)]
            try:
                completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                           timeout=12, check=False)
                (directory / "stdout.log").write_text(completed.stdout)
                (directory / "stderr.log").write_text(completed.stderr)
                if completed.returncode != 0:
                    raise ValueError("ROS圖資訊讀取失敗，請查看本次紀錄")
                result = json.loads(completed.stdout)
            except (subprocess.TimeoutExpired, ValueError, OSError) as error:
                if isinstance(error, subprocess.TimeoutExpired):
                    for name, value in [("stdout.log", error.stdout), ("stderr.log", error.stderr)]:
                        (directory / name).write_bytes(value if isinstance(value, bytes) else
                                                        (value or "").encode())
                (directory / "result.json").write_text(json.dumps({
                    "state": "ERROR", "error_type": type(error).__name__,
                    "domain_id": domain_id, "motion_published": False,
                }))
                raise ValueError("無法讀取ROS Topics，請確認ROS環境並查看本次紀錄") from error
            result["record_path"] = str(directory)
            (directory / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
            return result
        finally:
            self.topics_lock.release()

    def camera_config(self):
        return {"kind": "ros" if self.topic else "image" if self.image else "unconfigured",
                "topic": self.topic, "domain_id": self.domain_id,
                "sim_time": self.sim_time, "compressed": self.compressed,
                "revision": self.camera_revision, "connection_verified": False}

    def _ensure_camera_idle(self):
        job_id = self.lanes.get("support")
        if job_id and self.jobs[job_id]["capability"] == "vision":
            raise BusyError("相機觀察仍在執行，請完成後再切換來源")

    def _record_camera_config(self):
        with (self.root / "camera-settings.jsonl").open("a") as stream:
            stream.write(json.dumps({"time": time.time(), **self.camera_config()},
                                    ensure_ascii=False) + "\n")

    def configure_camera(self, topic, domain_id, sim_time=False, compressed=False):
        if (not isinstance(topic, str) or len(topic) > 256
                or not re.fullmatch(r"/(?:[A-Za-z_][A-Za-z0-9_]*)(?:/[A-Za-z_][A-Za-z0-9_]*)*",
                                    topic)):
            raise ValueError("請輸入有效的絕對影像 topic，例如 /camera/image_raw")
        if type(domain_id) is not int or not 0 <= domain_id <= 232:
            raise ValueError("ROS Domain ID 必須是 0–232 的整數")
        if type(sim_time) is not bool or type(compressed) is not bool:
            raise ValueError("時間與影像格式設定必須為布林值")
        with self.lock:
            if self.closing:
                raise BusyError("工作台正在關閉")
            self._ensure_camera_idle()
            self.topic, self.domain_id = topic, domain_id
            self.sim_time, self.compressed = sim_time, compressed
            self.image = None
            self.camera_revision += 1
            self._record_camera_config()
            return self.camera_config()

    def upload(self, encoded):
        if not isinstance(encoded, str) or len(encoded) > MAX_BYTES * 4 // 3 + 4:
            raise ValueError("圖片過大")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except ValueError as error:
            raise ValueError("圖片編碼無效") from error
        png = normalize_image(raw)
        path = self.root / "uploads" / f"{uuid.uuid4().hex}.png"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(png)
        with self.lock:
            self._ensure_camera_idle()
            self.image = path
            self.topic = None
            self.camera_revision += 1
            self._record_camera_config()
        return {"camera_ready": True, "camera_source": "uploaded_file"}

    def _validate_place(self, label, pose):
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > 40:
            raise ValueError("目的地名稱需要 1–40 個字")
        self.destination_map.validate(pose)

    def add_destination(self, label, x, y, yaw):
        pose = {"x": x, "y": y, "yaw": yaw}
        self._validate_place(label, pose)
        with self.lock:
            if self.closing or "navigation" in self.lanes:
                raise BusyError("請等候導航結束再新增目的地")
            if any(p["label"] == label.strip() for p in self.navigation_goals):
                raise ValueError("已有同名目的地，請使用不同名稱")
            place = {"id": "place_" + uuid.uuid4().hex, "label": label.strip(),
                     "pose": pose, "custom": True}
            places = [*self.navigation_goals, place]
            self.places_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.places_path.with_suffix(".tmp")
            temporary.write_text(json.dumps([p for p in places if p["custom"]],
                                             ensure_ascii=False, indent=2))
            temporary.replace(self.places_path)
            self.navigation_goals = places
            with (self.root / "destination-events.jsonl").open("a") as events:
                events.write(json.dumps({"event": "added", "time": time.time(), "place": place,
                                         "map_sha256": self.destination_map.key},
                                        ensure_ascii=False) + "\n")
            return copy.deepcopy(place)

    def _navigation_config(self, directory):
        custom = [p for p in self.navigation_goals if p["custom"]]
        self.destination_map.assert_current()
        path = directory / "navigation-config.toml"
        text = self.nav_template
        for place in custom:
            pose = place["pose"]
            text += f"\n[goals.{place['id']}]\nx = {pose['x']}\ny = {pose['y']}\nyaw = {pose['yaw']}\n"
        text += "\n[goal_labels]\n"
        for place in self.navigation_goals:
            text += f'{json.dumps(place["id"])} = {json.dumps(place["label"], ensure_ascii=False)}\n'
        path.write_text(text)
        navigation_config(path)
        (directory / "destinations.json").write_text(json.dumps(
            {"map_sha256": self.destination_map.key, "goals": self.navigation_goals},
            ensure_ascii=False, indent=2))
        return path

    def start_navigation(self, goal_id):
        if not isinstance(goal_id, str) or not any(
                goal["id"] == goal_id for goal in self.navigation_goals):
            raise ValueError("請選擇已登錄的目的地")
        with self.lock:
            job = self.submit("navigation", f"請前往 {goal_id}，一次就好。")
            self.jobs[job["id"]]["requested_goal"] = goal_id
            return copy.deepcopy(self.jobs[job["id"]])

    def motion_status(self):
        jobs = [j for j in self.jobs.values() if j.get("capability") == "motion"]
        if not jobs:
            return {"state": "NO_TASK", "stop_verified": None}
        job = jobs[-1]
        path = self.root / "jobs" / job["id"] / "motion" / "state.json"
        result = json.loads(path.read_text()) if path.exists() else {"state": "PREPARING"}
        return {**result, "task_id": job["id"], "backend": job["motion_backend"]}

    def start_motion(self, direction, duration_s, speed_mps):
        request = validate_motion(direction, duration_s, speed_mps)
        with self.lock:
            if self.closing or "navigation" in self.lanes:
                raise BusyError("目前已有控制任務，請先等候完成或取消")
            if self.motion_status()["state"] == "UNKNOWN" or self.navigation()["state"] == "UNKNOWN":
                raise BusyError("前次控制狀態未確認，暫停新動作")
            job_id = uuid.uuid4().hex
            directory = self.root / "jobs" / job_id
            directory.mkdir(parents=True)
            request_path = directory / "motion-request.json"
            request_path.write_text(json.dumps(request, indent=2))
            backend = "isaac" if self.mode == "carter" else "kinematic"
            command = [sys.executable, "-u", "-m", "jenllm.motion", "--request", str(request_path),
                       "--output", str(directory / "motion"), "--backend", backend]
            if backend == "isaac":
                command = ["bash", str(ROOT / "scripts/with_ros.sh"), *command, "--enable-sim-motion"]
            names = {"forward": "前進", "backward": "後退", "left": "左彎", "right": "右彎"}
            self.jobs[job_id] = {"id": job_id, "capability": "motion", "state": "RUNNING",
                                "text": f"{names[direction]} {duration_s} 秒（模擬）", "result": None,
                                "created_at": time.time(), "motion_backend": backend}
            self.lanes["navigation"] = job_id
            thread = threading.Thread(target=self._execute,
                                      args=(job_id, "navigation", command, directory), daemon=False)
            self.threads.append(thread)
            thread.start()
            return copy.deepcopy(self.jobs[job_id])

    def cancel_motion(self):
        with self.lock:
            job_id = self.lanes.get("navigation")
            if not job_id or self.jobs[job_id]["capability"] != "motion":
                return {"cancel_requested": False, "detail": "尚無執行中的動作"}
            directory = self.root / "jobs" / job_id / "motion"
            directory.mkdir(exist_ok=True)
            (directory / "cancel.json").write_text(json.dumps({"requested_at": time.time()}))
            return {"cancel_requested": True, "task_id": job_id}

    def submit(self, capability, text=""):
        if capability not in {"knowledge", "vision", "navigation"}:
            raise ValueError("請選擇已提供的能力")
        if not isinstance(text, str) or len(text) > 2000:
            raise ValueError("需求文字不可超過2000個字元")
        if capability != "vision" and not text.strip():
            raise ValueError("請輸入需求")
        with self.lock:
            if self.closing:
                raise BusyError("工作台正在關閉")
            lane = "navigation" if capability == "navigation" else "support"
            if lane == "navigation" and self.motion_status()["state"] == "UNKNOWN":
                raise BusyError("前次動作狀態未確認，暫停導航")
            if lane in self.lanes:
                raise BusyError("此能力仍在執行，請等候完成")
            if capability == "vision" and not (self.image or self.topic):
                raise ValueError("請先選擇圖片，或啟動時設定ROS相機")
            job_id = uuid.uuid4().hex
            directory = self.root / "jobs" / job_id
            directory.mkdir(parents=True)
            command = self._command(capability, text, directory)
            self.jobs[job_id] = {"id": job_id, "capability": capability, "text": text,
                                 "state": "RUNNING", "result": None, "created_at": time.time()}
            if capability == "vision":
                self.jobs[job_id]["camera_config"] = self.camera_config()
            self.lanes[lane] = job_id
            if capability == "navigation":
                self.nav_job, self.nav_run = job_id, None
            thread = threading.Thread(target=self._execute,
                                      args=(job_id, lane, command, directory), daemon=False)
            self.threads.append(thread)
            thread.start()
            return copy.deepcopy(self.jobs[job_id])

    def _command(self, capability, text, directory):
        python = sys.executable  # Keep the virtualenv path; resolving its symlink loses packages.
        if capability in {"knowledge", "vision"}:
            command = [python, "-u", "-m", "jenllm.support",
                       "ask" if capability == "knowledge" else "look"]
            if text:
                command.append(text)
            command += ["--runs-dir", str(directory / "support"),
                        "--model-config", str(ROOT / "configs/model.toml")]
            if capability == "knowledge":
                return command + ["--mcp", "--distro", self.distro]
            if self.image:
                return command + ["--image", str(self.image)]
            command += ["--topic", self.topic, "--domain-id", str(self.domain_id)]
            if self.sim_time:
                command.append("--sim-time")
            if self.compressed:
                command.append("--compressed")
            return ["bash", str(ROOT / "scripts/with_ros.sh"), *command]
        config_path = self._navigation_config(directory)
        if self.mode == "carter":
            return ["bash", str(ROOT / "scripts/with_ros.sh"), python, "-u",
                    str(ROOT / "scripts/run_minimal_demo.py"), "--agent", "--request", text,
                    "--output", str(directory / "carter-demo"), "--config", str(config_path),
                    "--enable-sim-motion"]
        return [python, "-u", "-m", "jenllm.cli", "task", str(ROOT / "missions/demo.json"),
                "--config", str(config_path), "--policy", "rules",
                "--request", text, "--runs-dir", str(directory / "navigation")]

    def _execute(self, job_id, lane, command, directory):
        result, code, timer = None, None, None
        try:
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            with self.lock:
                if self.closing:
                    raise RuntimeError("工作台在執行前已關閉")
                process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True,
                                           start_new_session=True)
                self.processes[job_id] = process
            timer = threading.Timer(600 if lane == "navigation" else 180,
                                    self._interrupt, args=(process,))
            timer.daemon = True
            timer.start()
            assert process.stdout is not None
            with (directory / "backend.log").open("w") as log:
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(payload, dict):
                        result = payload
            code = process.wait()
            if result is None and code != 0:
                result = {"state": "ERROR", "error_type": "BackendProcessFailure",
                          "detail": "後端未完成，請查看本次backend.log"}
        except Exception as error:
            result = {"state": "ERROR", "error_type": type(error).__name__}
        finally:
            if timer:
                timer.cancel()
            with self.lock:
                self.jobs[job_id].update(state="FINISHED" if code in {0, 2} else "ERROR",
                                         exit_code=code, result=result)
                self.processes.pop(job_id, None)
                self.lanes.pop(lane, None)
                if self.jobs[job_id]["capability"] == "motion" and (
                        not isinstance(result, dict) or result.get("state") not in {
                            "SUCCEEDED", "CANCELED", "FAILED"}):
                    save_path = directory / "motion" / "state.json"
                    save_path.parent.mkdir(exist_ok=True)
                    save_path.write_text(json.dumps({"state": "UNKNOWN", "stop_verified": False,
                                                     "detail": "執行結果未確認；暫停新控制任務"}))
                (directory / "job.json").write_text(json.dumps(
                    self.jobs[job_id], ensure_ascii=False, indent=2))

    @staticmethod
    def _interrupt(process):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGINT)
            except ProcessLookupError:
                pass

    def _discover_nav(self):
        if not self.nav_job or self.nav_run:
            return
        directory = self.root / "jobs" / self.nav_job
        paths = list(directory.glob("navigation/*/mission-state.json"))
        paths += list(directory.glob("carter-demo/batch/runs/*/mission-state.json"))
        if len(paths) == 1:
            self.nav_run = paths[0].parent

    def navigation(self, *, cancel=False):
        with self.lock:
            self._discover_nav()
            if self.nav_run is None:
                pending = self.lanes.get("navigation")
                nav_pending = pending and self.jobs[pending].get("capability") == "navigation"
                return {"state": "STARTING" if nav_pending else "NO_TASK",
                        "stop_verified": None, "message": "尚無可綁定的導航任務"}
            return request_cancel(self.nav_run) if cancel else read_status(self.nav_run)

    def snapshot(self):
        with self.lock:
            jobs = copy.deepcopy(list(self.jobs.values()))
            for job in jobs:
                if isinstance(job["result"], dict):
                    display = copy.deepcopy(job["result"])
                    for field in ("answer", "description", "detail"):
                        if isinstance(display.get(field), str):
                            display[field] = self.display_converter.convert(display[field])
                    job["display_result"] = display
            return {"mode": self.mode, "distro": self.distro,
                    "navigation_goals": copy.deepcopy(self.navigation_goals),
                    "navigation_domain": self.nav_domain,
                    "navigation_map": self.destination_map.info,
                    "camera_ready": bool(self.image or self.topic),
                    "camera_config": self.camera_config(),
                    "camera_source": self.topic or ("recorded_file" if self.image else None),
                    "jobs": jobs,
                    "navigation": self.navigation(), "motion": self.motion_status(),
                    "motion_busy": any(j.get("capability") == "motion" and j["state"] == "RUNNING"
                                       for j in self.jobs.values()), "session_path": str(self.root),
                    "support_busy": "support" in self.lanes,
                    "navigation_busy": "navigation" in self.lanes}

    def observation(self, job_id):
        with self.lock:
            if job_id not in self.jobs or self.jobs[job_id]["capability"] != "vision":
                raise ValueError("沒有這筆觀察紀錄")
            directory = self.root / "jobs" / job_id / "support"
            paths = list(directory.glob("*/observation.png"))
            if len(paths) != 1:
                raise ValueError("目前沒有可顯示的觀察影像")
            return paths[0].read_bytes()

    def close(self):
        with self.lock:
            self.closing = True
            self.navigation(cancel=True)
            self.cancel_motion()
            processes = list(self.processes.values())
        # Interrupt only process groups owned by this session; existing runners clean up ROS.
        for process in processes:
            try:
                os.killpg(process.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 45
        for thread in self.threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))
        return not any(t.is_alive() for t in self.threads)
