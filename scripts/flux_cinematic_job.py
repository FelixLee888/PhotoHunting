#!/usr/bin/env python3
"""Detached local effect supervisor. Holds GPU gate through Florence restoration."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
WORKER = 'FelixsMacStudio-qwen4-mlx'
PROMPT = ('Enhance this real photograph with a cinematic look. Add warm lighting, richer colours '
          'and strong but balanced contrast. Preserve the composition, people, facial features, '
          'expressions, skin texture, hands, clothing, objects and background text. '
          'Do not add or remove objects. Keep it photorealistic.')


def swap_mb():
    output = subprocess.check_output(['/usr/sbin/sysctl', 'vm.swapusage'], text=True)
    match = re.search(r'used = ([0-9.]+)([MG])', output)
    if not match:
        raise RuntimeError('Cannot monitor system memory')
    return float(match[1]) * (1024 if match[2] == 'G' else 1)


def stop_child(child):
    if child is None or child.poll() is not None:
        return
    os.killpg(child.pid, signal.SIGTERM)
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--job', type=Path, required=True)
    parser.add_argument('--database', required=True)
    parser.add_argument('--gate-fd', type=int, required=True)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    args = parser.parse_args()
    # Validate inherited descriptor before doing anything to the worker.
    os.fstat(args.gate_fd)
    folder = args.job
    state = json.loads((folder / 'status.json').read_text())
    receipt = {'paused': False, 'resumed': False, 'worker': WORKER}
    child = None
    service = f'gui/{os.getuid()}/com.photohunting.florence.studio'
    plist = None
    failure = None

    def update(phase, message):
        state.update(state=phase, message=message)
        temp = folder / 'status.tmp'
        temp.write_text(json.dumps(state))
        temp.replace(folder / 'status.json')

    def interrupted(signum, frame):
        raise RuntimeError('Effect interrupted')

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        probe = subprocess.run(['launchctl', 'print', service], text=True, capture_output=True, timeout=10)
        if probe.returncode:
            raise RuntimeError('Florence service cannot be verified; no generation started')
        match = re.search(r'\n\s*path = (.+)', probe.stdout)
        if not match:
            raise RuntimeError('Cannot locate the existing Florence service configuration')
        plist = Path(match.group(1))
        pid_match = re.search(r'\n\s*pid = (\d+)', probe.stdout)
        pid = int(pid_match.group(1)) if pid_match else None
        receipt.update(plist=str(plist), original_pid=pid)
        deadline = time.monotonic() + 180
        # Backend's shared claim gate prevents new claims until this process exits.
        while True:
            with sqlite3.connect(f'file:{args.database}?mode=ro', uri=True, timeout=2) as db:
                count = db.execute("SELECT count(*) FROM media_items WHERE analysis_status='claimed' AND analysis_worker_id=?", (WORKER,)).fetchone()[0]
            if count == 0:
                break
            if time.monotonic() > deadline:
                raise RuntimeError('Florence is still processing a photo; try again later')
            time.sleep(.25)
        subprocess.run(['launchctl', 'bootout', service], check=True, timeout=15)
        receipt.update(paused=True, claims_at_pause=count)
        if pid:
            for _ in range(100):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError('Florence has not exited; no generation started')
        update('running', 'Creating FLUX Cinematic…')
        baseline = swap_mb()
        started = time.monotonic()
        command = [str(ROOT / '.venv-image-edit/bin/python'), str(ROOT / 'scripts/qwen_image_edit.py'),
                   '--engine', 'flux', '--input', str(folder / 'input.png'), '--output', str(folder / 'cinematic.png'),
                   '--prompt', PROMPT, '--steps', '4', '--width', str(args.width), '--height', str(args.height),
                   '--seed', '42', '--memory-gb', '16']
        samples = []
        with (folder / 'inference.log').open('w') as log:
            child = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            os.setpriority(os.PRIO_PROCESS, child.pid, 10)
            while child.poll() is None:
                elapsed = time.monotonic() - started
                current = swap_mb()
                samples.append({'seconds': round(elapsed, 1), 'swap_mb': current})
                if current - baseline > 2048:
                    raise RuntimeError('Effect stopped because memory pressure increased; try again later')
                if elapsed > 180:
                    raise RuntimeError('Effect exceeded its time limit; try again later')
                time.sleep(1)
        receipt.update(wall_seconds=round(time.monotonic()-started, 1), samples=samples, exit_code=child.returncode)
        if child.returncode != 0 or not (folder / 'cinematic.png').is_file():
            raise RuntimeError('FLUX could not create this effect. Please try again.')
    except BaseException as exc:
        print(repr(exc), flush=True)
        failure = str(exc) if isinstance(exc, RuntimeError) else 'Local AI effect failed. Please try again.'
    finally:
        # Ignore repeat shutdown signals while terminating the edit and restoring Florence.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            stop_child(child)
        finally:
            if receipt['paused']:
                update('restoring', 'Restoring Florence…')
                for _ in range(6):
                    try:
                        restored = subprocess.run(['launchctl', 'bootstrap', f'gui/{os.getuid()}', str(plist)], capture_output=True, timeout=15)
                        check = subprocess.run(['launchctl', 'print', service], capture_output=True, timeout=10)
                        if restored.returncode == 0 or check.returncode == 0:
                            receipt['resumed'] = True
                            break
                    except (subprocess.SubprocessError, OSError) as exc:
                        print(f'Restore attempt failed: {exc}', flush=True)
                    time.sleep(2)
                if not receipt['resumed']:
                    failure = 'Florence could not restart. Please restore its LaunchAgent before another edit.'
            (folder / 'florence-receipt.json').write_text(json.dumps(receipt, indent=2))
            update('failed' if failure else 'completed', failure or 'Ready. Adjust intensity and compare before downloading your copy.')
            os.close(args.gate_fd)
    return 1 if failure else 0


if __name__ == '__main__':
    sys.exit(main())
