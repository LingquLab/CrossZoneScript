"""从绿区 PC 经 ModelArts 入口发现并验证指定作业的 worker SSH。"""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

import modelarts_worker_ssh_v2 as worker_ssh


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', required=True, help='包含 job_page 的 JSON 文件')
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    parsed = worker_ssh.parse_job_text(args['job_page'])
    assert parsed['entry'] and parsed['key_pair'] and parsed['workers']
    assert not parsed['warnings'], parsed['warnings']
    key = worker_ssh.find_private_key(parsed['key_pair'])
    assert key is not None, 'Matching existing private key unavailable'
    info_code = (
        'import glob,json,os,socket; '
        'print(json.dumps(dict(uid=os.getuid(),hostname=socket.gethostname(),'
        'npu_count=sum(p.rsplit("/",1)[-1][7:].isdigit() '
        'for p in glob.glob("/dev/davinci[0-9]*")))))'
    )
    remote = worker_ssh.build_remote_script(
        parsed['workers'], 30000, 30200, 31000,
        'python3 -c ' + shlex.quote(info_code), None, job_id=parsed['job_id'],
    )
    # 用临时 known_hosts 核验已有记录；不改远端 SSH 配置或持久信任记录。
    remote = remote.replace(
        'import concurrent.futures, json, os, socket, subprocess',
        'import concurrent.futures, json, os, socket, subprocess, tempfile, pathlib, shutil\n'
        '_tmp = tempfile.TemporaryDirectory(prefix="modelarts-connect-")\n'
        '_known = pathlib.Path(_tmp.name) / "known_hosts"\n'
        '_existing = pathlib.Path.home() / ".ssh/known_hosts"\n'
        'shutil.copyfile(_existing, _known) if _existing.is_file() else _known.touch()',
    ).replace('"StrictHostKeyChecking=no"', '"StrictHostKeyChecking=accept-new"')
    remote = remote.replace('"UserKnownHostsFile=/dev/null"', '"UserKnownHostsFile=" + str(_known)')
    remote = remote.replace(
        'with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(16, len(target_workers)))) as ex:',
        'def safe_run(item):\n'
        '    try: return run_on_worker(item)\n'
        '    except (OSError, subprocess.TimeoutExpired) as error:\n'
        '        return {"name":item[1][0],"ip":item[1][1],"ok":False,"error":type(error).__name__}\n\n'
        'with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(4, len(target_workers)))) as ex:',
    ).replace('ex.map(run_on_worker, target_workers)', 'ex.map(safe_run, target_workers)')
    remote = remote.replace('capture_output=True, text=True)\nfor ln in df_proc',
                            'capture_output=True, text=True, timeout=8)\nfor ln in df_proc')
    compile(remote, '<modelarts-remote>', 'exec')
    entry = parsed['entry']
    native = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    executable = str(native) if native.is_file() else shutil.which('ssh')
    assert executable, 'SSH client unavailable'
    result = dict(job_id=parsed['job_id'], entry=entry, worker_count=parsed['worker_count'],
                  read_only=True, configuration_modified=False, new_credentials_installed=False)
    with tempfile.TemporaryDirectory(prefix='modelarts-connect-') as directory:
        known = Path(directory) / 'known_hosts'
        existing = Path.home() / '.ssh/known_hosts'
        shutil.copyfile(existing, known) if existing.is_file() else known.touch()
        command = [executable, '-T', '-i', str(key), '-o', 'IdentitiesOnly=yes',
                   '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no',
                   '-o', 'ConnectTimeout=8', '-o', 'ConnectionAttempts=1',
                   '-o', 'StrictHostKeyChecking=accept-new',
                   '-o', 'UserKnownHostsFile=' + known.as_posix(),
                   '-p', str(entry['port']), entry['user'] + '@' + entry['host'], 'python3 -']
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=dict(os.environ, SSH_ASKPASS_REQUIRE='never'))
        try:
            stdout, stderr = process.communicate(remote.encode('utf-8'), timeout=150)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate(timeout=5)
            result['timed_out'] = True
        rows = [line[len('__MA_JSON__'):] for line in stdout.decode('utf-8', 'replace').splitlines()
                if line.startswith('__MA_JSON__')]
        result['entry_exit_code'] = process.returncode
        if process.returncode != 0 or len(rows) != 1 or result.get('timed_out'):
            result.update(all_ok=False, error_tail=stderr.decode('utf-8', 'replace')[-1000:])
        else:
            payload = json.loads(rows[0])
            workers = []
            for item in payload['workers']:
                worker = {k: item[k] for k in ('name', 'ip', 'ssh_target', 'ssh_port', 'discovery', 'ok', 'error') if k in item}
                if item.get('ok'):
                    try:
                        info = json.loads(item['stdout'].splitlines()[-1])
                        worker.update({k: info[k] for k in ('uid', 'hostname', 'npu_count')})
                        worker['ok'] = info['uid'] == 0 and bool(info['hostname'])
                    except (ValueError, KeyError, IndexError):
                        worker.update(ok=False, error='Invalid worker identity response')
                elif item.get('stderr'):
                    worker['error'] = item['stderr'][-600:]
                workers.append(worker)
            result.update(workers=workers, queried_count=len(workers),
                          all_ok=len(workers) == parsed['worker_count'] and all(w['ok'] for w in workers))
    Path('modelarts-connect-result.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get('all_ok') else 1


if __name__ == '__main__':
    raise SystemExit(main())
