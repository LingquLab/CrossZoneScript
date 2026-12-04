"""180→220 同路径复制 CANN；临时目录校验后发布，不覆盖已有目标，不激活环境。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


SETUP = r'''
import json,os,shutil
from pathlib import Path
parent=Path('/home/Ascend')
target=parent/'cann-9.2.0'
stage=parent/'.arcvexa-cann-9.2.0-incoming-20261204-ep64'
assert not parent.is_symlink(), 'destination_parent_is_symlink'
assert not os.path.lexists(target), 'destination_already_exists'
assert not os.path.lexists(stage), 'staging_already_exists_inspect_before_retry'
assert shutil.disk_usage(parent if parent.exists() else parent.parent).free > REQUIRED_BYTES, 'destination_space_insufficient'
parent.mkdir(mode=0o755,exist_ok=True)
stage.mkdir(mode=0o700)
print(json.dumps(dict(staging_created=True,path=str(stage))))
'''


PUBLISH = r'''
import ctypes,hashlib,json,os,subprocess
from pathlib import Path
stage=Path('/home/Ascend/.arcvexa-cann-9.2.0-incoming-20261204-ep64')
target=Path('/home/Ascend/cann-9.2.0')
assert stage.is_dir() and not stage.is_symlink()
assert not os.path.lexists(target), 'destination_appeared_during_copy'
library=stage/'aarch64-linux/lib64/libhcomm.so'
with library.open('rb') as stream: digest=hashlib.file_digest(stream,'sha256').hexdigest()
assert digest==EXPECTED_HASH, 'staging_hcomm_hash_mismatch'
p=subprocess.run(['nm','-D','--defined-only',str(library)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
names={line.rsplit(None,1)[-1].split('@')[0] for line in p.stdout.decode(errors='replace').splitlines() if line.strip()}
assert p.returncode==0 and 'HcommChannelGetRemoteMems' in names, 'staging_api_missing'
libc=ctypes.CDLL(None,use_errno=True)
rename=libc.renameat2
rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
rename.restype=ctypes.c_int
assert rename(-100,os.fsencode(stage),-100,os.fsencode(target),1)==0, 'publish_noreplace_failed_errno_'+str(ctypes.get_errno())
assert target.is_dir() and not stage.exists()
with (target/'aarch64-linux/lib64/libhcomm.so').open('rb') as stream:
    assert hashlib.file_digest(stream,'sha256').hexdigest()==EXPECTED_HASH
version=target/'share/info/hcomm/version.info'
fields=[line.strip() for line in version.read_text().splitlines() if line.startswith(('Version=','timestamp='))]
print(json.dumps(dict(destination=str(target),published=True,staging_removed=True,hcomm_sha256=digest,
    required_api_exported=True,hcomm_version_fields=fields[:4],environment_activated=False,npu_tests_run=False)))
'''


REMOTE = r'''
import datetime,hashlib,json,os,re,shlex,signal,subprocess
from pathlib import Path
signal.alarm(1300)
source=Path('/home/Ascend/cann-9.2.0')
stage='/home/Ascend/.arcvexa-cann-9.2.0-incoming-20261204-ep64'
expected='a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
logs=Path('/home/c00996840/ai/ArcVexa/run/scripts')
logs.mkdir(parents=True,exist_ok=True)
receipt=logs/'ep64-cann-sync-result.json'
assert not receipt.exists(), 'existing_sync_receipt_inspect_before_retry'
stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
log_path=logs/('ep64-cann-sync_'+stamp+'.log')
report=dict(status='running',phase='source_validation',source_host='141.61.54.180',destination_host='141.61.54.220',
    source=str(source),destination=str(source),staging=stage,log=str(log_path),environment_activated=False,npu_tests_run=False)
def save(): receipt.write_text(json.dumps(report,indent=2))
save()
options=['-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=yes']
with log_path.open('wb') as log:
    def target(code,timeout):
        p=subprocess.run(['ssh',*options,'root@141.61.54.220','python3 -B -'],input=code.encode(),
            stdout=subprocess.PIPE,stderr=log,timeout=timeout)
        log.write(p.stdout); log.flush()
        assert p.returncode==0, 'destination_command_exit_'+str(p.returncode)
        return json.loads(p.stdout)
    def sync(extra,timeout):
        command=['rsync','-aH','--numeric-ids','--timeout=60',*extra,'-e',shlex.join(['ssh',*options]),
            str(source)+'/', 'root@141.61.54.220:'+stage+'/']
        p=subprocess.run(command,stdout=subprocess.PIPE,stderr=log,timeout=timeout)
        log.write(p.stdout); log.flush()
        assert p.returncode==0, 'rsync_exit_'+str(p.returncode)
        return p.stdout
    try:
        assert source.is_dir() and not source.is_symlink()
        with (source/'aarch64-linux/lib64/libhcomm.so').open('rb') as stream:
            assert hashlib.file_digest(stream,'sha256').hexdigest()==expected, 'source_hcomm_changed'
        p=subprocess.run(['du','-sb',str(source)],stdout=subprocess.PIPE,stderr=log,timeout=30)
        assert p.returncode==0
        size=int(p.stdout.split()[0]); report['source_bytes']=size
        report['phase']='prepare_staging'; save()
        target('REQUIRED_BYTES='+str(size+1024**3)+'\n'+SETUP,30)
        report['phase']='rsync_copy'; save()
        sync(['--stats'],720)
        report['copy_complete']=True
        report['phase']='rsync_checksum_verification'; save()
        # --delete is confined to this dry run so that unexpected extra files also fail verification.
        out=sync(['--checksum','--dry-run','--delete','--out-format=ARCCHANGE:%i'],420)
        changed=[line for line in out.decode(errors='replace').splitlines() if line.startswith('ARCCHANGE:') or line.startswith('*deleting')]
        assert not changed, 'rsync_checksum_or_metadata_difference_count_'+str(len(changed))
        report['rsync_checksum_verified']=True
        report['phase']='publish_noreplace'; save()
        report.update(target('EXPECTED_HASH='+repr(expected)+'\n'+PUBLISH,45))
        report.update(status='passed',phase='complete')
    except Exception as error:
        report.update(status='failed',error_type=type(error).__name__,reason=str(error)[:240])
    save()
print(json.dumps(report))
raise SystemExit(0 if report['status']=='passed' else 1)
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；默认无参数，仅接受空对象')
    args=parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    base=Path.cwd()
    preflight=json.loads((base/'ep64-cann-copy-preflight.json').read_text(encoding='utf-8'))
    source,destination=preflight['hosts']
    assert source['host']=='141.61.54.180' and source['direct_ssh']['rsync_available']
    assert destination['host']=='141.61.54.220' and not destination['path_exists']
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    env=dict(os.environ)
    env['PATH']=str(Path(context['ssh']).parent)+os.pathsep+env.get('PATH','')
    code='SETUP='+repr(SETUP)+'\nPUBLISH='+repr(PUBLISH)+'\n'+REMOTE
    with (base/'ep64-cann-sync-transport.log').open('wb') as log:
        p=subprocess.run([context['ssh'],'-T','-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
            '-o','ConnectTimeout=15','root@141.61.54.180','python3 -B -'],env=env,input=code.encode(),
            stdout=subprocess.PIPE,stderr=log,timeout=1330)
        log.write(p.stdout)
    assert p.stdout, 'sync_transport_failed_inspect_source_receipt'
    report=json.loads(p.stdout)
    (base/'ep64-cann-sync-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    passed=p.returncode==0 and report['status']=='passed' and report['rsync_checksum_verified'] and report['published']
    print(json.dumps(report),file=sys.stdout if passed else sys.stderr)
    return 0 if passed else 1


if __name__=='__main__':
    raise SystemExit(main())
