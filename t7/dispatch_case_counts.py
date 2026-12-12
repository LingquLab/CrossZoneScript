"""Summarize cluster-wide pass markers and first incomplete case for each batch."""
from concurrent.futures import ThreadPoolExecutor
import json
from connection import inputs, connect, execute
from dispatch_run import ROOT

NODE=r"""
import json,re,sys
from pathlib import Path
root=Path(sys.argv[1])
idx=int(sys.argv[2])
res={}
for phase in (root/'results').glob('*'):
    for b in (phase/'batches').glob('*'):
        manifest=b/'cases.tsv'
        if not manifest.is_file(): continue
        names=[l.split('\t')[0] for l in manifest.read_text().splitlines()]
        shared=set(names)
        errors=[]
        seen=0
        for rank in range(8*idx,8*idx+8):
            f=b/f'rank{rank}.log'
            if not f.exists():
                shared.clear()
                continue
            seen+=1
            lines=f.read_text(errors='replace').splitlines()
            passed=set(re.findall(r'^URMA_CASE_PASS key=(\S+) rank='+str(rank)+r' warmup=5 samples=5$', '\n'.join(lines),re.M))
            shared &= passed
            if idx==5 and rank==46 or idx==0 and rank==0:
                errors += [s[:200] for s in lines if re.search(r'(Error|ERROR|failed|Exception|exceeded|失败|超时|校验错误)',s,re.I)][-4:]
        res[phase.name+'/'+b.name]=dict(names=names,passed=sorted(shared),logs=seen,errors=errors)
active=0
for p in Path('/proc').glob('[0-9]*'):
    try:
        active+= ((p/'exe').resolve(strict=True)==root/'build/urma_sgl/urma_bench')
    except OSError:
        pass
print('T7 '+json.dumps({'batches':res,'workers':active}))
"""
def main():
    args,nodes=inputs()
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        def get(i):
            return json.loads(execute(jump,nodes[i],["python3","-",ROOT,str(i)],data=NODE.encode(),timeout=60)[-1])
        with ThreadPoolExecutor(max_workers=3) as pool:
            reports=list(pool.map(get,range(8)))
        results={}
        for key,leader in reports[0]["batches"].items():
            names=leader["names"]
            common=set(names)
            errors=[]
            for r in reports:
                item=r["batches"].get(key,{})
                if item and item["names"]!=names:
                    raise RuntimeError("Manifest differs across nodes")
                common.intersection_update(item.get("passed",[]))
                errors.extend(item.get("errors",[]))
            missing=[n for n in names if n not in common]
            results[key]={"manifest_cases":len(names),"confirmed_all_rank_markers":len(common),
                          "first_without_all_markers":missing[:1],"rank0_rank46_diagnostics":errors[:8]}
        with jump.open_sftp() as f, f.open(ROOT+"/status.json","rb") as fh:
            state=json.load(fh)
        print(json.dumps({"state":state,"workers":[r["workers"] for r in reports],"batches":results}))
if __name__=="__main__":
    main()
