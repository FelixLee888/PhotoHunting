#!/usr/bin/env python3
"""Run an isolated, monitored Qwen test; stop only this child on severe swap growth."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
TRIAL=ROOT/'data/image-edit/trials/20261221-qwen21-sunset'

def swap_mb():
    output=subprocess.check_output(['/usr/sbin/sysctl','vm.swapusage'],text=True)
    match=re.search(r'used = ([0-9.]+)([MG])',output)
    if not match: raise RuntimeError('Could not read swap usage')
    return float(match[1])*(1024 if match[2]=='G' else 1)

def main():
    TRIAL.mkdir(parents=True,exist_ok=True)
    target=TRIAL/'enhanced.png'
    if target.exists(): raise SystemExit('Trial output already exists; choose a new trial rather than overwrite.')
    baseline=swap_mb();started=time.time();samples=[]
    command=[str(ROOT/'.venv-image-edit/bin/python'),str(ROOT/'scripts/qwen_image_edit.py'),'--engine','qwen21','--input',str(TRIAL/'input.png'),'--output',str(target),'--prompt','Enhance this real photograph naturally. Improve cloud detail and dynamic range. Add gentle warm sunset tones and slightly richer colours. Preserve the exact composition, airplane wing, sun position, horizon and all objects. Do not add or remove objects. Keep it photorealistic.','--steps','40','--width','512','--height','288','--memory-gb','32']
    env=dict(os.environ,HF_HUB_DISABLE_TELEMETRY='1',DO_NOT_TRACK='1',PYTHONUNBUFFERED='1')
    with (TRIAL/'inference.log').open('w') as log:
        child=subprocess.Popen(command,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        os.setpriority(os.PRIO_PROCESS,child.pid,10)
        (TRIAL/'trial.pid').write_text(str(child.pid))
        reason=None
        try:
            while child.poll() is None:
                current=swap_mb()
                samples.append({'elapsed_seconds':round(time.time()-started),'swap_mb':current})
                if current-baseline>2048:
                    reason='Stopped image-edit child because system swap grew by more than2GiB.'
                    os.killpg(child.pid,signal.SIGINT)
                    try:child.wait(timeout=2)
                    except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=10)
                    break
                time.sleep(1)
            code=child.wait()
        finally:
            if child.poll() is None: os.killpg(child.pid,signal.SIGTERM);child.wait(timeout=20)
            (TRIAL/'resource-monitor.json').write_text(json.dumps({'baseline_swap_mb':baseline,'exit_code':child.returncode,'stop_reason':reason,'samples':samples},indent=2))
            (TRIAL/'trial.pid').unlink(missing_ok=True)
    print(json.dumps({'exit_code':code,'stop_reason':reason,'elapsed_seconds':round(time.time()-started),'output':str(target) if target.exists() else None}),flush=True)
    return code

if __name__=='__main__':sys.exit(main())
