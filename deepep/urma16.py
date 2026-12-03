"""Fetch pinned DeepEP probe on Windows and deploy offline to .86 only."""
import json
from pathlib import Path
import shlex
import sys
from common import BASE, REPO, digest, emit, run, scp, ssh
from urma16_remote import SHA

HOST = '90.90.93.86'
REMOTE = BASE + '/urma-connect-' + SHA[:12]
ARTIFACTS = REPO.parent / ('DeepEP-urma-connect-' + SHA[:12])


def invoke(mode):
    command = 'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1; exec /usr/bin/python3 ' + shlex.quote(REMOTE + '/ops/urma16_remote.py') + ' ' + mode
    result = ssh(HOST, 'timeout 230s bash -c ' + shlex.quote(command), 'urma-' + mode, 250)
    print(result, end='', flush=True)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'build'
    if mode == 'build':
        ARTIFACTS.mkdir(parents=True, exist_ok=False)
        mirror = ARTIFACTS / 'source.git'
        run(['git', 'init', '--bare', str(mirror)], 'urma-mirror-init', 30)
        run(['git', '-C', str(mirror), 'fetch', '--no-recurse-submodules',
             'https://github.com/SilentEmotion/DeepEP.git', SHA], 'urma-source-fetch', 180)
        revision = run(['git', '-C', str(mirror), 'rev-parse', 'FETCH_HEAD'], 'urma-source-head', 15).strip()
        assert revision == SHA
        archive = ARTIFACTS / 'source.tar'
        run(['git', '-C', str(mirror), 'archive', '--format=tar', '--output=' + str(archive), SHA,
             'tools/urma_connect'], 'urma-archive', 30)
        manifest = ARTIFACTS / 'input.json'
        manifest.write_text(json.dumps({'revision': SHA, 'source_sha256': digest(archive)}))
        ssh(HOST, 'mkdir -p ' + shlex.quote(REMOTE + '/ops'), 'urma-mkdir', 30)
        for local, remote in ((archive, 'source.tar'), (manifest, 'input.json'),
                              (Path(__file__).with_name('urma16_remote.py'), 'ops/urma16_remote.py'),
                              (Path(__file__).with_name('tilexr_npu_status.py'), 'ops/npu_status.py')):
            scp(HOST, local, REMOTE + '/' + remote, 'urma-upload-' + Path(remote).name, 90)
        emit({'host': HOST, 'synchronized': True, 'revision': SHA, 'source_sha256': digest(archive)})
    assert mode in ('build', 'connect', 'read')
    invoke(mode)


if __name__ == '__main__':
    main()
