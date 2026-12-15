"""Resume after reconnect only if no earlier preparation is still active."""
import json
import os
import pathlib
import subprocess

import common
import prepare


def main():
    # Process command lines remain local. Export only the scoped count.
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(w)?(3([.][0-9]+)?)?[.]exe$' } "
          "| Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    p = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20)
    assert p.returncode == 0, 'Cannot establish prior PC process state'
    data = json.loads(p.stdout.lstrip('\ufeff')) if p.stdout.strip() else []
    if isinstance(data, dict):
        data = [data]
    prior = [r['ProcessId'] for r in data if r['ProcessId'] != os.getpid()
        and '/faststart_32c881e_64p/prepare.py' in (r.get('CommandLine') or '').replace('\\', '/')]
    assert not prior, 'Earlier preparation is still active; do not replay'
    assert not (common.WORK / 'offline-state.json').exists(), 'Saved PC result appeared; inspect before replay'
    probe = 'import json,pathlib; p=pathlib.Path('+repr(common.ROOT)+');print(json.dumps(dict(task_root_exists=p.exists())))'
    host = ('import subprocess\np=subprocess.run('+repr(['docker', 'exec', 'deepep_test', 'python3', '-B', '-c', probe])
        +',capture_output=True,text=True,timeout=15)\nassert p.returncode==0,p.stderr[-800:]\nprint(p.stdout)')
    remote = ('import subprocess\np=subprocess.run('+repr(['ssh', '-T', '-o', 'BatchMode=yes', '-o',
        'ConnectTimeout=8', 'root@7.248.102.61', 'python3 -B -'])+',input='+repr(host)
        +',capture_output=True,text=True,timeout=30)\nassert p.returncode==0,p.stderr[-900:]\nprint(p.stdout)')
    proof = common.jump(remote, 40)
    assert proof['task_root_exists'] is False, 'Task effects appeared since reconnect check; inspect before replay'
    common.save('reconnect-recovery-proof.json', dict(prior_pc_prepare_processes=0, **proof))
    import msvcrt
    common.WORK.mkdir(parents=True, exist_ok=True)
    with (common.WORK / 'prepare-live.lock').open('a+b') as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b'1');lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        return prepare.main()


if __name__ == '__main__':
    raise SystemExit(main())
