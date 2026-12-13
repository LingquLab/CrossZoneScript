import json
import os
import time
from pathlib import Path

runs = Path(os.environ['LOCALAPPDATA']) / 'MegaMoEBridge' / 'runs'
def load(run, sha):
    path = runs / run / 'state.json'
    try:
        state = json.loads(path.read_text(encoding='utf-8-sig'))
    except (FileNotFoundError, PermissionError, json.JSONDecodeError):
        return None
    assert state['candidate'] == sha
    return state

old_run = 'native-send-lookahead-5399f93-r28-timers'
old = load(old_run, '5399f93694431c2b99134da0d16833573684810f')
assert old and old['stage'] == 'complete'
before_send = {}
for tag in ('probe-first-native-mte', 'lookahead-native-mte', 'upstream-v0'):
    timing = old['timer'][tag]['64']
    assert timing['timer_protocol'] == 11
    fields = ('first_send_from_core_start', 'sched_poll_before_first_send_AIV1', 'last_submit_from_core_start')
    metrics = timing['core_windows']
    assert all(metrics[key]['lanes'] == 2048 for key in fields)
    before_send[tag] = {key: metrics[key]['median_us'] for key in fields}

run = 'native-send-first-da7e1e8-r29'
sha = 'da7e1e8ad78908f09242f35bc53979d1fd8a12b0'
phases = {}
deadline = time.monotonic() + 90
while True:
    for suffix in ('', '-clock-retry', '-timers'):
        current = load(run + suffix, sha)
        if current:
            times = {tag: values['64'] for tag, values in current.get('latency_us', {}).items() if '64' in values}
            phases[suffix.lstrip('-') or 'screen'] = dict(stage=current['stage'], completed_bs64_us=times)
    if any(p['completed_bs64_us'] or p['stage'].startswith(('running:latency-', 'failed:')) for p in phases.values()) or time.monotonic() >= deadline:
        break
    time.sleep(5)
print(json.dumps(dict(r28_archive=old_run, core_medians_us=before_send, r29_run=run, r29_phases=phases)))
