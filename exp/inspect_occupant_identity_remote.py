"""只读核对已记录占用 PID 的启动入口、工作目录与父进程，不输出完整参数。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
NODE = r'''
import datetime,json,os
from pathlib import Path
def identity(pid):
    proc=Path('/proc')/str(pid)
    row=dict(pid=pid,process_still_present=proc.exists())
    if not proc.exists(): return row
    try:
        argv=[x.decode(errors='replace') for x in (proc/'cmdline').read_bytes().split(b'\0') if x]
        row['process_name']=(proc/'comm').read_text().strip()[:60]
        row['working_directory']=str((proc/'cwd').resolve())[:240]
        row['entry_kind']='inline_python' if '-c' in argv else 'module' if '-m' in argv else 'script'
        if '-m' in argv and argv.index('-m')+1<len(argv): row['python_module']=argv[argv.index('-m')+1][:120]
        if '-c' not in argv:
            scripts=[x for x in argv[1:] if x.endswith('.py') and not x.startswith('-')]
            if scripts: row['script_entry']=scripts[0][:240]
        status=(proc/'status').read_text().splitlines()
        ppid=int(next(line.split()[1] for line in status if line.startswith('PPid:')))
        row['parent_pid']=ppid
        parent=Path('/proc')/str(ppid)
        if parent.exists():
            row['parent_name']=(parent/'comm').read_text().strip()[:60]
            pargv=[x.decode(errors='replace') for x in (parent/'cmdline').read_bytes().split(b'\0') if x]
            if '-m' in pargv and pargv.index('-m')+1<len(pargv): row['parent_python_module']=pargv[pargv.index('-m')+1][:120]
            scripts=[x for x in pargv[1:] if x.endswith('.py') and not x.startswith('-')]
            if scripts: row['parent_script_entry']=scripts[0][:240]
        ticks=int((proc/'stat').read_text().rsplit(')',1)[1].split()[19])
        boot=int(next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime ')))
        row['started_at_utc']=datetime.datetime.fromtimestamp(boot+ticks/os.sysconf('SC_CLK_TCK'),datetime.timezone.utc).isoformat()
    except (OSError,ValueError,StopIteration) as error: row['inspection_error']=type(error).__name__
    return row
print(json.dumps(dict(host=HOST,inspection_complete=True,processes=[identity(pid) for pid in PIDS])))
'''


def main():
    previous = ROOT / 'run/scripts/clock-occupant-inspection-20261204_210754/full-results.json'
    hosts = json.loads(previous.read_text())
    assert len(hosts) == 8 and all(h['inspection_complete'] for h in hosts)
    folder = ROOT / 'run/scripts' / ('clock-occupant-identity-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    def one(host):
        pids = sorted({p['pid'] for d in host['devices'] for p in d['processes']})
        source = ('HOST=' + repr(host['host']) + '\nPIDS=' + repr(pids) + '\n' + NODE).encode()
        argv = ['python3', '-B', '-'] if host['host'] == '141.61.54.180' else [
            'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host['host'], 'python3 -B -']
        with (folder / (host['host'] + '.log')).open('wb') as log:
            try:
                p = subprocess.run(argv, input=source, stdout=subprocess.PIPE, stderr=log, timeout=30)
                log.write(p.stdout)
                assert p.returncode == 0
                data = json.loads(p.stdout)
                return data
            except Exception as exc:
                return dict(host=host['host'], inspection_complete=False, error_type=type(exc).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, hosts))
    complete = all(r['inspection_complete'] for r in results)
    (folder / 'full-results.json').write_text(json.dumps(results, indent=2))
    compact = []
    for row in results:
        processes = row.get('processes', [])
        compact.append(dict(host=row['host'], inspection_complete=row['inspection_complete'],
                            still_present=sum(p['process_still_present'] for p in processes),
                            recorded_pid_count=len(processes), samples=processes[:1]))
    print(json.dumps(dict(status='passed' if complete else 'failed', inspection_complete=complete,
                          read_only=True, hosts=compact, log_dir=str(folder), processes_terminated=False)))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
