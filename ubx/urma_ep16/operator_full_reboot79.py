"""Reboot explicitly authorized server79 once and confirm a new boot before testing.

Keep a green-local journal so an interrupted reboot is inspected instead of replayed.
Only query recovery state; device resets and unrelated cleanup are not performed.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time

IDENTITY = '''import json,os,pathlib,socket
assert os.geteuid()==0 and socket.gethostname()=='root-79'
print(json.dumps({'hostname':socket.gethostname(),'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'uptime_seconds':float(pathlib.Path('/proc/uptime').read_text().split()[0])}))
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host'] == 'root@90.90.93.79'
    request = args['request_id']
    assert re.fullmatch('server79-full-bs512-reboot-[1-9][0-9]*', request)
    journal = Path(request+'.green.json')
    assert not journal.exists(), 'reboot journal exists; inspect boot ID rather than replaying reboot'
    windows = Path(os.environ.get('WINDIR', 'C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh = str(windows) if windows.exists() else shutil.which('ssh')
    options = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'ServerAliveInterval=4', '-o', 'ServerAliveCountMax=1']

    def identity():
        result = subprocess.run([ssh, *options, args['host'], shlex.join(['python3', '-I', '-'])],
                                input=IDENTITY.encode(), capture_output=True, timeout=15)
        if result.returncode:
            return None
        return json.loads(result.stdout)

    before = identity()
    assert before and re.fullmatch('[0-9a-f-]{36}', before['boot_id']), 'pre-reboot identity unavailable'
    state = dict(host=args['host'], request_id=request, before=before, phase='prepared',
                 reboot_command_started=False, reboot_confirmed=False)

    def save():
        temporary = journal.with_suffix('.tmp')
        with temporary.open('w', encoding='utf-8') as stream:
            json.dump(state, stream);stream.flush();os.fsync(stream.fileno())
        temporary.replace(journal)

    save()
    state.update(phase='issuing reboot', reboot_command_started=True)
    save()
    started = time.monotonic()
    try:
        result = subprocess.run([ssh, *options, args['host'], 'systemctl', 'reboot'],
                                capture_output=True, timeout=30)
        Path(request+'-command.green.log').write_bytes(result.stdout+result.stderr)
        state['command_exit'] = result.returncode
    except subprocess.TimeoutExpired:
        state['command_exit'] = None
    state['phase'] = 'waiting for a new boot'
    save()
    while time.monotonic()-started < 600:
        try:
            after = identity()
            if after and after['boot_id'] != before['boot_id']:
                state.update(after=after, reboot_confirmed=True, phase='waiting for NPU query')
                save()
                probe = subprocess.run([ssh, *options, args['host'], 'npu-smi', 'info'],
                                       capture_output=True, timeout=25)
                if probe.returncode == 0:
                    state.update(phase='complete', npu_smi_exit=0,
                                 elapsed_seconds=round(time.monotonic()-started, 1))
                    save();print(json.dumps(state));return
        except (subprocess.TimeoutExpired, ValueError, OSError):
            pass
        time.sleep(5)
    state.update(phase='recovery not confirmed within bounded window',
                 elapsed_seconds=round(time.monotonic()-started, 1))
    save();print(json.dumps(state));raise SystemExit(10)


if __name__ == '__main__':
    main()
