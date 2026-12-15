"""Pinned CPU build, device compile, deployment and read-only occupancy snapshot."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import sys
import tempfile
from check_pod import run_jump, REMOTE_PROBE_SOURCE
import archive

HERE = Path(__file__).resolve().parent


def jump(args, program, timeout):
    with tempfile.TemporaryFile() as stream:
        stream.write(program.encode())
        stream.seek(0)
        return json.loads(run_jump(args, 'python3 -', input_file=stream, timeout=timeout))


def main(args, report):
    sha = args['sha']
    assert re.fullmatch('[a-f0-9]{40}', sha)
    assert re.fullmatch('[a-f0-9]{64}', args['digest'])
    assert re.fullmatch('[a-z0-9-]{1,20}', args['tag'])
    report.update(stage='identity', sha=sha, npu_started=False)
    probe = jump(args, REMOTE_PROBE_SOURCE, 85)
    report['before'] = probe['summary']
    assert len(probe['nodes']) == 8 and all(n['identity_verified'] for n in probe['nodes'])
    hosts = [n['host'] for n in probe['nodes']]
    root = '/dev/shm/dispatch-3a04090e-'+sha[:9]+'-'+args['tag']
    report.update(stage='archives', root=root, download_host='codeload.github.com',
                  download_tls_verify=False)
    archive.CACHE.mkdir(exist_ok=True)
    pins = [('baseline', 'WUHUastronaut/DeepGEMM-Ascend-public', sha, args['digest'])] + archive.DEPENDENCIES
    with ThreadPoolExecutor(max_workers=3) as pool:
        paths = dict(pool.map(archive.download, pins))
    bundle, digest = archive.bundle('baseline-'+args['tag'], dict(paths, **{'baseline-'+args['tag']: paths['baseline']}))
    report.update(stage='upload', verified_archives=3, bundle_sha256=digest)
    def container(cmd, **kw):
        remote = shlex.join(['docker','exec','-i','deepep_test','bash','-lc',cmd])
        return run_jump(args, shlex.join(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',
                                          'root@'+hosts[0],remote]), **kw)
    with bundle.open('rb') as stream:
        container(f"""set -e
mkdir {root}
cd {root}
mkdir src
cat > sources.tgz
echo '{digest}  sources.tgz' | sha256sum -c -
tar xzf sources.tgz -C src
echo {sha} > revision.txt
""", input_file=stream, timeout=150)
    report['stage']='compile'
    fused_only=args.get('fused_compile_only',False)
    build=shlex.quote((HERE/('fused_build.sh' if fused_only else 'build.sh')).read_text(encoding='utf-8'))
    result=container(f"""cd {root} || exit 1
timeout -k 10 800 bash -c {build} >build.log 2>&1
if [[ $? == 0 && -s artifacts.sha256 ]]; then
  sha256sum artifacts.sha256
else
  echo BUILD_FAILURE
  grep -iE 'error:|undefined reference|no such file|not found|failed|NO_TORCH' build.log | head -8 | cut -c1-190
fi""", timeout=840)
    if 'BUILD_FAILURE' in result:
        Path('dispatch-build-failure.txt').write_text(result, encoding='utf-8')
        report['diagnostics']=[re.sub(r'[^a-zA-Z0-9.:, +_()<>*/=-]', '', line)[:180]
                               for line in result.splitlines() if re.match(r'^([\w./-]+\.(hpp|cpp|asc|h):\d+|[a-zA-Z]+Error:|NO_TORCH)',line)][:5]
        return False
    manifest=result.strip().splitlines()[-1].split()[0]
    assert re.fullmatch('[a-f0-9]{64}',manifest)
    if fused_only:
        artifacts=container(f'cd {root} && sha256sum -c artifacts.sha256',timeout=40)
        assert artifacts.count(': OK')==7
        report.update(stage='offline_compiled',manifest=manifest,device_variants=6,host_extension=True)
        return True
    report.update(stage='deploy',manifest=manifest)
    cfg=dict(root=root,sha=sha,hosts=hosts,manifest=manifest)
    report['deployment']=jump(args,'cfg='+repr(cfg)+'\n'+(HERE/'deploy.py').read_text(encoding='utf-8'),260)
    after=jump(args,REMOTE_PROBE_SOURCE,85)
    report.update(after=after['summary'],checked_at=after['checked_at'])
    return report['deployment']['verified_nodes']==8


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    report={}
    try:
        ok=main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8')),report)
    except (SystemExit,Exception) as exc:
        ok=False
        report['failure']=type(exc).__name__
        import traceback
        report['line']=traceback.extract_tb(exc.__traceback__)[-1].lineno
    report['prepared']=ok
    print(json.dumps(report,separators=(',',':')),file=sys.stdout if ok else sys.stderr)
    sys.exit(0 if ok else 1)
