"""绿区准备固定 UBX 提交后上传，在 79 复用已验证 ELF 与库，编译 Host 采样钩子。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

REV = 'cf7c5d58c7f629a791fafe205bfca4541d7b0f4e'
HOST = 'root@90.90.93.79'
work = Path(tempfile.mkdtemp(prefix='mem-clos-ports79-', dir=Path.cwd()))
opts = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10']
def run(argv, timeout=120, data=None):
    p=subprocess.run(argv,input=data,capture_output=True,timeout=timeout)
    if p.returncode:
        (work/'failure.log').write_bytes(p.stdout+p.stderr)
        raise RuntimeError('command failed; bounded diagnostics saved locally')
    return p.stdout
remote_program = r"""
import concurrent.futures,hashlib,json,os,re,shlex,shutil,subprocess,sys,tarfile
from pathlib import Path
root=Path(sys.argv[1])
release=root/'source/dispatch/dispatch-release'
phase='prepare'
def run(cmd, timeout=180, cwd=None, env=None):
 p=subprocess.run(cmd,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout)
 (root/(phase+'.log')).write_bytes(p.stdout)
 if p.returncode:raise RuntimeError(phase+' failed')
 return p.stdout
def occupancy():
 def probe(card):
  try:
   p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(card)],capture_output=True,text=True,timeout=8)
   if p.returncode:return card,'unknown'
   if re.search(r'Process id\s*:',p.stdout):return card,'busy'
   if re.search(r'NPU ID\s*:\s*'+str(card)+r'(?:\s|$)',p.stdout):return card,'idle'
  except Exception:pass
  return card,'unknown'
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:return dict(pool.map(probe,[0,4,8,12]))
report={'host':'90.90.93.79','passed':False,'directory':str(root),'npu_workload_launched':False}
try:
 root.joinpath('source').mkdir()
 with tarfile.open(root/'source.tar') as t:
  members=t.getmembers()
  assert all(not m.issym() and not m.islnk() and not m.name.startswith('/') and '..' not in Path(m.name).parts for m in members)
  t.extractall(root/'source')
 report['occupancy']=occupancy()
 if set(report['occupancy'].values())!={'idle'}:
  report['phase']='occupancy';print(json.dumps(report));sys.exit(0)
 phase='find-build'
 target_sha='7158921568c14b719042dd261688989fc393ebb583e901586338cf508965ba3b'
 candidates=[]
 for parent in Path('/root').glob('ubx-mem*'):
  for path in parent.glob('**/CMakeFiles/mem_remote.dir/link.txt'):
   build=path.parents[2]
   elf=build/'ubx_mem_local.o'
   if elf.is_file() and hashlib.sha256(elf.read_bytes()).hexdigest()==target_sha and (build/'ubx_clock_calibrate').is_file():
    candidates.append(build)
 assert candidates,'compatible build not found'
 build=sorted(candidates,key=lambda p:('d06c389' in str(p),str(p)),reverse=True)[0]
 flags=(build/'CMakeFiles/mem_remote.dir/flags.make').read_text()
 opts=[]
 for key in ['CXX_DEFINES','CXX_INCLUDES','CXX_FLAGS']:
  opts+=shlex.split(re.search(r'(?m)^'+key+r' = (.*)$',flags)[1])
 link=shlex.split((build/'CMakeFiles/mem_remote.dir/link.txt').read_text())
 newbuild=root/'build';newbuild.mkdir()
 newobj=newbuild/'remote.cpp.o'
 phase='compile-host'
 run([link[0],'-I'+str(release/'include'),'-I'+str(release/'tests/hardware/mem'),*opts,'-c',str(release/'tests/hardware/mem/remote.cpp'),'-o',str(newobj)])
 for i,arg in enumerate(link):
  if arg.endswith('CMakeFiles/mem_remote.dir/tests/hardware/mem/remote.cpp.o'):link[i]=str(newobj)
  if i and link[i-1]=='-o':link[i]=str(newbuild/'mem_remote')
 phase='link-host';run(link,cwd=build)
 shutil.copy2(build/'ubx_mem_local.o',newbuild/'ubx_mem_local.o')
 report['kernel_sha256']=target_sha
 report['reused_build']=str(build)
 report['host_sha256']=hashlib.sha256((newbuild/'mem_remote').read_bytes()).hexdigest()
 # 独立校时库由已验证的校时程序 RUNPATH 解析，提取其 libtilexr-diagnostics 所在目录。
 ldd=run(['ldd',str(build/'ubx_clock_calibrate')]).decode()
 clocklibs=re.findall(r'libtilexr-diagnostics[^\s]*\s+=>\s+(\S+)',ldd)
 if not clocklibs:clocklibs=re.findall(r'libtilexr[^\s]*diagnostics[^\s]*\s+=>\s+(\S+)',ldd)
 assert clocklibs,'clock diagnostics library path not resolved'
 clocklib=Path(clocklibs[0]).parent
 env=os.environ.copy()
 # 从旧构建的 link/RPATH 保留被测 TileXR 版本，校时库只传给隔离校时子进程。
 rpath=next((x.split('-Wl,-rpath,',1)[1] for x in link if x.startswith('-Wl,-rpath,')), '')
 if rpath:env['LD_LIBRARY_PATH']=rpath+':'+env.get('LD_LIBRARY_PATH','')
 report['occupancy_before_run']=occupancy()
 if set(report['occupancy_before_run'].values())!={'idle'}:
  report['phase']='occupancy-before-run';print(json.dumps(report));sys.exit(0)
 phase='four-fanout';report['npu_workload_launched']=True
 cmd=['python3',str(release/'tests/hardware/mem/run_clos_ports.py'),'--build-dir',str(newbuild),
      '--calibrator',str(build/'ubx_clock_calibrate'),'--clock-lib',str(clocklib),'--output',str(root/'results')]
 p=subprocess.run(cmd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=1200)
 (root/'run.log').write_bytes(p.stdout)
 report['run_exit']=p.returncode
 manifest=root/'results/manifest.json'
 if manifest.exists():
  m=json.loads(manifest.read_text());report['passed']=m['passed'];report['results']={}
  for k,v in m['results'].items():
   report['results'][k]={'valid':v['valid'],'warmup':v['warmup'],'rank_gbs':v['metrics']['payload_gbs']['median'],
     'sender_ports':[x for x in v['counter_delta'] if x['device']==int(k)],
     'receiver_mem_rx':[{'device':x['device'],'port':x['port'],'packets':x['delta']['ub_mem_pkt_cnt_rx'],
                         'port_rx_raw':x['delta']['rx_busi_flit_num'],'ambiguous':x['ambiguous_fields']}
                        for x in v['counter_delta'] if x['device']!=int(k)],
     'idle_mem':[{'device':x['device'],'port':x['port'],'tx':x['delta']['ub_mem_pkt_cnt_tx'],
                  'rx':x['delta']['ub_mem_pkt_cnt_rx']} for x in v['idle_delta']
                 if x['delta']['ub_mem_pkt_cnt_tx'] or x['delta']['ub_mem_pkt_cnt_rx']]}
 if p.returncode:
  report['failure_tail']=p.stdout.decode(errors='replace').splitlines()[-6:]
 report['phase']=phase
except Exception as e:
 report['phase']=phase;report['error']=type(e).__name__+': '+str(e)
save=root/'receipt.json';save.write_text(json.dumps(report,indent=2))
print(json.dumps(report))
"""
try:
    run(['git','init',str(work/'src')])
    run(['git','-C',str(work/'src'),'remote','add','origin','https://github.com/Choasp/UBX.git'])
    run(['git','-C',str(work/'src'),'fetch','--depth','1','origin','UBX-dispatch-ep16-mem-bandwidth'])
    revision=run(['git','-C',str(work/'src'),'rev-parse',REV+'^{commit}']).decode().strip()
    assert revision.startswith(REV)
    archive=work/'source.tar'
    archive.write_bytes(run(['git','-C',str(work/'src'),'archive',revision,'dispatch/dispatch-release']))
    program=work/'remote.py';program.write_text(remote_program)
    remote=run(['ssh',*opts,HOST,'mktemp -d /root/ubx-mem-clos-ports79-XXXXXX']).decode().strip()
    for path in [archive,program]:
        arg=str(path)
        if os.name=='nt':arg=run(['cygpath','-u',arg]).decode().strip()
        run(['scp',*opts,arg,HOST+':'+remote+'/'+path.name])
    # 只在本任务目录生成文件与进程，不终止其他任务。
    out=run(['ssh',*opts,HOST,"bash -lc 'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1; python3 "+remote+"/remote.py "+remote+"'"],1500)
    (work/'result.json').write_bytes(out)
    lines=out.decode(errors='replace').splitlines()
    result=json.loads(lines[-1]);result['revision']=revision
    print(json.dumps(result))
except Exception as e:
    print(json.dumps({'passed':False,'phase':'green-prepare-or-ssh','error':str(e)}))
