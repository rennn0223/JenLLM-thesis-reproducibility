"""Same Carter launch with an explicitly separate, recorded obstacle-pilot profile."""

import runpy
from pathlib import Path


def generate_launch_description():
    launch = runpy.run_path(str(Path(__file__).with_name("carter_nav2.launch.py")))
    return launch["generate_launch_description"](pilot=True)
