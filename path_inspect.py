"""只分析已完成16p测试的Host日志，修复peer缺少本地起始标记造成的取证失败。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess

REMOTE=r'''import collections,hashlib,json,pathlib,re
root=pathlib.Path('/home/c00996840/ai/ArcVexa');exp=root/'run/experiments/a5-ep16-clos-20261207'
if PAYLOAD.get('start_only'):
 print((exp/'run-start.json').read_text());raise SystemExit(0)
start=PAYLOAD['epoch']
files=[]
for base in [root/'run/plog',exp/'plog']:
 if base.is_dir():files.extend(p for p in base.rglob('plog-*.log') if p.stat().st_mtime>=start-120)
matches=[];clos=[];errors=[];counts=collections.Counter()
for path in sorted(files):
 for line in path.read_text(errors='replace').splitlines():
  if 'HCCL' not in line:continue
  if re.search(r'CLOS|net.?layer|net.?level|layer.?id|level1|level.1|topo',line,re.I):
   clean=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',line)
   counts['topology_lines']+=1
   if len(matches)<16:matches.append(dict(file=str(path.relative_to(root)),line=clean[:650]))
   if 'CLOS' in line.upper():
    counts['clos_lines']+=1
    if len(clos)<16:clos.append(dict(file=str(path.relative_to(root)),line=clean[:750]))
   for value in re.findall(r'(?:net.?layer|layer.?id|level)[\[=: ]+(\d+)',line,re.I):counts['layer_or_level_'+value]+=1
  if '[ERROR]' in line and len(errors)<5:errors.append(line[:500])
peerlog=exp/'peer-paths.log'
collector_error=[]
if peerlog.is_file():
 for line in peerlog.read_text(errors='replace').splitlines():
  if 'FileNotFoundError' in line or 'run-start.json' in line:collector_error.append(line[:300])
operation=json.loads((exp/'rootinfo-operation.json').read_text())
assert operation['restored'] and hashlib.sha256(pathlib.Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest()==operation['original_sha256']
report=dict(read_only=True,plog_files_scanned=len(files),counts=dict(counts),clos_excerpt=clos,topology_excerpt=matches,first_hccl_errors=errors,collector_error=collector_error,rootinfo_restored=True,npu_tests_restarted=False)
(exp/'path-analysis.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--args-file',type=Path);args=parser.parse_args()
    assert not args.args_file or json.loads(args.args_file.read_text())=={}
    base=Path.cwd();context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
    def query(host,payload):
        code='PAYLOAD='+repr(payload)+'\n'+REMOTE
        p=subprocess.run([context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                          '-o','ConnectTimeout=10','root@'+host,'python3 -'],input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=70)
        (base/('a5-path-analysis-'+host+'.log')).write_bytes(p.stdout+p.stderr)
        assert p.returncode==0,'path_query_failed'
        return json.loads(p.stdout)
    start=query(context['hosts'][0],{'start_only':True})
    def inspect(host):return dict(host=host,**query(host,{'epoch':start['epoch']}))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:reports=list(pool.map(inspect,context['hosts']))
    report=dict(phase='saved_clos_path_analysis',hosts=reports,npu_tests_restarted=False)
    (base/'a5-clos-path-analysis.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,ensure_ascii=True))

if __name__=='__main__':main()
