"""Download the candidate in green, then build four isolated EP32 snapshots."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess as sp
import sys
import tarfile

from node_preload import PIN

OUTPUT = Path('D:/1-code/261209_mega/profiling/1215_route_preload')
REMOTE = PurePosixPath('/home/cyj/combine32-compare/routepreload1215/recipe')
FILES = ('node_preload.py', 'node_build.py', 'make_bench.py', 'node_case.py')
OPTS = ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
        '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=8']


def base():
    ssh = shutil.which('ssh.exe') or shutil.which('ssh')
    return [ssh, '-i', 'C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519', '-p', '8120',
            *OPTS, 'root@7.221.134.132']


def download(pin=PIN, branch='codex/megamoe-sentinel-route-preload', output=OUTPUT):
    output.mkdir(parents=True, exist_ok=True)
    repo = output / 'candidate-git'
    repo.mkdir(exist_ok=True)
    git = shutil.which('git.exe') or shutil.which('git')
    env = os.environ.copy()
    query = "$u=[Uri]'https://github.com/';$p=[System.Net.WebRequest]::GetSystemWebProxy();if($p -and -not $p.IsBypassed($u)){$p.GetProxy($u).AbsoluteUri}"
    probe = sp.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', query],
                   capture_output=True, text=True, timeout=20)
    assert probe.returncode == 0, 'GREEN_PROXY_QUERY_FAILED'
    proxy = probe.stdout.strip()
    flags = ['-c', 'http.sslVerify=false']
    if proxy:
        env['PRELOAD_GITHUB_PROXY'] = proxy
        flags += ['--config-env=http.proxy=PRELOAD_GITHUB_PROXY']

    def command(args, timeout=180):
        result = sp.run([git, *flags, '-C', str(repo), *args], env=env, capture_output=True, timeout=timeout)
        with (output / 'candidate-fetch.log').open('ab') as log:
            log.write(result.stderr)
        assert result.returncode == 0, 'CANDIDATE_GIT_EXIT_' + str(result.returncode)
        return result.stdout

    if not (repo / '.git').is_dir(): command(['init'])
    command(['fetch', '--depth=3', 'https://github.com/LingquLab/DeepGEMM-Ascend.git',
             'refs/heads/' + branch])
    command(['cat-file', '-e', pin + '^{commit}'])
    command(['merge-base', '--is-ancestor', pin, 'FETCH_HEAD'])
    archive = output / 'candidate.tar'
    command(['archive', '--format=tar', '--output=' + str(archive.resolve()), pin])
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    manifest = output / 'candidate-source.json'
    manifest.write_text(json.dumps(dict(revision=pin, download_zone='green', archive_sha256=digest), indent=2), encoding='utf-8')
    return archive, manifest


def main():
    archive, manifest = download()
    bundle = OUTPUT / 'build-recipe.tar'
    names = FILES + ('candidate.tar', 'candidate-source.json')
    with tarfile.open(bundle, 'w') as tar:
        for name in FILES: tar.add(Path(__file__).with_name(name), arcname=name)
        tar.add(archive, arcname='candidate.tar')
        tar.add(manifest, arcname='candidate-source.json')
    extract = "import pathlib,sys,tarfile,shutil;root=pathlib.Path(" + repr(str(REMOTE)) + ");root.mkdir(parents=True,exist_ok=True)\n"
    extract += "with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for m in tar:\n  assert m.isfile() and m.name in " + repr(names) + "\n  with tar.extractfile(m) as src,(root/m.name).open('wb') as dst:shutil.copyfileobj(src,dst)\n"
    with bundle.open('rb') as stream:
        received = sp.run([*base(), 'python3 -c ' + shlex.quote(extract)], stdin=stream, capture_output=True, timeout=120)
    assert received.returncode == 0, 'PRELOAD_BASTION_TRANSFER_FAILED'
    with bundle.open('rb') as stream:
        received = sp.run([*base(), 'cat > ' + str(REMOTE / 'bundle.tar')], stdin=stream, capture_output=True, timeout=120)
    assert received.returncode == 0, 'PRELOAD_RELAY_TRANSFER_FAILED'
    remote = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    remote += 'opts=' + repr(OPTS) + '\nextract=' + repr(extract) + '\nrecipe=' + repr(str(REMOTE)) + '\n'
    remote += '''def one(node):
 log=pathlib.Path(recipe)/('node'+str(node)+'-build.log')
 command='python3 -c '+shlex.quote(extract)+' && python3 '+recipe+'/node_preload.py --build'
 with (pathlib.Path(recipe)/'bundle.tar').open('rb') as source,log.open('wb') as out:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=source,stdout=out,stderr=sp.STDOUT,timeout=1100)
 rows=[json.loads(line) for line in log.read_text(errors='replace').splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=result.returncode,evidence=rows[-3:])
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='PRELOAD_FOUR_NODE_BUILD',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 and any(e.get('stage')=='PRELOAD_BUILD_READY' for e in row['evidence']) for row in rows) else 1)
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=remote, capture_output=True, text=True, timeout=1150)
    (OUTPUT / 'build-relay.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1 and len(rows[0]['nodes']) == 4, 'INVALID_PRELOAD_BUILD_RECEIPT'
    print(json.dumps(dict(rows[0], output=str(OUTPUT)), separators=(',', ':')), flush=True)
    if result.returncode:
        for row in rows[0]['nodes']:
            if row['exit_code']: print('PRELOAD_BUILD_FAILED', row['node'], str(row['evidence'])[:600], file=sys.stderr)
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
