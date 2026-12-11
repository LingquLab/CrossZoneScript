"""只读定位失败 HCCL 任务的 RoCE 动态库和已导出 verbs 符号，不安装或加载未知库。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

import arcvexa_mc2_16p as smoke

DIAG = r'''
import json,os,pathlib,re,shutil,socket,subprocess
tokens=('ibverbs','hiroce','hrn5','hccp','rdma','hns','hisdk','urma')
roots=[pathlib.Path('/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64'),pathlib.Path('/usr/local/Ascend/driver/lib64'),pathlib.Path('/usr/lib64'),pathlib.Path('/usr/local/lib64')]
found={}
for root in roots:
 if not root.is_dir():continue
 for base,dirs,names in os.walk(root):
  depth=len(pathlib.Path(base).relative_to(root).parts)
  if depth>=2:dirs[:]=[]
  for name in names:
   if '.so' not in name or not any(t in name.lower() for t in tokens):continue
   p=pathlib.Path(base)/name
   if p.is_file():found[str(p.resolve())]=p
items=[]
for real,p in sorted(found.items())[:40]:
 row={'path':str(p),'resolved':real,'bytes':p.stat().st_size}
 if shutil.which('nm') and any(t in p.name.lower() for t in ('ibverbs','hiroce','hccp')):
  q=subprocess.run(['nm','-D','--defined-only',real],capture_output=True,text=True,timeout=8)
  symbols=[]
  for line in q.stdout.splitlines():
   if re.search(r'\bibv_(get_device_list|get_device_name|open_device|create_comp_channel|create_cq|destroy_cq|destroy_comp_channel|close_device|free_device_list)\b|hiroce.*create_cq',line):symbols.append(line.split()[-1])
  row['selected_exported_symbols']=symbols[:24]
 if 'hccp' in p.name.lower():
  with p.open('rb') as stream:raw=stream.read(32000000)
  row['embedded_library_names']=sorted({v.decode('ascii') for v in re.findall(rb'lib[A-Za-z0-9_.+-]*(?:roce|verbs|hccp|rdma|urma|hrn|hns)[A-Za-z0-9_.+-]*\.so(?:\.[0-9]+)*',raw,re.I)})[:30]
 items.append(row)
loglines=[]
for category in ('run','debug'):
 directory=pathlib.Path.home()/'ascend/log'/category/'plog'
 if not directory.is_dir():continue
 for path in sorted(directory.glob('plog-'+str(PID)+'_*'))[-1:]:
  text=path.read_bytes()[:1000000].decode('utf-8','replace')
  hits=[{'line':n,'text':line[:500]} for n,line in enumerate(text.splitlines(),1)
        if re.search(r'hiroce|lib.*verbs|dlopen|load.*lib|cq.*(depth|size|cqe)|cq_depth',line,re.I)]
  loglines.append({'path':str(path),'matches':hits[:12]})
cache=[]
if shutil.which('ldconfig'):
 q=subprocess.run(['ldconfig','-p'],capture_output=True,text=True,timeout=8)
 cache=[line.strip() for line in q.stdout.splitlines() if any(t in line.lower() for t in tokens)][:24]
print()
print('ARCVEXA_REMOTE_RESULT '+json.dumps({'hostname':socket.gethostname(),'libraries':items,'ldconfig_matches':cache,'own_task_log_library_lines':loglines}))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数文件；只读检查本轮已确认失败的两台机器')
    parser.parse_args()
    job=Path('D:/cross_zone/ArcVexa/run/experiments/mc2-16p-20261211T113944Z-08f8ffa0')
    smoke.CAPTURE_DIR=job/'roce-library-captures'
    smoke.CAPTURE_DIR.mkdir(exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures={h:pool.submit(smoke.remote,h,'PID='+str(pid)+'\n'+DIAG,timeout=60,activate=True)
                 for h,pid in (('ma-0',297763),('ma-1',246468))}
        hosts={h:f.result() for h,f in futures.items()}
    result={'read_only':True,'library_loaded_by_probe':False,'cq_creation_attempted':False,'hosts':hosts}
    (job/'roce-libraries.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert len(json.dumps(result).encode())<55000
    print(json.dumps(result))


if __name__=='__main__':
    main()
