"""Summarize only the failed EP64 run and its per-rank samples, without device calls."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from idle_ab import remote_python

INSPECT = r"""
import csv, json, math, re, sys
from collections import Counter
from pathlib import Path
node=int(sys.argv[1])
root=Path(f'/workspace/final-reduce-6989-pr19-node{node}')
run=root/'ep64-23392050c269'
p=run/'run.log'
with p.open('rb') as f:
    first=f.read(512*1024)
    if p.stat().st_size>len(first):
        f.seek(max(len(first),p.stat().st_size-2*1024*1024))
        first+=f.read(2*1024*1024)
text=first.decode(errors='replace')
cases=re.findall(r'topk=\s*\d+\s*\|\s*shared=\d+\s*\|\s*tokens=\s*(\d+).*?Combine=(\w+)',text)
waits=re.findall(r'(?:MegaMoE|POD Union)[^\r\n]{0,50}?timeout:[^\r\n]{0,130}',text)
frames=re.findall(r'File "[^"]*/(test_mega_moe.py|clock_align.py|bench.py|inference.py)", line (\d+), in (\w+)',text)
kernels=re.findall(r'(?:kernel_name|kernel name)\s*[=:]\s*([\w.]{1,150})',text,re.I)
samples={}
comparisons=[]
for case in sorted(run.glob('case*_bs*_shared1')):
    if (case/'comparison.json').is_file():
        r=json.loads((case/'comparison.json').read_text())
        comparisons.append({k:r.get(k) for k in ('tokens_per_rank','ranks','samples','output_bitwise_equal','backend','p50_us','call_p50_us')})
    for mode in ('sentinel','prefix'):
        for metric in ('call','msprof'):
            valid=[]
            for rank in range(node*8,node*8+8):
                sample=case/mode/f'rank{rank:04d}_{metric}.csv'
                if sample.is_file():
                    with sample.open() as f:
                        rows=[float(v['duration_us']) for v in csv.DictReader(f)]
                    if len(rows)==30 and all(math.isfinite(v) and v>0 for v in rows):
                        valid.append(rank)
            if valid:
                samples[f'{case.name}/{mode}/{metric}']=len(valid)
active=0
for d in Path('/proc').glob('[0-9]*'):
    try:
        if (d/'cwd').resolve()==root/'src' and b'test_mega_moe.py' in (d/'cmdline').read_bytes():
            active+=1
    except (OSError,RuntimeError):
        continue
print(json.dumps(dict(node=node,active=active,cases=cases[-6:],waits=list(dict.fromkeys(waits))[:4],
    frames=list(dict.fromkeys(frames))[-16:],kernels=list(dict.fromkeys(kernels))[:3],samples=samples,comparisons=comparisons)))
"""


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--args-file',required=True)
    cfg=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    def inspect(item):
        node,host=item
        cmd=['docker','exec','-i','deepep_test','python3','-',str(node)]
        src="import subprocess\np=subprocess.run(%r,input=%r,text=True,capture_output=True,timeout=30)\nassert p.returncode==0,p.stderr[-200:]\nprint(p.stdout)"%(cmd,INSPECT)
        return json.loads(remote_python(cfg,host,src,55))
    with ThreadPoolExecutor(8) as pool:
        result=list(pool.map(inspect,enumerate(cfg['nodes'])))
    print(json.dumps(result,separators=(',',':')))

if __name__=='__main__':
    main()
