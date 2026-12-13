"""只读核对目标容器timer源码、CANN版本和标量存储/屏障API，不启动NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import sys

from run_queued64_full import BASE_SHA


PROBE=r'''
import hashlib,json,os,re,shutil,subprocess
from pathlib import Path
package=Path('/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm')
header=package/'include/deep_gemm/mega_moe_timer_device.hpp'
text=header.read_text();actual=hashlib.sha256(text.encode()).hexdigest()
roots=[]
for value in (os.environ.get('ASCEND_HOME_PATH'),os.environ.get('ASCEND_TOOLKIT_HOME'),'/usr/local/Ascend/ascend-toolkit/latest'):
 if value and Path(value).is_dir() and Path(value).resolve() not in roots:roots.append(Path(value).resolve())
versions=[];snippets=[];searched=[]
for root in roots[:3]:
 for path in (root/'version.info',root/'version.cfg',root/'ascend_toolkit_install.info',root/'aarch64-linux/ascend_toolkit_install.info'):
  if path.is_file() and path.stat().st_size<65536:
   values=[s.strip()[:240] for s in path.read_text(errors='replace').splitlines() if re.search(r'(?i)version|arch|platform|soc',s)]
   versions.append(dict(path=str(path),lines=values[:12]))
 for folder in (root/'aarch64-linux/asc/include/c_api',root/'aarch64-linux/asc/impl/c_api',root/'include/ascendc/c_api'):
  if not folder.is_dir():continue
  searched.append(str(folder));paths=[]
  command=shutil.which('rg')
  if command:
   result=subprocess.run([command,'-l','--glob','*.h','--glob','*.hpp','asc_store_dev|asc_sync_data_barrier|DSB_DDR',str(folder)],capture_output=True,text=True,timeout=20)
   paths=[Path(s) for s in result.stdout.splitlines()[:16]]
  else:
   for i,path in enumerate(folder.rglob('*')):
    if i>=2000:break
    if path.is_file() and path.suffix in ('.h','.hpp') and path.stat().st_size<=524288:
     value=path.read_text(errors='replace')
     if any(k in value for k in ('asc_store_dev','asc_sync_data_barrier','DSB_DDR')):paths.append(path)
    if len(paths)>=16:break
  for path in paths:
   if path.stat().st_size>524288:continue
   lines=path.read_text(errors='replace').splitlines();indexes=set()
   for i,line in enumerate(lines):
    if any(k in line for k in ('asc_store_dev','asc_sync_data_barrier','DSB_DDR')):indexes.update(range(max(0,i-2),min(len(lines),i+4)))
   snippets.append(dict(path=str(path),lines=[dict(line=i+1,text=lines[i][:320]) for i in sorted(indexes)[:24]]))
model=[];smi=shutil.which('npu-smi')
if smi:
 result=subprocess.run([smi,'info','-t','board','-i','0'],capture_output=True,text=True,timeout=15)
 model=[line.strip()[:240] for line in result.stdout.splitlines() if re.search(r'(?i)chip.*name|product.*name|board.*name|soc.*version|npu.*name',line)][:8]
runtime_lines=[]
for rel in ('__init__.py','include/deep_gemm/mega_moe.hpp'):
 source=(package/rel).read_text()
 keys=('get_library_root_path','_C.init','timer.end(KERNEL_TIMING_IDX)','timer.flush()','kCleanupReadyID')
 runtime_lines.append(dict(path=rel,lines=[dict(line=i+1,text=s[:320]) for i,s in enumerate(source.splitlines()) if any(k in s for k in keys)][:14]))
print(json.dumps(dict(status='PASS',purpose='read-only timer/CANN API provenance; no workload or fix PASS',
 npu_workloads_started=False,timer_header_sha256=actual,expected_header_sha256=EXPECTED_HEADER,
 timer_header_matches_blue=actual==EXPECTED_HEADER,toolkit_roots=[str(p) for p in roots],versions=versions,
 api_search_roots=searched,api_snippets=snippets[:16],device_model_lines=model,package_runtime_source=runtime_lines)),flush=True)
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；仅65主机已验证容器，仅读已安装timer头、CANN版本、标量store/DSB API头和设备型号字段；不导入Torch、不编译、不初始化通信或启动NPU、不改安装包。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    source=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    remote="import json,subprocess,types\nhelpers=types.ModuleType('helpers');exec(compile(COMMON,'runtime','exec'),helpers.__dict__)\nhelpers.HOST='7.248.102.65'\nexecute,image=helpers.runtime()\nr=subprocess.run(execute+['/run/pr3-ep32-build/venv/bin/python3','-B','-c',PROBE],capture_output=True,text=True,timeout=100)\nassert r.returncode==0,'read-only API probe failed: '+r.stderr[-1000:]\nreport=json.loads(r.stdout.splitlines()[-1]);report['container_image']=image\nprint(json.dumps(report),flush=True)\n"
    prelude='COMMON='+repr(payload['common'])+'\nPROBE='+repr("EXPECTED_HEADER='6e8b139e3e56f06d8819608e49cfce5f9a092ee2b1110330c3cb1962fe8bad7a'\n"+PROBE)+'\n'
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:report=ssh.run('7.248.102.65',remote_script(remote,prelude),'timer-store-api',timeout=120)
    assert report.get('status')=='PASS',report
    (output/'timer-store-api-evidence.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    assert len(json.dumps(report).encode())<45000
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
