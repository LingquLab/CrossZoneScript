"""Compile pinned P2 headers using the passing BS512 JIT source; no NPU launch."""
import base64, json, pathlib, subprocess, sys
from transport import find_ssh
REV = 'ac81daf2dc25e6e080567f598b1515fd6b9c043f'
repo = pathlib.Path('p2-published-source')
assert not repo.exists()
subprocess.run(['git', 'init', str(repo)], capture_output=True, check=True, timeout=20)
p = subprocess.run(['git', '-C', str(repo), 'fetch', '--depth', '1',
    'https://github.com/qizhiliu0639/DeepEP.git', REV], capture_output=True, timeout=180)
assert p.returncode == 0, 'Pinned probe source fetch failed; no device launch'
assert subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'FETCH_HEAD'], text=True).strip() == REV
files = ['deep_ep/include']
archive = subprocess.check_output(['git', '-C', str(repo), 'archive', REV, *files])
remote = 'revision=' + repr(REV) + '\narchive=' + repr(base64.b64encode(archive).decode()) + '\n'
remote += pathlib.Path(__file__).with_name('p2_stage_submit184_build_remote.py').read_text()
p = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=remote,
                   capture_output=True, text=True, timeout=660)
print(p.stdout.strip())
if p.returncode:
    detail=json.loads(p.stdout).get('error','') if p.stdout.strip().startswith('{') else p.stderr
    print('P2 build failed: ' + detail[-1600:], file=sys.stderr)
    sys.exit(1)
