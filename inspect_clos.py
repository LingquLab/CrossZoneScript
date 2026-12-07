"""只读读取已保存的Clos验收与恢复状态，不重跑测试或改rootinfo。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--args-file',type=Path);args=parser.parse_args()
    assert not args.args_file or json.loads(args.args_file.read_text())=={}
    base=Path.cwd()
    saved=base/'a5-clos-result.json'
    if saved.is_file():
        print(saved.read_text());return 0
    context=json.loads((base/'arcvexa-a5-deploy-context.json').read_text())
    code=r'''import hashlib,json,pathlib,re,subprocess
root=pathlib.Path('/home/c00996840/ai/ArcVexa');exp=root/'run/experiments/a5-ep16-clos-20261207'
result={}
for name in ['clos-result.json','rootinfo-operation.json']:
 p=exp/name
 if p.is_file():result[name]=json.loads(p.read_text())
f=pathlib.Path('/etc/hccl_rootinfo.json')
result['current_rootinfo']=dict(exists=f.is_file(),sha256=hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None)
raw=sorted(exp.glob('without-rootinfo-*/raw.log'))
result['case_logs']=[dict(case=p.parent.name,bytes=p.stat().st_size,first_errors=[line[:500] for line in p.read_text(errors='replace').splitlines() if re.search(r'\[ERROR\]|\bfailed\b|Error:',line,re.I)][:6]) for p in raw]
print(json.dumps(result))
'''
    def inspect(host):
        p=subprocess.run([context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                          '-o','ConnectTimeout=10','root@'+host,'python3 -'],input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=40)
        assert p.returncode==0,'saved_state_query_failed'
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:report=list(pool.map(inspect,context['hosts']))
    print(json.dumps(dict(read_only=True,hosts=report)))
    return 0

if __name__=='__main__':raise SystemExit(main())
