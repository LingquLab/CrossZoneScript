"""Bounded operations on task-owned POD containers for fixed 64-rank cases."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import stat
import subprocess
import tarfile

IMAGE = 'quay.io/ascend/vllm-ascend:v0.32.0rc1-a5-openeuler'


def main():
    root = Path(CONFIG['root'])
    name = CONFIG['container']
    action = CONFIG['action']
    report = dict(action=action, revision=CONFIG['revision'], node=CONFIG.get('node'), status='FAIL')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def run(argv, timeout=30):
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        if p.returncode:
            (root / (action+'-error.log')).write_text(p.stdout+p.stderr)
            report['command_exit'] = p.returncode
            report['error_excerpt'] = [x[:300] for x in (p.stdout+p.stderr).splitlines() if 'Error' in x or 'error' in x][:6]
            raise RuntimeError('REMOTE_COMMAND_FAILED')
        return p.stdout

    def idle_one(device):
        p = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8)
        if p.returncode or not re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout): return 'indeterminate'
        return 'busy' if re.search(r'Process id\s*:',p.stdout) else 'idle'

    def idle_gate():
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            states=list(pool.map(idle_one,range(8)))
        report['devices']=states
        assert all(s=='idle' for s in states), 'DEVICES_NOT_IDLE'

    def extract(archive,destination):
        destination.mkdir(parents=True,exist_ok=True)
        with tarfile.open(archive) as tar:
            for m in tar:
                assert not m.name.startswith('/') and '..' not in Path(m.name).parts
                assert m.isfile() or m.isdir(), 'LINK_OR_SPECIAL_ARCHIVE_MEMBER'
            tar.extractall(destination)

    setup = ('set -eo pipefail; source /usr/local/Ascend/cann-9.3.0/set_env.sh; '
             'export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0; '
             'export PYTHONPATH='+shlex.quote(str(root/'source')+':'+str(root/'python-packages'))+'; '
             'export LD_LIBRARY_PATH='+shlex.quote(str(root/'runtime-libs'))+':"${LD_LIBRARY_PATH:-}"; '
             'export DG_JIT_CACHE_DIR='+shlex.quote(str(root/'jit'))+'; '
             'export OMP_NUM_THREADS=1 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7; '
             'unset HCCL_IF_IP PYTHONHOME ASCEND_LAUNCH_BLOCKING; '
             'cd '+shlex.quote(str(root/'source'))+'; ')
    try:
        if action=='export':
            compiled=Path(CONFIG['compiled_root'])
            original=CONFIG['compiled_container']
            meta=json.loads((compiled/'state.json').read_text())
            assert meta['status']=='PASS' and meta['revision']==CONFIG['compiled_revision']
            query="from pathlib import Path; import json; p=list(Path("+repr(str(compiled/'source/deep_gemm'))+").glob('_C*.so')); assert len(p)==1; print(json.dumps(str(p[0])))"
            binary=json.loads(run(['docker','exec',original,'python3','-c',query]))
            target=root/Path(binary).name
            run(['docker','cp',original+':'+binary,str(target)],60)
            prefix=meta['compiler_prefix']
            libcode=('from pathlib import Path; import tarfile; p=Path('+repr(prefix)+')/"lib"; '
                     't=tarfile.open('+repr(str(root/'runtime-libs.tar.gz'))+',"w:gz",dereference=True); '
                     '[(t.add(x,arcname=x.name,recursive=False)) for x in sorted(p.glob("*.so*")) if x.is_file()]; t.close()')
            run(['docker','exec',original,'mkdir','-p',str(root)])
            run(['docker','exec',original,'python3','-c',libcode],90)
            run(['docker','cp',original+':'+str(root/'runtime-libs.tar.gz'),str(root/'runtime-libs.tar.gz')],90)
            # Reuse the exact TileLang/Ascend dependency closure from the working
            # source container, without changing the target container installation.
            package_code = r"""import importlib.metadata as m, importlib.util, json, pathlib, tarfile
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
mapping=m.packages_distributions()
queue=list(mapping.get('tilelang',[]))
assert queue, 'TILELANG_DISTRIBUTION_UNKNOWN'
seen=set(); files={}; versions={}
while queue:
 name=queue.pop()
 key=canonicalize_name(name)
 if key in seen or key in ('torch','torch-npu','numpy'): continue
 seen.add(key)
 d=m.distribution(name); versions[key]=d.version
 for item in d.files or []:
  rel=pathlib.PurePosixPath(str(item))
  if rel.is_absolute() or '..' in rel.parts or rel.suffix=='.pyc': continue
  path=pathlib.Path(d.locate_file(item))
  if path.is_file(): files[str(rel)]=path
 for text in d.requires or []:
  req=Requirement(text)
  if req.marker is None or req.marker.evaluate({'extra':''}): queue.append(req.name)
spec=importlib.util.find_spec('tilelang')
assert spec and spec.submodule_search_locations
package=pathlib.Path(next(iter(spec.submodule_search_locations)))
for p in package.rglob('*'):
 if p.is_file() and p.suffix!='.pyc': files['tilelang/'+str(p.relative_to(package))]=p
with tarfile.open(ARCHIVE,'w:gz',dereference=True) as tar:
 for rel,path in sorted(files.items()): tar.add(path,arcname=rel,recursive=False)
pathlib.Path(MANIFEST).write_text(json.dumps(versions))
"""
            package_code = ('ARCHIVE='+repr(str(root/'python-packages.tar.gz'))+'\nMANIFEST='+
                            repr(str(root/'python-packages.json'))+'\n'+package_code)
            run(['docker','exec',original,'python3','-c',package_code],120)
            for file in ('python-packages.tar.gz','python-packages.json'):
                run(['docker','cp',original+':'+str(root/file),str(root/file)],90)
            report['python_dependencies']=json.loads((root/'python-packages.json').read_text())
            with tarfile.open(root/'artifacts.tar.gz','w:gz') as t:
                t.add(target,arcname='binary/'+target.name)
                t.add(root/'runtime-libs.tar.gz',arcname='runtime-libs.tar.gz')
                t.add(root/'python-packages.tar.gz',arcname='python-packages.tar.gz')
                t.add(root/'python-packages.json',arcname='python-packages.json')
            report.update(binary=target.name,artifacts_sha256=hashlib.sha256((root/'artifacts.tar.gz').read_bytes()).hexdigest())
        elif action=='prepare':
            for archive,key in (('source.tar','source_sha256'),('artifacts.tar.gz','artifacts_sha256')):
                assert hashlib.sha256((root/archive).read_bytes()).hexdigest()==CONFIG[key]
            extract(root/'source.tar',root/'source')
            extract(root/'artifacts.tar.gz',root/'artifact')
            extract(root/'artifact/runtime-libs.tar.gz',root/'runtime-libs')
            extract(root/'artifact/python-packages.tar.gz',root/'python-packages')
            binaries=list((root/'artifact/binary').glob('_C*.so'))
            assert len(binaries)==1
            import shutil
            shutil.copy2(binaries[0],root/'source/deep_gemm'/binaries[0].name)
            run(['docker','image','inspect',IMAGE])
            sdk=Path('/usr/local/Ascend/cann-9.3.0')
            assert sdk.is_dir() and (sdk/'set_env.sh').is_file()
            idle_gate()
            args=['docker','run','-d','--name',name,'--label','codex.session=86d5bed9-315b-458c-a62c-ea3ca0b4ce55',
                  '--network','host','--ipc','host','--cap-add','IPC_LOCK','--ulimit','memlock=-1:-1']
            candidates=[Path('/dev/davinci'+str(i)) for i in range(8)]
            assert all(p.exists() for p in candidates)
            candidates += [Path('/dev/'+p) for p in ('davinci_manager','devmm_svm','hisi_hdc')]
            candidates += list(Path('/dev').glob('uburma*'))
            candidates += [p for d in Path('/dev').glob('uburma*') if d.is_dir() for p in d.iterdir()]
            for p in sorted(set(candidates)):
                if p.exists() and stat.S_ISCHR(p.stat().st_mode): args += ['--device',str(p)]
            for source,destination in ((root,root),(sdk,sdk),(Path('/usr/local/Ascend/driver'),Path('/usr/local/Ascend/driver'))):
                assert source.is_dir()
                mount='type=bind,source='+str(source)+',target='+str(destination)
                if source!=root: mount+=',readonly'
                args+=['--mount',mount]
            if Path('/etc/ascend_install.info').is_file():
                args+=['--mount','type=bind,source=/etc/ascend_install.info,target=/etc/ascend_install.info,readonly']
            args+=['--entrypoint','/bin/bash',IMAGE,'-c','sleep infinity']
            run(args,60)
            addresses=json.loads(run(['ip','-j','addr']))
            nic=next(x['ifname'] for x in addresses if any(a.get('local')==CONFIG['host'] for a in x.get('addr_info',[])))
            (root/'node.json').write_text(json.dumps(dict(nic=nic,revision=CONFIG['revision'],binary_revision=CONFIG['compiled_revision'])))
            # CPU import checks the binary/Python ABI before a communication launch.
            run(['docker','exec',name,'timeout','30','bash','-c',setup+'python3 -c '+shlex.quote('import deep_gemm; assert hasattr(deep_gemm._C,"_run_comm_scenario"); print("IMPORT_OK")')],40)
            report.update(nic=nic,binary_revision=CONFIG['compiled_revision'])
        elif action=='gate':
            idle_gate()
        elif action=='run':
            node=json.loads((root/'node.json').read_text())
            assert node['revision']==CONFIG['revision']
            case=CONFIG['case']
            receipts=root/'source/results'/CONFIG['attempt']
            receipts.mkdir(parents=True,exist_ok=True)
            out=receipts/(case+'.jsonl')
            assert not out.exists(), 'CASE_RECEIPT_ALREADY_EXISTS'
            log=root/(CONFIG['attempt']+'-'+case+'.log')
            assert not log.exists(), 'CASE_ALREADY_LAUNCHED'
            options={
              'F03':['--suite','paced','--plane','clos_fullmesh','--bs','256','--direction','write','--dtype','bf16','--builder','single','--pack','4','--mode','group32p','--pause-us','10','--wait-stages','1','--jetties','16_8'],
              'F04':['--suite','paced','--plane','clos_fullmesh','--bs','256','--direction','read','--dtype','fp8_scale','--builder','simt','--pack','4','--mode','group32p_nodrain','--pause-us','10','--wait-stages','1','--jetties','48_16'],
              'F06':['--suite','probe','--plane','clos_only','--bs','32','--direction','read','--dtype','fp8_scale','--builder','simd','--pack','4','--probe','wrap','--jetties','16_0'],
              'F07':['--suite','controls','--plane','clos_only','--bs','32','--direction','write','--dtype','bf16','--builder','simd','--pack','3','--scope','expert_peer','--layout','pre_aggregated','--jetties','native'],
            }
            net='export HCCL_SOCKET_IFNAME='+shlex.quote('='+node['nic'])+' GLOO_SOCKET_IFNAME='+shlex.quote(node['nic'])+'; '
            cmd=['torchrun','--nnodes=8','--nproc-per-node=8','--node-rank='+str(CONFIG['node']),
                 '--master-addr='+CONFIG['master'],'--master-port='+str(CONFIG['port']),
                 'tests/comm_scenarios/run.py','--run','--world','64','--hidden','512','--warmup','1','--samples','1','--output',str(out),*options[case]]
            with log.open('xb') as f:
                p=subprocess.run(['docker','exec',name,'timeout','-k','10','300','bash','-c',setup+net+shlex.join(cmd)],stdout=f,stderr=subprocess.STDOUT,timeout=330)
            text=log.read_text(errors='replace')
            mismatch=[]
            for line in text.splitlines():
                if 'COMM_MISMATCH ' in line:
                    try: mismatch.append(json.loads(line.split('COMM_MISMATCH ',1)[1]))
                    except ValueError: pass
            report.update(case=case,exit_code=p.returncode,log=str(log),mismatch_count=len(mismatch),mismatches=mismatch[:2])
            if p.returncode:
                report['error_excerpt']=[x[:400] for x in text.splitlines() if re.search(r'Error:|error:|mismatch|SIGSEGV|SIGABRT',x)][:6]
            assert p.returncode==0, 'FUNCTIONAL_CASE_FAILED'
            if CONFIG['node']==0:
                rows=[json.loads(x) for x in out.read_text().splitlines() if x.strip()]
                assert len(rows)==1 and rows[0]['status']=='passed' and len(rows[0]['rank_us'])==64
                report['receipt']={k:rows[0][k] for k in ('status','backend','payload_bytes','slowest_rank_us','created_channels')}
        elif action=='cleanup':
            p=subprocess.run(['docker','inspect','--format','{{index .Config.Labels "codex.session"}}',name],capture_output=True,text=True,timeout=10)
            if p.returncode==0:
                assert p.stdout.strip()=='86d5bed9-315b-458c-a62c-ea3ca0b4ce55'
                run(['docker','stop','--time','10',name],30)
                run(['docker','rm',name],20)
        else:
            raise ValueError('UNKNOWN_ACTION')
        report['status']='PASS'
    except Exception as exc:
        report.update(error_type=type(exc).__name__)
    (root/(action+'-state.json')).write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    return 0 if report['status']=='PASS' else 2


raise SystemExit(main())
