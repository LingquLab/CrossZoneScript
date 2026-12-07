"""只读抽取已完成HCCL测试的算法／传输选择证据，避免把算法注册或拓扑枚举当作实走路径。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess

REMOTE=r'''import collections,json,pathlib,re
root=pathlib.Path('/home/c00996840/ai/ArcVexa');exp=root/'run/experiments/a5-ep16-clos-20261207'
old=json.loads((exp/'path-analysis.json').read_text())
files=list(dict.fromkeys(item['file'] for item in old['clos_excerpt']))
selected=[];transport=[];counts=collections.Counter()
for name in files:
 p=root/name
 for line in p.read_text(errors='replace').splitlines():
  if 'HCCL' not in line or 'DFX_REGISTER_ALG_ATTRS' in line:continue
  if re.search(r'select.*(?:algo|executor)|(?:algo|executor).*select|net_layer\[1\].*(?:used|connect|transport|channel)|(?:network|net)level.*1|layer.?1.*(?:URMA|UB|CLOS)|CcuSchedAllReduce',line,re.I):
   counts['selection_matches']+=1
   if len(selected)<12:selected.append(line[:800])
  if re.search(r'(?:Transport|Channel|Socket|HcclSocket).*(?:connect|remote|rank|establish|create)|net_layer\[1\].*addrs size\[[1-9]',line,re.I):
   counts['transport_matches']+=1
   if len(transport)<8:transport.append(line[:750])
report=dict(read_only=True,files=files,counts=dict(counts),selection_excerpt=selected,transport_excerpt=transport,npu_tests_started=False)
(exp/'network-selection-analysis.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--args-file',type=Path);args=parser.parse_args()
 assert not args.args_file or json.loads(args.args_file.read_text())=={}
 base=Path.cwd();context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
 def inspect(host):
  p=subprocess.run([context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'python3 -'],input=REMOTE.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
  (base/('network-selection-'+host+'.log')).write_bytes(p.stdout+p.stderr)
  assert p.returncode==0,'network_selection_read_failed'
  return dict(host=host,**json.loads(p.stdout))
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:reports=list(pool.map(inspect,context['hosts']))
 print(json.dumps(dict(phase='saved_network_selection',hosts=reports,npu_tests_started=False),ensure_ascii=True))

if __name__=='__main__':main()
