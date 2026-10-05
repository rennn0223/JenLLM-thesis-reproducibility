#!/usr/bin/env bash
# Source only this installed ROS distribution; pass commands as distinct arguments.
set -e
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ ! -f /opt/ros/jazzy/setup.bash ]]; then
    echo 'ROS Jazzy setup is missing: /opt/ros/jazzy/setup.bash' >&2
    exit 2
fi
source /opt/ros/jazzy/setup.bash
laser_overlay="$project_root/build/laser-filters-overlay/opt/ros/jazzy"
if [[ -f "$laser_overlay/share/ament_index/resource_index/packages/laser_filters" ]]; then
    export AMENT_PREFIX_PATH="$laser_overlay:${AMENT_PREFIX_PATH:-}"
    export LD_LIBRARY_PATH="$laser_overlay/lib:${LD_LIBRARY_PATH:-}"
fi
export ROS_DOMAIN_ID=42
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
unset ROS_LOCALHOST_ONLY
cd "$project_root"
if [[ $# -eq 0 ]]; then
    echo 'Usage: bash scripts/with_ros.sh <command> [arguments...]' >&2
    exit 2
fi
exec "$@"
