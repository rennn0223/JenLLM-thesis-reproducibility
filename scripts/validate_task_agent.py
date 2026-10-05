"""Two bounded Carter episodes: graph navigation/status, then graph cancellation."""

import argparse
import json
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--enable-sim-motion', action='store_true')
    args = parser.parse_args()
    if not args.enable_sim_motion:
        parser.error('--enable-sim-motion required')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for case in ('arrival', 'cancel'):
        folder = output / case
        with (output / f'{case}.log').open('w') as stream:
            process = subprocess.Popen([
                sys.executable, str(ROOT / 'scripts/run_minimal_demo.py'), '--agent',
                '--request', '請前往 demo_goal，一次就好。', '--output', str(folder),
                '--enable-sim-motion',
            ], cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
            checked = False
            deadline = time.monotonic() + 420
            try:
                while process.poll() is None and time.monotonic() < deadline:
                    paths = list((folder / 'batch/runs').glob('*/mission-state.json'))
                    if paths and not checked:
                        state = json.loads(paths[0].read_text())
                        task = state.get('current_task', {})
                        distance = task.get('goal_distance_m')
                        ready = task.get('state') == 'RUNNING'
                        if case == 'cancel':
                            ready = ready and distance is not None and distance < 1.65
                        if ready:
                            request = '現在任務進度如何？' if case == 'arrival' else '取消目前的任務。'
                            command = [sys.executable, '-m', 'jenllm.cli', 'task',
                                       str(ROOT / 'missions/minimal-demo.json'), '--config',
                                       str(ROOT / 'configs/demo.toml'), '--policy', 'rules',
                                       '--request', request, '--target-run', str(paths[0].parent),
                                       '--runs-dir', str(output / f'{case}-control')]
                            result = subprocess.run(command, cwd=ROOT, capture_output=True,
                                                    text=True, timeout=90)
                            (output / f'{case}-control.log').write_text(result.stdout + result.stderr)
                            (output / f'{case}-trigger.json').write_text(json.dumps({
                                'snapshot_before_command': state, 'control_exit_code': result.returncode,
                            }, indent=2) + '\n')
                            checked = True
                    time.sleep(.2)
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                code = process.wait(timeout=90)
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    process.wait(timeout=90)
        result = json.loads((folder / 'demo-result.json').read_text())
        expected = 'SUCCEEDED' if case == 'arrival' else 'CANCELED'
        control = list((output / f'{case}-control').glob('*/task-agent-result.json'))
        selected = json.loads(control[0].read_text()) if len(control) == 1 else {}
        passed = (checked and result.get('state') == expected and result.get('stop_verified') is True
                  and selected.get('selected_skill') == ('status' if case == 'arrival' else 'cancel')
                  and selected.get('error') is None and code == (0 if case == 'arrival' else 2))
        verdict = {'case': case, 'passed': passed, 'wrapper_exit_code': code,
                   'mission_result': result, 'control_result': selected}
        (output / f'{case}-verification.json').write_text(json.dumps(verdict, indent=2) + '\n')
        print(json.dumps(verdict, ensure_ascii=False), flush=True)
        if not passed:
            raise SystemExit(2)


if __name__ == '__main__':
    main()
