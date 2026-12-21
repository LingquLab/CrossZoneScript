"""绿区固定取源码，79 新目录完整构建 MEM Kernel/Host 并运行四档三轮冒烟。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

REV = '61ae32c56fdafd8d3cb442e4cf7a4da8b1114d1c'
HOST = 'root@90.90.93.79'
work = Path(tempfile.mkdtemp(prefix='mem-packet79-smoke-', dir=Path.cwd()))
options = ['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
def run(cmd, timeout=120):
    p = subprocess.run(cmd,capture_output=True,timeout=timeout)
    if p.returncode:
        (work/'failure.log').write_bytes(p.stdout+p.stderr)
        raise RuntimeError('green preparation or SSH failed; diagnostics saved')
    return p.stdout

REMOTE = r"""
import concurrent.futures,hashlib,json,os,re,subprocess,sys,tarfile
from pathlib import Path
root=Path(sys.argv[1])
revision=sys.argv[2]
source=root/'source/dispatch/dispatch-release'
build=root/'build'
phase='unpack'
report={'host':'90.90.93.79','revision':revision,'directory':str(root),'passed':False,
        'npu_workload_launched':False,'builds':[]}
def execute(name,cmd,timeout=240,env=None):
 p=subprocess.run(cmd,capture_output=True,timeout=timeout,env=env)
 content=p.stdout+p.stderr
 (root/(name+'.log')).write_bytes(content)
 report['builds'].append({'name':name,'exit_code':p.returncode})
 if p.returncode:
  lines=content.decode(errors='replace').splitlines()
  report['diagnostics']=[x[:450] for x in lines if 'error:' in x.lower() or 'fatal' in x.lower()][:12]
  report['tail']=[x[:350] for x in lines[-5:]]
  raise RuntimeError(name+' failed')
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
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  return dict(pool.map(probe,[0,4,8,12]))
try:
 (root/'source').mkdir()
 with tarfile.open(root/'source.tar') as t:
  assert all(not m.issym() and not m.islnk() and not m.name.startswith('/') and '..' not in Path(m.name).parts for m in t.getmembers())
  t.extractall(root/'source')
 phase='dependencies'
 old=Path('/root/ubx-mem-stage2-c56-d06c3896-wait-20261221/build')
 assert (old/'CMakeCache.txt').is_file(),'known compatible build missing'
 cache={}
 for line in (old/'CMakeCache.txt').read_text().splitlines():
  if not line or line.startswith(('#','//')) or '=' not in line or ':' not in line.split('=',1)[0]:continue
  key,value=line.split('=',1)
  cache[key.split(':',1)[0]]=value
 tile=Path(cache['UBX_TILEXR_SOURCE'])
 install=Path(cache['TILEXR_INSTALL'])
 assert tile.is_dir() and install.is_dir()
 calibrator=old/'ubx_clock_calibrate'
 assert calibrator.is_file()
 # 同一已验证通信依赖继续使用，业务 Kernel 和公共 Host 统计库全部从新源码构建。
 report['dependency_build']=str(old)
 report['tilexr_source']=str(tile)
 report['tilexr_install']=str(install)
 report['calibrator_sha256']=hashlib.sha256(calibrator.read_bytes()).hexdigest()
 ldd=execute('clock-link-inspect',['ldd',str(calibrator)],30).decode()
 clocklibs=re.findall(r'libtilexr-diagnostics[^\s]*\s+=>\s+(\S+)',ldd)
 assert clocklibs,'clock diagnostics library not resolved'
 clocklib=Path(clocklibs[0]).parent
 phase='configure'
 execute('configure',['cmake','-S',str(source),'-B',str(build),'-DUBX_BUILD_ASCEND=OFF',
                      '-DUBX_BUILD_MEM_REMOTE=ON','-DUBX_EP_SIZE=16','-DBUILD_TESTING=OFF',
                      '-DUBX_TILEXR_SOURCE='+str(tile),'-DTILEXR_INSTALL='+str(install)],180)
 phase='compile'
 execute('compile',['cmake','--build',str(build),'--target','mem_remote','mem_plan','-j4'],300)
 report['targets']={name:(build/name).is_file() for name in ['mem_remote','mem_plan','ubx_mem_local.o']}
 assert all(report['targets'].values())
 report['binaries']={name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in report['targets']}
 phase='plan-check'
 report['plans']=[]
 for key in ['P1-clos-fanout-L1024','P4-clos-fanout-L4096','P16-clos-fanout-L16384','P48-clos-fanout-L49152']:
  result=execute('plan-'+key,[str(build/'mem_plan'),str(source/'docs/plans'),key,'16'],15).decode()
  assert 'tasks=48 payload_bytes=11796480 read_bytes=0 write_bytes=11796480' in result
  report['plans'].append({'case':key,'tasks':48,'payload_bytes':11796480})
 phase='occupancy'
 report['occupancy']=occupancy()
 if set(report['occupancy'].values())=={'idle'}:
  phase='smoke'
  report['npu_workload_launched']=True
  # 限定每档三轮。脚本只回收本次创建的子进程，不清理其他占用。
  p=subprocess.run(['python3',str(source/'tests/hardware/mem/run_clos_ports.py'),'--packet-sizes','--smoke',
                    '--build-dir',str(build),'--calibrator',str(calibrator),'--clock-lib',str(clocklib),
                    '--worker-timeout','90','--output',str(root/'smoke')],capture_output=True,timeout=720)
  (root/'smoke.log').write_bytes(p.stdout+p.stderr)
  report['smoke_exit']=p.returncode
  manifest=root/'smoke/manifest.json'
  if manifest.exists():
   m=json.loads(manifest.read_text())
   report['passed']=p.returncode==0 and m.get('passed',False) and len(m.get('results',{}))==4 and all(
        v.get('passed') and v.get('completed')==3 and v.get('payload_bytes_per_round')==11796480
        for v in m.get('results',{}).values())
   report['smoke']={'backend':m.get('backend'),'passed':m.get('passed',False),'results':{}}
   for key,v in m.get('results',{}).items():
    report['smoke']['results'][key]={'passed':v.get('passed',False),'completed':v.get('completed'),
      'packet_bytes':int(v['case']['packet_bytes']),'packets_per_core':int(v['case']['packets_per_core']),
      'payload_bytes_per_round':v.get('payload_bytes_per_round'),'error':v.get('error'),
      'sender_ports':[{'port':x['port'],'mem_tx':x['delta']['ub_mem_pkt_cnt_tx'],
                       'ambiguous':x['ambiguous_fields'],'share':x.get('mem_tx_share')}
                      for x in v.get('counter_delta',[]) if x['device']==0]}
  if p.returncode:
   report['tail']=[x[:350] for x in p.stderr.decode(errors='replace').splitlines()[-7:]]
   report['workers']={}
   for path in sorted((root/'smoke').glob('*/rank*.log')):
    lines=path.read_text(errors='replace').splitlines()
    if lines:report['workers'][str(path.relative_to(root))]=[x[:250] for x in lines[-3:]]
  report['occupancy_after']=occupancy()
except Exception as exc:
 report['error']=type(exc).__name__+': '+str(exc)
report['phase']=phase
(root/'receipt.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
"""
# 独立解析绿区脚本和远端脚本，防止层间换行或正则转义出错。
REMOTE=REMOTE.replace(chr(92)*2,chr(92))
try:
    import ast
    ast.parse(REMOTE)
    run(['git','init',str(work/'src')])
    run(['git','-C',str(work/'src'),'remote','add','origin','https://github.com/Choasp/UBX.git'])
    run(['git','-C',str(work/'src'),'fetch','--depth','1','origin',REV])
    exact=run(['git','-C',str(work/'src'),'rev-parse','FETCH_HEAD']).decode().strip()
    assert exact==REV
    archive=work/'source.tar'
    archive.write_bytes(run(['git','-C',str(work/'src'),'archive',REV,'dispatch/dispatch-release']))
    script=work/'remote.py'
    script.write_text(REMOTE)
    directory=run(['ssh',*options,HOST,'mktemp -d /root/ubx-mem-packet-smoke79-XXXXXX']).decode().strip()
    assert directory.startswith('/root/ubx-mem-packet-smoke79-') and len(directory.splitlines())==1
    for path in (archive,script):
        arg=str(path)
        if os.name=='nt':arg=run(['cygpath','-u',arg]).decode().strip()
        run(['scp',*options,arg,HOST+':'+directory+'/'+path.name])
    out=run(['ssh',*options,HOST,"bash -lc 'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1; python3 "+directory+"/remote.py "+directory+" "+REV+"'"],1320)
    (work/'result.json').write_bytes(out)
    result=json.loads(out.decode(errors='replace').splitlines()[-1])
    print(json.dumps(result))
except Exception as exc:
    print(json.dumps({'passed':False,'host':'90.90.93.79','revision':REV,'phase':'green-prepare-or-ssh','error':str(exc)}))
