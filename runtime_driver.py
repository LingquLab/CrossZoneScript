"""准备两机HCCL运行环境并验证16个普通MPI进程，专用私钥不离开launcher。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import shlex
import subprocess

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--args-file',type=Path);args=parser.parse_args()
    settings=json.loads(args.args_file.read_text()) if args.args_file else {}
    assert settings in ({},{'resume':True})
    base=Path.cwd();context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
    hosts=context['hosts'];assert hosts==['141.62.19.18','141.62.19.63']
    root='/home/c00996840/ai/ArcVexa'
    def ssh(host,code,timeout=600):
        argv=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new','root@'+host,'python3 -']
        p=subprocess.run(argv,input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
        (base/('a5-runtime-'+host+'.log')).write_bytes(p.stdout+p.stderr)
        return p
    source=(Path(__file__).parent/'runtime_remote.py').read_text()
    def prepare(host):
        p=ssh(host,'PAYLOAD='+repr({'launcher':host==hosts[0],'resume':settings.get('resume',False)})+'\n'+source)
        assert p.stdout,'no_remote_runtime_receipt'
        data=json.loads(p.stdout);data['ssh_exit_code']=p.returncode
        return dict(host_ip=host,**data)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(prepare,hosts))
    report=dict(phase='prepare_hccl_runtime',hosts=results,npu_tests_started=False)
    if all(x['status']=='passed' and x['ssh_exit_code']==0 for x in results):
        code='from pathlib import Path\nprint(Path('+repr(root+'/.arcvexa/ssh/green-a5-ep16.pub')+').read_text().strip())\n'
        p=ssh(hosts[0],code,30);assert p.returncode==0
        public=p.stdout.decode().strip();assert public.startswith('ssh-ed25519 ') and public.endswith('arcvexa-green-a5-ep16-20261207')
        line='restrict,from="141.62.19.18" '+public
        authorize='from pathlib import Path\np=Path("/root/.ssh");p.mkdir(mode=0o700,exist_ok=True)\nf=p/"authorized_keys"\nline='+repr(line)+'\nold=f.read_text() if f.exists() else ""\nif line not in old.splitlines():\n with f.open("a") as stream:stream.write(("" if not old or old.endswith("\\n") else "\\n")+line+"\\n")\nf.chmod(0o600)\nprint("scoped_key_installed")\n'
        for host in hosts:
            p=ssh(host,authorize,30);assert p.returncode==0
        shell='set -e; cd '+root+'; source .arcvexa/a5-clos-env.sh; mpirun -f configs/cluster/green-a5-ep16.hosts -n 16 -print-all-exitcodes -prepend-rank /bin/hostname'
        check='import json,re,subprocess,pathlib\np=subprocess.run(["bash","-c",'+repr(shell)+'],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45)\npathlib.Path('+repr(root+'/run/experiments/a5-ep16-clos-20261207/mpi-launch.log')+').write_bytes(p.stdout)\ntext=p.stdout.decode(errors="replace")\nassert p.returncode==0,"mpi_nonzero"\nranks=re.findall(r"^\\[\\d+\\]\\s+(B01-CPU[12])\\s*$",text,re.M)\nassert ranks.count("B01-CPU1")==8 and ranks.count("B01-CPU2")==8,"rank_distribution_mismatch"\nprint(json.dumps(dict(mpi_ranks=16,per_host_ranks=8,mpi_launch_passed=True,npu_tests_started=False)))\n'
        p=ssh(hosts[0],check,60);assert p.returncode==0,'mpi_launch_failed_saved_log'
        report['mpi_launch']=json.loads(p.stdout)
        report['status']='passed'
    else:report['status']='failed'
    (base/'a5-runtime-result.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,ensure_ascii=True))
    return 0 if report['status']=='passed' else 1

if __name__=='__main__':raise SystemExit(main())
