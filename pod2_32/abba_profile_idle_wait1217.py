"""Extend the existing five idle checks to at most twenty minutes in total."""
import json
from pathlib import Path
import runpy
import sys

import tilexr1216_ep16_controller as controller

original_wait_pair=controller.wait_pair


def wait_pair(selected,timeout=120):
    return original_wait_pair(selected,timeout=240)


if __name__=='__main__':
    controller.wait_pair=wait_pair
    target=Path(__file__).with_name('abba_pushonly_controller_parallel03.py')
    sys.argv=[str(target),'--phase','profile']
    print(json.dumps(dict(stage='ABBA_PROFILE_IDLE_WAIT_WINDOW',idle_attempts=5,seconds_per_attempt=240,
                         profile_only=True,other_processes_untouched=True)),flush=True)
    runpy.run_path(str(target),run_name='__main__')
