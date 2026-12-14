"""只读检查 .188 运行最新完整算子的前提；不编译、不校准、不启动工作负载。"""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import re
import runpy

ENVIRONMENT = r'''set -eo pipefail
cann_env=
for candidate in /usr/local/Ascend/cann-9.3.0/set_env.sh /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
 if [ -f "$candidate" ]; then cann_env=$candidate; break; fi
done
test -n "$cann_env"
source "$cann_env" >/dev/null 2>&1
python3 - "$cann_env" <<'PY'
import hashlib,json,os,pathlib,re,shutil,socket,subprocess,sys
assert socket.gethostname()=='root-188'
root=pathlib.Path(os.environ['ASCEND_HOME_PATH']).resolve()
out={'hostname':socket.gethostname(),'uid':os.getuid(),'cann_env':sys.argv[1],
     'toolkit_root':str(root),'opp_path':os.environ.get('ASCEND_OPP_PATH'),
     'opp_exists':pathlib.Path(os.environ.get('ASCEND_OPP_PATH',str(root/'opp'))).is_dir(),
     'tools':{name:shutil.which(name) for name in ('cmake','make','g++','bisheng','ld.lld','python3','rdma','npu-smi')},
     'components':{},'fixtures':[],'latest_builds':{},'qualifications':[]}
for name,path in [('toolkit',root/'version.info'),('compiler',root/'compiler/version.info'),
                  ('runtime',root/'runtime/version.info'),('opp',root/'opp/version.info'),
                  ('driver',pathlib.Path('/usr/local/Ascend/driver/version.info'))]:
    if path.is_file() and path.stat().st_size<32768:
        fields=[line.strip() for line in path.read_text(errors='replace').splitlines()
                if re.match(r'(Version|version|Innerversion|ascendhal_version|required_package_[a-z_]+)=',line.strip())]
        out['components'][name]={'path':str(path),'fields':fields[:12]}
libraries=[]
for folder in [root/'lib64',root/'runtime/lib64',root/'aarch64-linux/lib64',root/'x86_64-linux/lib64']:
    for name in ('libruntime.so','libascendcl.so','libhccp.so'):
        if (folder/name).is_file():libraries.append(str(folder/name))
out['runtime_libraries']=libraries
out['compiler_version']=None
if out['tools']['bisheng']:
    result=subprocess.run([out['tools']['bisheng'],'--version'],capture_output=True,text=True,timeout=15)
    out['compiler_version']={'exit_code':result.returncode,'lines':result.stdout.splitlines()[:3]}
usage=shutil.disk_usage('/root')
out['disk_free_GiB']=round(usage.free/(1024**3),2)
out['root_writable']=os.access('/root',os.W_OK)
roots=sorted(path for path in pathlib.Path('/root').glob('ubx-*') if path.is_dir())[:300]
for folder in roots:
    fixture=folder/'fixtures/ep16/bs512/expert_ids.bin'
    if fixture.is_file() and fixture.stat().st_size==262144 and len(out['fixtures'])<4:
        out['fixtures'].append({'path':str(fixture),'sha256':hashlib.sha256(fixture.read_bytes()).hexdigest()})
for revision in ('bac66bbde93c','f58a9a00d281'):
    folder=pathlib.Path('/root/ubx-ep16-urma-'+revision)
    status=folder/'build-status.txt';marker=folder/'build-revision'
    out['latest_builds'][revision]={'exists':folder.is_dir(),
        'revision':marker.read_text().strip() if marker.is_file() else None,
        'status':status.read_text().strip() if status.is_file() else None}
for path in sorted(pathlib.Path('/root/ubx-hccl-qualification').glob('*/record.json'))[:8]:
    if path.stat().st_size>65536:continue
    data=json.loads(path.read_text());identity=data.get('identity',{})
    out['qualifications'].append({'path':str(path),'host':identity.get('host'),
        'devices':identity.get('physical_devices'),'passed':data.get('passed'),
        'timed_out':data.get('timed_out'),'success_rows':data.get('success_rows')})
print(json.dumps(out,separators=(',',':')))
PY
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188'
    folder=Path(__file__).resolve().parent
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    results={}
    for label,entry in [('occupancy','server_occupancy.py'),('retained','host_ready.py')]:
        captured=io.StringIO()
        with redirect_stdout(captured):invoke(folder/entry,args,'preflight188-'+label+'.args.json')
        results[label]=json.loads(captured.getvalue())
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    raw=remote(args['host'],['npu-smi','info'],timeout=35)
    assert len(raw.stdout)<65536,'unexpectedly large NPU info capture'
    Path('preflight188-npu-info.green.log').write_bytes(raw.stdout+raw.stderr)
    results['npu_info_exit']=raw.returncode
    results['npu_table_fields']=list(dict.fromkeys(line.strip() for line in raw.stdout.decode(errors='replace').splitlines()
        if re.search(r'Name|Health|950|910|Version',line)))[:5]
    environment=remote(args['host'],['bash','-s'],ENVIRONMENT.encode(),timeout=120)
    Path('preflight188-environment.green.log').write_bytes(environment.stdout+environment.stderr)
    assert environment.returncode==0,'environment query failed; saved green evidence retained'
    results['environment']=json.loads(environment.stdout)
    Path('preflight188-full.green.json').write_text(json.dumps(results),encoding='utf-8')
    occupancy=results['occupancy']
    processes=occupancy.get('nic_and_processes',{})
    compact=dict(read_only=True,host=args['host'],workload_launched=False,
        candidate_revision='bac66bbde93c4455b5612d65bf5235e87ac4337a',
        clock_test_revision='f58a9a00d28181eade4397188d58ae52417a005e',
        npu=occupancy['npu'],nic_resources=processes.get('nic_resources'),
        processes=[{key:row.get(key) for key in ('pid','name','state')} for row in processes.get('processes',[])[:16]],
        environment=results['environment'],npu_info_exit=raw.returncode,npu_table_fields=results['npu_table_fields'],
        retained=dict(nics=results['retained']['nics'],clock_roots=results['retained']['clock_roots'][:4],
            topologies=results['retained']['topologies'][:5],prior_passes=results['retained']['prior_passes'][:3]))
    value=json.dumps(compact,separators=(',',':'))
    assert len(value.encode())<11000,'full observations saved locally; compact result too large'
    print(value)


if __name__=='__main__':
    main()
