"""在已授权的arc-vexa环境准备MPI与隔离HCCL测试，不启动NPU。"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess

def main():
    root=Path('/home/c00996840/ai/ArcVexa')
    experiment=root/'run/experiments/a5-ep16-clos-20261207'
    resume=PAYLOAD.get('resume',False)
    receipt=experiment/('runtime-ready.json' if resume else 'runtime.json')
    assert not receipt.exists(),'runtime_receipt_exists_inspect_before_retry'
    if resume:
        old=json.loads((experiment/'runtime.json').read_text())
        assert old['status']=='failed' and old['stage']=='build_isolated_hccl_test'
    state=json.loads((root/'.arcvexa/conda.json').read_text())
    prefix=Path(state['prefix']);python=prefix/'bin/python'
    assert python.is_file()
    cann=Path('/usr/local/Ascend/cann-9.2.0')
    stage='discover_mpi'
    result=dict(status='failed',host=socket.gethostname(),npu_tests_started=False)
    with (experiment/'runtime-prepare.log').open('ab') as log:
        def run(command,timeout=120,capture=False,env=None):
            p=subprocess.run(list(map(str,command)),cwd=root,env=env,stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if capture else log,stderr=log,timeout=timeout)
            if capture and p.returncode:
                log.write(p.stdout);log.flush()
            assert p.returncode==0,'command_rc_'+str(p.returncode)
            return p.stdout.decode(errors='replace') if capture else ''
        try:
            result['python']=run([python,'--version'],capture=True).strip()
            if not (prefix/'bin/mpirun').is_file():
                assert not resume,'resume_must_reuse_installed_mpi'
                stage='install_mpich_into_shared_environment'
                run([python,'-m','pip','install','--disable-pip-version-check','--no-deps','--proxy','http://141.1.209.5:9999',
                     '--trusted-host','pypi.org','--trusted-host','files.pythonhosted.org','--timeout','45','mpich==4.3.2'],timeout=240)
                result['mpi_installed']=True
            else:result['mpi_installed']=False
            assert (prefix/'bin/mpirun').is_file() and (prefix/'include/mpi.h').is_file(),'mpi_tools_or_headers_missing'
            result['mpi_prefix']=str(prefix)
            result['mpi_version']=run([prefix/'bin/mpirun','--version'],capture=True).splitlines()[:4]
            stage='build_isolated_hccl_test'
            suite=root/'.arcvexa/hccl_test'
            if resume:
                assert len(list((suite/'bin').glob('*_test')))==11,'previous_binaries_incomplete'
            else:
                assert not suite.exists(),'new_suite_target_exists_inspect_before_rebuild'
                shutil.copytree(cann/'tools/hccl_test',suite)
            shell='set -e; ulimit -c 0; source "$1/set_env.sh"; export MPI_HOME="$2"; export ASCEND_DIR="$1"; export LD_LIBRARY_PATH="$2/lib:${LD_LIBRARY_PATH:-}"; '
            if not resume:shell+='make -C "$3"; '
            shell+='export UCX_TLS=tcp,sm,self; export UCX_NET_DEVICES=enp35s0f2; ldd "$3/bin/all_reduce_test"; "$3/bin/all_reduce_test" -h'
            text=run(['bash','-c',shell,'arcvexa-runtime',cann,prefix,suite],timeout=240,capture=True)
            (experiment/('native-help-tcp.log' if resume else 'build-and-native-help.log')).write_text(text)
            assert 'not found' not in text,'native_dependency_missing'
            result['native_help']=text[text.find('USAGE:'):][:4200]
            result['binaries']={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (suite/'bin').glob('*_test')}
            stage='write_scoped_site_configuration'
            config=root/'.arcvexa/site.json'
            site=json.loads(config.read_text()) if config.is_file() else {}
            site.update(ARCVEXA_MPI_HOME=str(prefix),ARCVEXA_HCCL_TEST_HOME=str(suite),ARCVEXA_HCCL_CANN_HOME=str(cann),HCCL_SOCKET_IFNAME='enp35s0f2')
            config.write_text(json.dumps(site,indent=2))
            sshdir=root/'.arcvexa/ssh';sshdir.mkdir(exist_ok=True);sshdir.chmod(0o700)
            if PAYLOAD['launcher']:
                key=sshdir/'green-a5-ep16'
                assert not key.exists(),'scoped_launcher_key_exists'
                run(['ssh-keygen','-q','-t','ed25519','-N','','-C','arcvexa-green-a5-ep16-20261207','-f',key])
                key.chmod(0o600)
                result['key_fingerprint']=run(['ssh-keygen','-lf',str(key)+'.pub'],capture=True).strip()
                (sshdir/'clos.conf').write_text('Host 141.62.19.18 141.62.19.63\n    User root\n    Port 22\n    IdentityFile '+str(key)+'\n    IdentitiesOnly yes\n    BatchMode yes\n    ConnectTimeout 8\n    StrictHostKeyChecking accept-new\n    UserKnownHostsFile '+str(sshdir/'clos-known-hosts')+'\n')
                launcher=sshdir/'clos-ssh'
                launcher.write_text('#!/usr/bin/env bash\nexec /usr/bin/ssh -F '+str(sshdir/'clos.conf')+' "$@"\n');launcher.chmod(0o700)
            (root/'configs/cluster/green-a5-ep16.hosts').write_text('141.62.19.18:8\n141.62.19.63:8\n')
            envfile=root/'.arcvexa/a5-clos-env.sh'
            envfile.write_text('# 本次双机HCCL运行环境；仅source调用时生效。\nsource '+str(cann)+'/set_env.sh\nexport MPI_HOME='+str(prefix)+'\nexport ARCVEXA_MPI_HOME='+str(prefix)+'\nexport ARCVEXA_HCCL_TEST_HOME='+str(suite)+'\nexport ARCVEXA_HCCL_CANN_HOME='+str(cann)+'\nexport PATH='+str(prefix)+'/bin:$PATH\nexport LD_LIBRARY_PATH='+str(prefix)+'/lib:${LD_LIBRARY_PATH:-}\nexport HCCL_SOCKET_IFNAME=enp35s0f2\nexport HYDRA_IFACE=enp35s0f2\nexport HYDRA_LAUNCHER=ssh\nexport HYDRA_LAUNCHER_EXEC='+str(sshdir/'clos-ssh')+'\n')
            with envfile.open('a') as stream:stream.write('export UCX_TLS=tcp,sm,self\nexport UCX_NET_DEVICES=enp35s0f2\n')
            previous=json.loads((experiment/'prepare.json').read_text())['rootinfo']
            assert hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest()==previous['sha256']
            result.update(status='passed',suite=str(suite),rootinfo_unchanged=True,mpi_transport='UCX tcp,sm,self on enp35s0f2',previous_binaries_reused=resume)
        except Exception as error:
            result.update(stage=stage,error_type=type(error).__name__,reason=str(error) if isinstance(error,AssertionError) else 'see_saved_log')
    receipt.write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1

if __name__=='__main__':raise SystemExit(main())
