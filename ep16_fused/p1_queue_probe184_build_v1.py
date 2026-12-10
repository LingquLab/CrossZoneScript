"""Fetch pinned probe source and compile in an isolated remote directory; no NPU launch."""
import base64, pathlib, subprocess, sys
from transport import find_ssh
REV = '659edf5114c4a52bddf24f5ab059d45c6721b152'
repo = pathlib.Path('p1-published-source')
assert not repo.exists()
p = subprocess.run(['git', 'clone', '--no-checkout', '--depth', '1', '--branch',
    'personal/l00826879-ep16-fused-rdma', 'https://github.com/qizhiliu0639/DeepEP.git', str(repo)],
    capture_output=True, timeout=180)
assert p.returncode == 0, 'Probe source fetch failed; no device launch'
assert subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip() == REV, 'Branch moved; no build'
files = ['deep_ep/include'] + ['tests/rdma/ep16_queue_probe' + suffix for suffix in
    ['.py', '.md', '_abi.hpp', '_host.cpp', '_kernel.cpp']]
archive = subprocess.check_output(['git', '-C', str(repo), 'archive', REV, *files])
remote = 'revision=' + repr(REV) + '\narchive=' + repr(base64.b64encode(archive).decode()) + '\n'
remote += pathlib.Path(__file__).with_name('p1_queue_probe184_build_remote.py').read_text()
p = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=remote,
                   capture_output=True, text=True, timeout=660)
print(p.stdout.strip())
if p.returncode:
    print('P1 build failed; inspect saved build receipt. ' + p.stderr[-400:], file=sys.stderr)
    sys.exit(1)
