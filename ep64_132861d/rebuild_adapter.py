"""CPU-only repair of external-memory test binding; immutable full5 device kernel."""
from pathlib import Path
import json,subprocess,shlex
here=Path(__file__).resolve().parent
old=json.loads(Path('ep64-132861d-build-recovery1/result.json').read_text(encoding='utf-8'))
assert old['ssh_exit']==0 and old['records'][0]['status']=='PASS'
build=old['records'][0]
remote=r'''
import pathlib,sys,json,subprocess,shlex,hashlib,os,time
cfg=json.loads(sys.argv[1]);root=pathlib.Path(cfg['root']);source=root/'source'
expected='ma-job-4f641ec7-305a-4eee-9f78-2b663351d044'
assert any(expected in v for k,v in os.environ.items() if 'JOB' in k),'wrong job'
assert hashlib.sha256((root/'build/full5_distributed.o').read_bytes()).hexdigest()==cfg['binaries']['full5_distributed.o']['sha256']
local=pathlib.Path(cfg['local_build']).parent/'external-registration-adapter2';local.mkdir(exist_ok=False)
generator=local/'make_continuous_bridge.py';generator.write_bytes(sys.stdin.buffer.read())
try:
    with (local/'generate.stdout').open('w') as out,(local/'generate.stderr').open('w') as err:
        p=subprocess.run([sys.executable,str(generator),str(source),str(local)],stdout=out,stderr=err,timeout=30)
    assert p.returncode==0,'host adapter generation failed'
    sdk=pathlib.Path(cfg['tilexr_prefix']);cann=pathlib.Path(cfg['toolkit'])
    command='source '+shlex.quote(str(cann/'set_env.sh'))+' && '+shlex.join(['g++','-std=c++20','-O2','-Wall','-Wextra','-Werror','-fPIC','-shared','-I'+str(source/'deep_gemm/include'),'-I'+str(source/'tests/megamoe_pooled'),'-I'+str(sdk/'include'),'-I'+str(cann/'include'),str(local/'continuous_bridge.cpp'),'-L'+str(sdk/'lib64'),'-ltile-comm','-L'+str(cann/'lib64'),'-lascendcl','-ldl','-Wl,-rpath,'+str(sdk/'lib64'),'-Wl,-rpath,'+str(cann/'lib64'),'-o',str(local/'continuous_bridge.so')])
    with (local/'compile.stdout').open('w') as out,(local/'compile.stderr').open('w') as err:
        p=subprocess.run(['bash','-lc',command],stdout=out,stderr=err,timeout=90)
    if p.returncode:
        errors=[x[:350] for x in (local/'compile.stderr').read_text(errors='replace').splitlines() if 'error:' in x or 'fatal:' in x][-6:]
        raise RuntimeError(json.dumps({'phase':'CPU host adapter compile','exit_code':p.returncode,'errors':errors}))
    assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==cfg['sdk_sha256']
    cfg['host_sources']=json.loads((local/'host-adapter-identity.json').read_text())
    lib=local/'continuous_bridge.so';tmp=root/'build/continuous_bridge.so.part-external2';tmp.write_bytes(lib.read_bytes());os.replace(tmp,root/'build/continuous_bridge.so')
    for name in ['continuous_bridge.cpp','upstream_host_adapter.cpp','host-adapter-identity.json']:
        (root/'build'/('external2-'+name)).write_bytes((local/name).read_bytes())
    cfg['binaries']['continuous_bridge.so']={'bytes':lib.stat().st_size,'sha256':hashlib.sha256(lib.read_bytes()).hexdigest()}
    cfg['scope']='CPU-only host adapter rebuild; explicit UDMA registration mode; original device kernel unchanged'
    cfg['adapter_registration_mode']='TILEXR_UDMA_USE_PEER_MEM=0; 2 MiB aligned subrange, owner delta gathered for IPC, 64-bit registry and saturated uint32 length checked'
    cfg['sdk_owned_peer_memory_register_guard']=b'TileXRUDMARegister cannot replace communicator-owned peer memory' in (sdk/'lib64/libtile-comm.so').read_bytes()
    cfg['npu_workload_started']=False;cfg['utc']=time.time()
    (root/'adapter-external2-build-result.json').write_text(json.dumps(cfg,indent=2))
    print('__ADAPTER__'+json.dumps(cfg),flush=True)
except Exception as exc:
    print('__ADAPTER__'+json.dumps({'status':'FAIL','error_type':type(exc).__name__,'detail':str(exc)[:2200],'logs':str(local),'npu_workload_started':False}),flush=True)
    raise SystemExit(1)
'''
ssh=Path('C:/Windows/System32/OpenSSH/ssh.exe');key=Path.home()/'.ssh/public_huabei3_fp8.pem'
args=[str(ssh),'-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-i',str(key),'-p','32557','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',shlex.join(['python3','-c',remote,json.dumps(build,separators=(',',':'))])]
save=Path('ep64-132861d-adapter-rebuild2');save.mkdir(exist_ok=True)
with (save/'stdout').open('wb') as out,(save/'stderr').open('wb') as err:
    p=subprocess.run(args,input=(here/'make_continuous_bridge.py').read_bytes(),stdout=out,stderr=err,timeout=135)
records=[json.loads(line.split('__ADAPTER__',1)[1]) for line in (save/'stdout').read_text(encoding='utf-8',errors='replace').splitlines() if '__ADAPTER__' in line]
result={'scope':'Exact CPU-only external registration host adapter rebuild','ssh_exit':p.returncode,'records':records}
(save/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result),flush=True)
raise SystemExit(p.returncode)
