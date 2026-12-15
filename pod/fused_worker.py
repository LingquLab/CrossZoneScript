"""Container supervisor. cfg is injected by the controller."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def owned(root, run):
    tags = {f'MEGAMOE_TEST_ROOT={root}'.encode(), f'MEGAMOE_TEST_RUN_ID={run}'.encode()}
    rows = []
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if tags.issubset((proc/'environ').read_bytes().split(b'\0')):
                rows.append((int(proc.name), (proc/'stat').read_text().rsplit(')', 1)[1].split()[19]))
        except (OSError, ValueError, IndexError):
            continue
    return rows


def cleanup(root, run):
    for sig in [signal.SIGTERM, signal.SIGKILL]:
        rows = owned(root, run)
        if not rows:
            return 0
        for pid, start in rows:
            if (pid, start) in owned(root, run):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        time.sleep(2)
    return len(owned(root, run))


def competing_ranks(root,run):
    # Report a count only. No command lines, IDs or environment values leave the container.
    tags={f'MEGAMOE_TEST_ROOT={root}'.encode(), f'MEGAMOE_TEST_RUN_ID={run}'.encode()}
    count=0
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if (proc/'stat').read_text().rsplit(')',1)[1].split()[0]=='Z':
                continue
            fields=(proc/'environ').read_bytes().split(bytes(1))
            if tags.issubset(fields):
                continue
            keys={field.split(b'=',1)[0] for field in fields}
            if {b'MASTER_ADDR',b'MASTER_PORT',b'WORLD_SIZE',b'RANK'} <= keys or {b'RANK_TABLE_FILE',b'RANK_ID'} <= keys:
                count+=1
        except (FileNotFoundError,ProcessLookupError,PermissionError):
            continue
    return count


def worker(c):
    root = Path(c['root'])
    run = c['run']
    out = root/run
    if c['mode'] == 'stop':
        out.mkdir(exist_ok=True)
        (out/'stop').touch()
        (out/'stop-reason.json').write_text(json.dumps(dict(reason=c.get('stop_reason'),wall_time=time.time())))
        return dict(remaining=cleanup(root, run))
    assert (root/'revision.txt').read_text().strip() == c['sha']
    if c['mode']=='contenders':
        return dict(count=competing_ranks(root,run))
    if c['mode'] in ('ready','go'):
        pids={pid for pid,_ in owned(root,run)}
        prepared={int(x.name.split('-')[-1]) for x in out.glob('cpu-ready-*')}
        ready=len(prepared & pids)
        if c['mode']=='go':
            assert ready==8 and not (out/'stop').exists()
            (out/'go').touch(exist_ok=False)
        return dict(ready=ready)
    if c['mode'] == 'paused':
        return dict(valid=(out/'stop').is_file() and not (out/'owned.json').exists()
                    and not owned(root, run))
    assert hashlib.sha256((root/'artifacts.sha256').read_bytes()).hexdigest() == c['manifest']
    subprocess.run(['sha256sum', '-c', 'artifacts.sha256'], cwd=root, check=True, stdout=subprocess.DEVNULL)
    if c['mode'] == 'check':
        if c['node'] == 0:
            import socket
            with socket.socket() as sock:
                sock.bind(('', c['port']))
        return dict(valid=not out.exists() and not owned(root, run))
    assert c['mode'] == 'launch'
    out.mkdir()
    env = {k:v for k,v in os.environ.items() if not k.startswith(('DG_', 'DEEP_GEMM_'))}
    env.update(MEGAMOE_TEST_ROOT=str(root), MEGAMOE_TEST_RUN_ID=run,
               PYTHONPATH=str(root/'src'), OMP_NUM_THREADS='1', TMPDIR=str(root/'tmp'),
               DG_JIT_CACHE_DIR=str(root/'jit'), HCCL_NPU_SOCKET_PORT_RANGE='auto',
               PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1')
    env.update(RANK=str(c['node']),WORLD_SIZE='8',MASTER_ADDR=c['master'],MASTER_PORT=str(c['port']))
    (out/'preload.py').write_text(PRELOAD)
    command = [sys.executable,str(out/'preload.py'),'--dispatch-variant','inline','--num-processes','8',
               '--hidden','5120','--intermediate-hidden','2304','--num-experts','384','--num-topk','6',
               '--num-tokens','1024','--num-shared-experts','1','--routing','balanced','--num-correctness-tests','2',
               '--skip-prof','--clock-align','1','--timer-warmups','3','--timer-dir',str(out/'traces')]
    with (out/'worker.log').open('x') as log:
        proc = subprocess.Popen(command, cwd=root/'src', env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            (out/'owned.json').write_text(json.dumps(dict(config=c, pid=proc.pid, processes=owned(root,run))))
            deadline = time.monotonic()+1070
            while proc.poll() is None and not (out/'stop').exists() and time.monotonic() < deadline:
                if (out/'go').is_file():
                    deadline=min(deadline,time.monotonic()+390)
                time.sleep(.5)
            reason = 'launcher_exited' if proc.poll() is not None else (
                'stop_marker' if (out/'stop').exists() else 'worker_timeout')
            (out/'before-cleanup.json').write_text(json.dumps(dict(
                reason=reason, launcher_rc=proc.poll(), remaining_seconds=deadline-time.monotonic(),
                wall_time=time.time())))
        finally:
            left = cleanup(root,run)
        result = dict(rc=proc.wait(timeout=10), remaining=left, reason=reason)
        (out/'exit.json').write_text(json.dumps(result))
        return result


if __name__ == '__main__':
    print(json.dumps(worker(cfg)))
