"""Bridge重连后读取监控落盘进度和锁，同时取得新占用快照；不重放窗口。"""
import contextlib
import io
import json
from pathlib import Path
import sys

import snapshot


def main():
    root = Path.cwd() / 'run/npu-monitor'
    state_path = root / 'state.json'
    recovery = dict(state_exists=state_path.is_file(), requested_old_window=95,
                    old_window_receipt_exists=(root / 'window-000095.json').is_file())
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding='utf-8'))
        recovery['last_completed_window'] = state['last_completed_window']
        recovery['last_report_ended_china'] = state.get('last_report_ended_china')
        recovery['next_window_index'] = state['last_completed_window'] + 1
    receipt = root / 'window-000095.json'
    if receipt.is_file():
        report = json.loads(receipt.read_text(encoding='utf-8'))
        recovery['old_window'] = {key: report.get(key) for key in (
            'window_index', 'window_started_china', 'window_ended_china', 'all_hosts_completed',
            'cancelled', 'state_checkpoint_errors')}
    lock = root / 'monitor.lock'
    recovery['monitor_lock_busy'] = None
    if lock.is_file():
        with lock.open('r+b') as handle:
            try:
                if sys.platform == 'win32':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(handle, fcntl.LOCK_UN)
                recovery['monitor_lock_busy'] = False
            except OSError:
                recovery['monitor_lock_busy'] = True
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        snapshot.main()
    result = json.loads(captured.getvalue())
    result['monitor_recovery'] = recovery
    print(json.dumps(result))


if __name__ == '__main__':
    main()
