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
output,phase_name=sys.argv[3:5]
res={}
for phase in (root/output).glob(phase_name):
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
            if rank==0 and output=='results-complete':
                sys.path.insert(0,str(root/'src/tools/urma_coalesce_bench'))
                import run as bench
                from run_dispatch_nightly import build_matrix
                cases={c.name:c for c in build_matrix(phase_name)}
                blocks={}
                current=None
                for line in lines:
                    if line.startswith('URMA_CASE_BEGIN '):
                        current=blocks.setdefault(line.split(' ',1)[1],[])
                    if current is not None:
                        current.append(line)
                for name in tuple(passed):
                    try:
                        bench.read_result(None,64,cases[name],lines=blocks[name])
                    except (KeyError,ValueError,TypeError,IndexError):
                        passed.remove(name)
            shared &= passed
            if len(errors)<2:
                errors += [s[:200] for s in lines if 'failed=0' not in s and re.search(r'(Error|failed|Exception|exceeded|killed|失败|超时|校验错误)',s,re.I)][-2:]
        res[phase.name+'/'+b.name]=dict(names=names,passed=sorted(shared),logs=seen,errors=errors)
active=0
launchers=0
for p in Path('/proc').glob('[0-9]*'):
    try:
        active+= ((p/'exe').resolve(strict=True)==root/'build/urma_sgl/urma_bench')
        if (p/'cwd').resolve(strict=True)==root and any(arg.endswith(b'/run_dispatch_nightly.py') for arg in (p/'cmdline').read_bytes().split(b'\0')):
            launchers+=1
    except OSError:
        pass
receipt={}
if output in ('results-final','results-complete'):
    folder=root/output/'launcher'/phase_name
    exit_file=folder/'exit'
    receipt['exit']=exit_file.read_text().strip() if exit_file.exists() else None
    if exit_file.exists() and (folder/'pid').exists():
        receipt['exit_unix']=int(exit_file.stat().st_mtime)
        receipt['launcher_elapsed_seconds']=round(exit_file.stat().st_mtime-(folder/'pid').stat().st_mtime,1)
    logfile=folder/'console.log'
    if logfile.is_file():
        with logfile.open('rb') as stream:
            stream.seek(max(0,logfile.stat().st_size-3000))
            lines=stream.read().decode(errors='replace').splitlines()
        last=lines[-1] if lines else ''
        if last.startswith('{'):
            try:
                row=json.loads(last)
                receipt['last_case']={k:row[k] for k in ('name','passed','error') if k in row}
            except ValueError:
                pass
        receipt['termination']=[s[:180] for s in lines if re.search(r'terminated|SIGTERM|job cancel|preempt|time limit|killed',s,re.I)][-2:]
print('T7 '+json.dumps({'batches':res,'workers':active,'launchers':launchers,'receipt':receipt}))
"""
def main():
    args,nodes=inputs()
    output=args.get("output","results")
    phase_name=args.get("phase","ratio_bs32_128")
    if output not in ("results","results-resume","results-final","results-complete") or phase_name not in ("ratio_bs32_128","pure_bs256_1024","mem_split"):
        raise ValueError("Unexpected dispatch phase or output")
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        def get(i):
            return json.loads(execute(jump,nodes[i],["python3","-",ROOT,str(i),output,phase_name],data=NODE.encode(),timeout=60)[-1])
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
                          "first_without_all_markers":missing[:1],"rank_errors":list(dict.fromkeys(errors))[:4]}
        terminals=[]
        with jump.open_sftp() as f:
            with f.open(ROOT+"/status.json","rb") as fh:
                state=json.load(fh)
            for i in range(8):
                if output in ("results-final","results-complete"):
                    terminals.append(reports[i]["receipt"])
                    continue
                logfile=(output+"-" if output=="results-resume" else "")+phase_name+"-node%d.log"%i
                with f.open(ROOT+"/"+logfile,"rb") as fh:
                    fh.seek(max(0,fh.stat().st_size-2800))
                    lines=fh.read().decode(errors="replace").splitlines()
                last=lines[-1] if lines else ""
                if last.startswith("{"):
                    try:
                        rec=json.loads(last)
                        last={k:rec[k] for k in ("name","passed","error") if k in rec}
                    except ValueError:
                        last="partial result row"
                else:
                    last=last[:200]
                terminals.append(last)
        print(json.dumps({"state":state,"workers":[r["workers"] for r in reports],
                          "launchers":[r["launchers"] for r in reports],"node_log_ends":terminals,"batches":results}))
if __name__=="__main__":
    main()
