"""只读核对 AEEA 保存的资源门禁、控制器和本任务进程，不重跑测试。"""
import json
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import sparse_perf_status1217 as saved

OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_rotate_aeea_ep16')
NODE = saved.NODE.replace('pod3sparse1217', 'pod3rotate1218')
PROGRAM = saved.PROGRAM.replace('pod3sparse1217', 'pod3rotate1218').replace(
    'SPARSE_ABBA_SAVED_PERFORMANCE_STATUS', 'ROTATE_AEEA_SAVED_PERFORMANCE_STATUS')


def main():
    saved.driver.OUTPUT = OUTPUT
    program = 'opts=' + repr(saved.OPTS) + '\nnode_source=' + repr(NODE) + '\n' + PROGRAM
    code, rows = saved.driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                    source=program, timeout=80, label='rotate-perf-saved-status')
    assert code == 0 and len(rows) == 1
    logs = []
    for path in sorted(OUTPUT.glob('rotate-perf-run-*.log')):
        events = []
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            if not line.startswith('{'):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            events.append({key: row[key] for key in ('stage', 'phase', 'error', 'detail', 'selected_nodes',
                           'occupancy', 'processes_stopped') if key in row})
        logs.append(dict(name=path.name, events=events[-4:]))
    print(json.dumps(dict(stage='ROTATE_AEEA_SAVED_DRIVER_LOGS', logs=logs,
                         new_npu_tests=0, tests_reexecuted=False, processes_stopped=0)), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
