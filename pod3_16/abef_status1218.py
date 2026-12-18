"""只读检查58/59的ABEF控制器、预检和已有rank记录，不重跑测试。"""
import json
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import sparse_perf_status1217 as saved

OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_abef_ep16')
NODE = saved.NODE.replace('pod3sparse1217', 'pod3abef1218')
NODE = NODE.replace('errors=[]', "errors=[]\npreflight=root/'pod3abef1218/ep16'/('device-preflight-node'+str(node)+'.log')")
NODE = NODE.replace("if folder.is_dir():\n for path in sorted(folder.glob('node*/*.log'))[:4]:",
    "paths=sorted(folder.glob('node*/*.log'))[:4]+[preflight]\nfor path in paths:\n if path.is_file():")
NODE = NODE.replace("'SyntaxError:')", "'SyntaxError:','FileNotFoundError:','ValueError:','TypeError:')")
NODE = NODE.replace('node=node,case_exists=', 'node=node,preflight_log_exists=preflight.is_file(),case_exists=')
PROGRAM = saved.PROGRAM.replace('pod3sparse1217', 'pod3abef1218').replace(
    'SPARSE_ABBA_SAVED_PERFORMANCE_STATUS', 'ABEF_SAVED_PERFORMANCE_STATUS')
PROGRAM = PROGRAM.replace("'ranks','host_lock_held')", "'ranks','host_lock_held','diagnostics')")
PROGRAM = PROGRAM.replace("idle=read(report/'idle.json',{})", """preflight=read(report.parent/'device-preflight.json',[])
preflight=[{key:row[key] for key in ('node','status','exit_code','process_exit','child_exits','host_lock_held') if key in row} for row in preflight]
idle=read(report/'idle.json',{})""")
PROGRAM = PROGRAM.replace('node_results=receipts,nodes=nodes,', 'device_preflight=preflight,node_results=receipts,nodes=nodes,')


def main():
    saved.driver.OUTPUT = OUTPUT
    source = 'opts=' + repr(saved.OPTS) + '\nnode_source=' + repr(NODE) + '\n' + PROGRAM
    code, rows = saved.driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                    source=source, timeout=90, label='abef-saved-status')
    assert code == 0 and len(rows) == 1
    logs = []
    for path in sorted(OUTPUT.glob('abef-perf-run-*.log')):
        events, errors = [], []
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            value = line.strip()
            if value.startswith(('AssertionError:', 'RuntimeError:', 'FileNotFoundError:', 'SyntaxError:')):
                errors.append(value[:300])
            if not line.startswith('{'):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            events.append({key:row[key] for key in ('stage','phase','error','detail','selected_nodes','occupancy','processes_stopped') if key in row})
        logs.append(dict(name=path.name, events=events[-5:], terminal_errors=errors[-3:]))
    print(json.dumps(dict(stage='ABEF_SAVED_DRIVER_LOGS',logs=logs,new_npu_tests=0,tests_reexecuted=False)),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
