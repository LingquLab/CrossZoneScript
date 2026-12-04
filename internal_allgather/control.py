"""Commit-pinned operational entry for kernel-internal route AllGather."""
import argparse
import concurrent.futures
import json
import logging
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'route_allgather'))
from prepare import HOSTS, connect, execute

if __name__ == '__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = json.loads(parser.parse_args().args_file.read_text())
    manifest = json.loads((HERE/'candidate.json').read_text())
    state = Path('evidence/internal-allgather')/manifest['candidate_commit']
    state.mkdir(parents=True, exist_ok=True)
    action = options['action']
    if action in ('access_probe', 'environment'):
        probe = """import concurrent.futures,json,re,subprocess
from pathlib import Path

def one(i):
    row={'device':i}
    for kind in ('health','proc-mem'):
        p=subprocess.run(['npu-smi','info','-t',kind,'-i',str(i)],capture_output=True,text=True,timeout=10)
        if kind=='health':
            m=re.search(r'Health Status\\s*:\\s*([^\\r\\n]+)',p.stdout)
            row['health']=m.group(1).strip() if m and p.returncode==0 else 'indeterminate'
        else:
            row['occupancy']=('busy' if re.search(r'Process id\\s*:',p.stdout) else 'idle') if p.returncode==0 and 'NPU ID' in p.stdout else 'indeterminate'
    return row
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: devices=list(pool.map(one,range(8)))
print(json.dumps({'ok':True,'authenticated':True,'devices':devices,'shared_artifact_available':Path('/mnt/share/ep64-flash-region-x/artifacts-internal-allgather/b70fe46e9ae123f8601d09cbfd28784a82b300b8/manifest.json').is_file(),'npu_work_started':False}))
"""
        def inspect(host):
            try:
                client=connect(host)
                try:
                    command='docker exec deepep_test /usr/local/python3.12.13/bin/python -c '+shlex.quote(probe)
                    return dict(host=host, **execute(client,command,timeout=45))
                finally:
                    client.close()
            except Exception as error:
                return dict(host=host,authenticated=False,error=type(error).__name__)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows=list(pool.map(inspect,HOSTS[1:] if action == 'access_probe' else HOSTS))
        result=dict(results=rows, all_authenticated=all(r.get('authenticated') for r in rows),
                    all_devices_idle=all(len(r.get('devices', [])) == 8 and all(d['occupancy']=='idle' for d in r['devices']) for r in rows),
                    all_devices_healthy=all(len(r.get('devices', [])) == 8 and all(d['health']=='OK' for d in r['devices']) for r in rows),
                    npu_work_started=False)
        (state/(action+'.json')).write_text(json.dumps(result,indent=2))
        print(json.dumps(result))
        sys.exit(0)
    assert action in ('build', 'diagnose', 'compile_only', 'compile_headers', 'compile_peer', 'diagnose_peer', 'compile_prepared_peer', 'repackage')
    if action in ('build', 'repackage'):
        assert not (state/'build.started.json').exists(), 'Inspect saved build before any replay'
        (state/'build.started.json').write_text(json.dumps(manifest))
    if action == 'compile_only':
        assert not (state/'compile.started.json').exists(), 'Inspect compiler effects before replay'
        (state/'compile.started.json').write_text(json.dumps(manifest))
    if action == 'compile_headers':
        assert not (state/'compile_headers.started.json').exists(), 'Inspect compiler effects before replay'
        assert not json.loads((state/'compile_only.json').read_text()).get('ok')
        (state/'compile_headers.started.json').write_text(json.dumps(manifest))
    if action == 'compile_peer':
        assert not (state/'compile_peer.started.json').exists(), 'Inspect peer compiler effects before replay'
        (state/'compile_peer.started.json').write_text(json.dumps(manifest))
    if action == 'compile_prepared_peer':
        assert not (state/'compile_prepared_peer.started.json').exists(), 'Inspect prior compiler effects'
        (state/'compile_prepared_peer.started.json').write_text(json.dumps(manifest))
    remote_action = ('compile_only' if action == 'compile_headers' else
                     'diagnose' if action == 'diagnose_peer' else action)
    source = (HERE/'remote_build.py').read_text()
    compile(source, 'internal_route_build.py', 'exec')
    command = ('docker exec '+('-i ' if action in ('build', 'repackage') else '')
               +'deepep_test /usr/local/python3.12.13/bin/python -c '+shlex.quote(source)
               +' '+remote_action+' '+shlex.quote(json.dumps(manifest)))
    host = HOSTS[2] if action in ('compile_peer', 'diagnose_peer', 'compile_prepared_peer', 'repackage') else HOSTS[0]
    client = connect(host)
    try:
        result = dict(host=host, **execute(client, command,
            (HERE/manifest['archive']).read_bytes() if action in ('build', 'repackage') else None,
            timeout=2100 if action in ('build', 'repackage') else (1100 if action in ('compile_only', 'compile_headers', 'compile_peer', 'compile_prepared_peer') else 60)))
    finally:
        client.close()
    if action in ('diagnose', 'diagnose_peer'):
        phases = ('build', 'compile_only', 'compile_headers', 'compile_peer', 'compile_prepared_peer', 'repackage')
        result['saved_status'] = {name:json.loads((state/(name+'.json')).read_text())
                                 for name in phases if (state/(name+'.json')).exists()}
    (state/(action+'.json')).write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    assert result.get('ok'), 'Read saved build evidence; do not replay'
