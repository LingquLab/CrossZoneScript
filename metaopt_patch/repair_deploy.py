"""Repair a venv that inherited an installed package instead of installing its wheel."""
import concurrent.futures
import hashlib
import json
import logging
from pathlib import Path
import shlex
import sys

ROOT=Path('evidence/metaopt-direct-source/b9fa296d4fac932a4488b81ca2615fb886a9b56d/metaopt_patch').resolve()
CACHED=Path('runs/ep64-metaopt-original-crlf-build/1/execution/source/route_allgather').resolve()
STATE=Path('evidence/metaopt-queued')

REMOTE=r'''import hashlib,importlib.util,json,subprocess,sys
from pathlib import Path
sha='1dcb5768aaf37fc5729a4cd23068acb7306962af'
root=Path('/mnt/share/ep64-flash-region-x/artifacts-metaopt')/sha/'crlf-preserved'
manifest=json.loads((root/'manifest.json').read_text())
python=Path('/deepep-test/metaopt-env')/sha/'bin/python'
env=python.parent.parent
assert env.is_dir() and (env/'pyvenv.cfg').exists()
assert manifest['wheel_sha256']=='f1db37f82de7e5f624e106bf0e6bc575d5ce8acde3eac0aec79802cf4c94c26a'
wheel=Path(manifest['wheel'])
assert hashlib.sha256(wheel.read_bytes()).hexdigest()==manifest['wheel_sha256']
probe="import importlib.util,json,sys; print(json.dumps(dict(prefix=sys.prefix,origin=importlib.util.find_spec('deep_gemm').origin)))"
def inspect():
 p=subprocess.run([str(python),'-I','-c',probe],capture_output=True,text=True,timeout=30)
 assert p.returncode==0
 value=json.loads(p.stdout)
 assert Path(value['prefix']).resolve()==env.resolve()
 return value
before=inspect()
expected=env/'lib/python3.12/site-packages/deep_gemm'
assert Path(before['origin']).parent!=expected,'Local package already exists; inspect actual audit instead'
assert not expected.exists(),'Refuse to overwrite unexpected local package'
log=env/'metaopt-force-install.log'
with log.open('w') as stream:
 p=subprocess.run([str(python),'-m','pip','install','--no-index','--no-deps','--force-reinstall',str(wheel)],stdout=stream,stderr=subprocess.STDOUT,timeout=180)
assert p.returncode==0,str(log)
after=inspect()
assert Path(after['origin']).parent==expected
for name,digest in manifest['runtime_hashes'].items():assert hashlib.sha256((expected/name).read_bytes()).hexdigest()==digest,name
print(json.dumps(dict(ok=True,prior_origin=before['origin'],installed_origin=after['origin'],verified_runtime_files=len(manifest['runtime_hashes']),npu_work_started=False)))
'''


def main():
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    identity=json.loads((ROOT/'source-identity.json').read_text())
    for name,digest in identity['sha256'].items():assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name
    for name,digest in identity['cached_helper_sha256'].items():assert hashlib.sha256((CACHED/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==digest,name
    sys.path[:0]=[str(ROOT),str(CACHED)]
    from prepare import HOSTS,connect,execute
    import control
    assert not (STATE/'block_1.started.json').exists()
    assert not (STATE/'deploy-repair.started.json').exists(),'Inspect saved installation effects; do not replay'
    audit=json.loads((STATE/'audit_1.json').read_text())
    assert all(not row['ok'] and row.get('reason')=='AssertionError' and row.get('detail')=='' for row in audit['results'])
    (STATE/'deploy-repair.started.json').write_text(json.dumps(dict(prior_audit=audit)))
    def one(host):
        for attempt in range(2):
            try:client=connect(host)
            except Exception as error:
                if type(error).__name__=='AuthenticationException' and attempt==0:continue
                return dict(host=host,ok=False,error=type(error).__name__)
            try:
                shell='source /usr/local/Ascend/cann/set_env.sh\n/usr/local/python3.12.13/bin/python -I -c '+shlex.quote(REMOTE)
                result=execute(client,'docker exec deepep_test bash -lc '+shlex.quote(shell),timeout=250)
                return dict(host=host,**result)
            finally:client.close()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,HOSTS))
    result=dict(all_ok=all(row.get('ok') for row in rows),results=rows)
    control.save('deploy-repair.json',result)
    assert result['all_ok'],'Inspect saved repair effects; do not replay installation'
    original=control.call
    def retry_auth(node,action,options):
        value=original(node,action,options)
        if value.get('error')=='AuthenticationException' and 'command_exit_code' not in value:
            # The connection failed before any remote command could start.
            value=original(node,action,options)
        return value
    control.call=retry_auth
    blocks=[]
    for number in (1,2):
        value=control.main(dict(action='block',block=number));blocks.append(value)
        if value.get('status')=='WAITING_FOR_IDLE':break
    print(json.dumps(dict(deployment_repair=result,blocks=blocks)))


if __name__=='__main__':main()
