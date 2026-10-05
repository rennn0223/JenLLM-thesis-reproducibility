"""Best-effort process telemetry. Unavailable measurements are null, never zero."""

import csv
import os
import threading
import time
from pathlib import Path


class Telemetry:
    def __init__(self, log, backend):
        self.log, self.backend = log, backend
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.collect, daemon=True)

    def start(self):
        self.thread.start()

    def collect(self):
        previous = None
        with (self.log.path / "resources.csv").open("w") as stream:
            fields = ["wall_monotonic_s", "sim_time_s", "rtf", "process_cpu_s", "rss_bytes"]
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            while not self.stop.is_set():
                now = time.monotonic()
                sim, rss = None, None
                try:
                    sim = self.backend.node.get_clock().now().nanoseconds / 1e9
                except AttributeError:
                    pass
                try:
                    rss = int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf(
                        "SC_PAGE_SIZE"
                    )
                except (OSError, ValueError, IndexError):
                    pass
                rtf = None
                if previous and sim is not None and previous[1] is not None:
                    if sim >= previous[1] and now > previous[0]:
                        rtf = (sim - previous[1]) / (now - previous[0])
                writer.writerow(
                    dict(zip(fields, [now, sim, rtf, time.process_time(), rss], strict=True))
                )
                stream.flush()
                previous = (now, sim)
                self.stop.wait(1)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=2)
