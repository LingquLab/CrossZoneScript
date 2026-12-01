# Copyright (c) 2026 TileXR Project.
# Recover bounded deployment evidence and controller liveness without replaying work.
import ast
import base64
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import time
import zlib

from source_check import BASE, CONTROLLER_SHA


def main():
    result = {'read_only': True, 'operation_repeated': False, 'kernel_launch_requested': False,
              'observed_unix': time.time(), 'stages': {}, 'windows_free_gib': round(shutil.disk_usage(BASE).free / 2**30, 1)}
    for task in ['glm52-prefill-prepare-download', 'glm52-prefill-download-weights', 'glm52-prefill-framework-base']:
        item = {}
        for suffix, label in [('-1.json', 'saved_result'), ('-1-receipt.json', 'receipt')]:
            path = BASE / (task + suffix)
            item[label + '_exists'] = path.is_file()
            if path.is_file():
                try:
                    assert path.stat().st_size < 50000
                    item[label] = json.loads(path.read_text())
                except (ValueError, OSError):
                    item[label] = {'status': 'READ_INCOMPLETE'}
        if item.get('receipt', {}).get('pid'):
            pid = int(item['receipt']['pid'])
            command = "$p=Get-CimInstance Win32_Process -Filter 'ProcessId = " + str(pid) + "';if($p){[pscustomobject]@{pid=$p.ProcessId;started_unix=([DateTimeOffset]$p.CreationDate).ToUnixTimeSeconds()}|ConvertTo-Json -Compress}"
            process = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command], capture_output=True, text=True, timeout=20)
            item['controller_probe_exit_code'] = process.returncode
            if process.returncode == 0:
                observed = json.loads(process.stdout) if process.stdout.strip() else None
                item['controller_pid_present'] = observed is not None
                if observed and item['receipt'].get('started_unix'):
                    item['controller_creation_matches_receipt'] = abs(observed['started_unix'] - item['receipt']['started_unix']) < 10
        result['stages'][task] = item
    code = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(code).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    remote = Path(__file__).with_name('progress_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(remote, 9)).decode()) + ')))'
    process = subprocess.run(['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'], '-p', '31815', settings['HOST'], 'python3 -c ' + shlex.quote(launcher)], capture_output=True, text=True, timeout=40)
    (BASE / 'glm52-progress-recovery-1.stderr').write_text(process.stderr)
    result['remote'] = json.loads(process.stdout) if process.returncode == 0 else {'status': 'UNKNOWN', 'ssh_exit_code': process.returncode}
    output = json.dumps(result)
    assert len(output.encode()) < 60000
    print(output)
    return 0 if process.returncode == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
