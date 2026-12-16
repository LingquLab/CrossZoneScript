"""Retry 30-minute (1800s) wait-and-run for dual-group-m128-v5 (7e9a9c3) 64P BS256 V5 (receipt r6, fixed grep)."""
import json

import common
import run_v5

CLEANUP_ORPHAN_R5 = r'''import json as _json, os as _os, pathlib as _pathlib, signal as _signal, subprocess as _sp, time as _time
_lock = '/tmp/bs256-campaign-64p-dual_v5.lock'
_st_p = _pathlib.Path('/dev/shm/bs256-campaign-64p-20261216/benchmark-state-dual_v5.json')
if _st_p.is_file():
    _st = _json.loads(_st_p.read_text())
    if str(_st.get('run_id', '')).endswith('-r5') and _st.get('stage') == 'waiting_resources' and not _st.get('test_started'):
        _fu = _sp.run(['fuser', _lock], capture_output=True, text=True, timeout=5)
        for _tok in (_fu.stdout or '').split():
            if _tok.isdigit() and int(_tok) != _os.getpid():
                try:
                    _cmd = (_pathlib.Path('/proc') / _tok / 'cmdline').read_bytes().decode('utf-8', 'replace')
                    if 'python3' in _cmd:
                        _os.kill(int(_tok), _signal.SIGTERM)
                except OSError:
                    pass
        _time.sleep(1.0)
'''

RUN_SOURCE = CLEANUP_ORPHAN_R5 + '\n' + run_v5.RUN_SOURCE.replace("ONCE_TAG = 'r1'", "ONCE_TAG = 'r6'")


if __name__ == '__main__':
    result = common.jump(RUN_SOURCE, 2600)
    print(json.dumps(result))
    raise SystemExit(0 if result.get('pass_') else 1)
