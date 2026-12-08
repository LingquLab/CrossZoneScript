"""Stage an exact TileXR commit on .188 and check the requested EP16 batch over SSH."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
HOST = 'root@90.90.93.188'
DEPS = '/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'
TOOLKIT = '/usr/local/Ascend/cann-9.2.T101/set_env.sh'
WINDOWS_SSH = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
SSH = str(WINDOWS_SSH) if WINDOWS_SSH.is_file() else shutil.which('ssh')
SCP = str(WINDOWS_SSH.with_name('scp.exe')) if WINDOWS_SSH.is_file() else shutil.which('scp')
OPTIONS = ['-o', 'ConnectTimeout=12', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes']


def command(argv, log, *, timeout, data=None):
    result = subprocess.run(argv, input=data, capture_output=True, timeout=timeout)
    with Path(log).open('ab') as stream:
        stream.write(result.stdout)
        stream.write(result.stderr)
    return result


def ssh(argv, log, *, timeout=60, data=None):
    return command([SSH, *OPTIONS, HOST, shlex.join(argv)], log, timeout=timeout, data=data)


def prepare(root, revision, log, profile_mode="full"):
    current = ssh(['bash', '-c', f'test -f {root}/build-revision && cat {root}/build-revision'], log)
    if current.returncode == 0:
        return current.stdout.decode().strip() == revision
    with tempfile.TemporaryDirectory(prefix='ubx-hybrid-src-', dir=Path.cwd()) as temporary:
        workspace = Path(temporary).resolve()
        archive = workspace / 'source.tar.gz'
        commands = [['git', 'init', '--quiet', str(workspace)],
                    ['git', '-c', 'http.https://github.com/.sslVerify=false', '-C', str(workspace),
                     'fetch', '--depth=1', '--no-tags', 'https://github.com/LingquLab/TileXR.git', revision],
                    ['git', '-C', str(workspace), 'archive', '--format=tar.gz', '-o', str(archive),
                     revision, 'dispatch/dispatch-release', 'src/comm/rdma', 'src/include', 'src/comm/tilexr_log.h']]
        for argv in commands:
            if command(argv, log, timeout=240).returncode:
                return False
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if ssh(['mkdir', '-p', root], log).returncode:
            return False
        if command([SCP, *OPTIONS, str(archive), f'{HOST}:{root}/source.tar.gz'], log, timeout=240).returncode:
            return False
        result = ssh(['bash', '-s', '--', root, DEPS+'/runtime-install', TOOLKIT, revision, digest, DEPS, profile_mode],
                     log, timeout=720, data=(HERE/'build.sh').read_bytes().replace(b'\r\n',b'\n'))
        return result.returncode==0 and json.loads(result.stdout)['built']


EVIDENCE = r"""
from pathlib import Path
import json,re,sys
root=Path(sys.argv[1])
case=sys.argv[2]
status=root/'build-status.txt'
result={'build_status':status.read_text().strip() if status.exists() else None,
        'case_dir':(root/case).exists(),'summary':(root/case/'summary.json').exists()}
candidates=[root/(case+'-controller.log'),root/case/'rank0/worker.log',root/case/'rank15/worker.log']
if result['build_status'] != 'complete 0':
    candidates.append(root/'build.log')
for candidate in candidates:
    if not candidate.is_file():continue
    lines=candidate.read_text(errors='replace').splitlines()
    hits=[line.strip() for line in lines if re.search(r'\berror\b|failed|timeout|mismatch|unsupported|invalid|AssertionError|RuntimeError|UBX_HAVE_NDA',line,re.I)]
    scrub=lambda line: re.sub(r'[\x00-\x1f\x7f]+',' ',line).replace(str(root),'<run>')[:200]
    result[candidate.parent.name+'/'+candidate.name if candidate.parent!=root else candidate.name]=[scrub(line) for line in hits[-3:]]
from collections import Counter
codes=Counter()
for candidate in (root/case).glob('rank*/worker.log'):
    for code in re.findall(r'(?:set device|clock warmup completion|dispatch completion|open EP16 NDA provider|create EP16 directed QPs|connect EP16 directed QPs|register EP16 RDMA memory|export EP16 RDMA views or validate queue capacity): -?[0-9]+', candidate.read_text(errors='replace')):
        codes[code]+=1
result['worker_codes']=dict(codes)
controller=root/(case+'-controller.log')
body=controller.read_text(errors='replace') if controller.is_file() else ''
result['blocked_phase']=('occupancy' if any(marker in body for marker in ('NPU occupation persists','NPU devices did not stay idle','NPU devices remained occupied'))
                         else 'calibration' if 'clock calibration failed' in body else None)
counts=root/(case+'-cleanup.json')
if counts.exists():result['cleanup']=json.loads(counts.read_text())
progress=root/case/'warmup-progress.json'
if progress.is_file():result['warmup_progress']=json.loads(progress.read_text())
print(json.dumps(result,separators=(',',':')))
"""


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision, batch, attempt = args['revision'], str(args['bs']), str(args['attempt'])
    mode = args.get('mode')
    selection = mode if mode is not None else str(args.get('percent', 50))
    settle_seconds = int(args.get('settle_seconds', 0))
    wait_idle_seconds = int(args.get('wait_idle_seconds', 0))
    assert re.fullmatch('[a-f0-9]{40}',revision)
    assert batch in ('32','64','128','256','512') and re.fullmatch('[0-9]{1,2}',attempt)
    assert selection == 'bound-peer' or re.fullmatch(r'(?:0|[1-9][0-9]?)(?:\.[05])?', selection) and float(selection) <= 50
    assert 0 <= settle_seconds <= 15
    assert 0 <= wait_idle_seconds <= 300
    profile_mode = args.get('profile_mode', 'full')
    assert profile_mode in ('full', 'core-total')
    root = '/root/ubx-ep16-hybrid-' + revision[:12]
    if profile_mode == 'core-total':
        root += '-core-total'
    case = f'bs{batch}-{profile_mode}-rdma{selection}-{attempt}'
    log=case+'-green.log'
    if not args.get('read_only') and prepare(root, revision, log, profile_mode):
        shell = ('set -e; source '+shlex.quote(TOOLKIT)+' >/dev/null; export LD_LIBRARY_PATH='
                 +shlex.quote(DEPS+'/runtime-install/lib:'+DEPS+'/runtime-install/lib64:'+root+'/dispatch-build')
                 +':"${LD_LIBRARY_PATH:-}"; exec '+shlex.join(
                     ['python3','-',root,revision,batch,attempt,selection,str(settle_seconds),
                      str(wait_idle_seconds), profile_mode]))
        result=ssh(['bash','-lc',shell],log,timeout=490+2*wait_idle_seconds,
                   data=(HERE/'run_remote.py').read_bytes())
        if result.returncode==0:
            print(json.dumps(json.loads(result.stdout),separators=(',',':')))
            return 0
    evidence=ssh(['python3','-',root,case],log,data=EVIDENCE.encode())
    if evidence.returncode==0:
        row=json.loads(evidence.stdout)
    else:
        row={'ssh_exit':evidence.returncode}
    print(json.dumps(row,separators=(',',':')))
    return 0 if args.get('read_only') else 1


if __name__=='__main__':
    raise SystemExit(main())
