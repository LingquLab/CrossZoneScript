"""Read only the current dispatch controller and its node-local outputs."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from connection import connect, execute, inputs
from dispatch_run import ROOT

NODE = r"""
from pathlib import Path
import json,re,sys
root=Path(sys.argv[1])
report={"directory":root.is_dir()}
for name in ("runtime.tar.gz","artifacts.sha256","build/urma_sgl/urma_bench","runtime-deps.log"):
    p=root/name
    report[name]=p.stat().st_size if p.is_file() else None
deps=root/"runtime-deps.log"
if deps.is_file():
    report["libraries"]=[s.strip()[:200] for s in deps.read_text().splitlines() if "not found" in s or "libtile" in s][:8]
report["active_workers"]=0
for proc in Path("/proc").glob("[0-9]*"):
    try:
        if (proc/"exe").resolve(strict=True)==root/"build/urma_sgl/urma_bench":
            report["active_workers"]+=1
    except OSError:
        continue
report["phases"]={}
output=next((root/name for name in ("results-final","results-resume","results") if (root/name).is_dir()),root/"results")
report["output"]=output.name
for phase in output.glob("*"):
    if phase.name not in ("ratio_bs32_128","pure_bs256_1024","mem_split"):
        continue
    logs=list(phase.glob("batches/*/rank*.log"))
    successes=list(phase.glob("*/result.json"))
    report["phases"][phase.name]={"rank_logs":len(logs),"result_files":len(successes)}
    if logs:
        recent=max(logs,key=lambda p:p.stat().st_mtime)
        lines=recent.read_text(errors="replace").splitlines()
        diag=[l[:220] for l in lines if re.search(r'failed|failure|returned -|not found|error|exception|超时',l,re.I)]
        report["phases"][phase.name].update(pass_markers=sum(l.startswith("URMA_CASE_PASS") for l in lines),diagnostic=diag[-2:])
print("T7 "+json.dumps(report))
"""

def main():
    args,nodes=inputs()
    with connect(args) as jump, jump.open_sftp() as sftp:
        def read(name, limit):
            try:
                with sftp.open(ROOT+"/"+name, "rb") as f:
                    f.seek(max(0, f.stat().st_size-limit))
                    return f.read().decode(errors="replace")
            except FileNotFoundError:
                return ""
        status=read("status.json",5000)
        tail=read("controller.log",5000)
        frames=re.findall(r'File "[^"]*/(?:dispatch_cluster|t7_launch)\.py", line (\d+), in (\w+)',tail)
        terminal=tail.splitlines()[-1:] or [""]
        last=terminal[0]
        if "CalledProcessError" in last:
            # Export just exit status and the operation, not the nested argv/script.
            diagnostic={"exception":"CalledProcessError","status":re.findall(r'exit status (\d+)',last),
                        "operations":[w for w in ("sha256sum","tar -xzf","ldd","mkdir","cat","timeout") if w in last]}
        else:
            diagnostic={"terminal":last[:260]}
        def check(node):
            try:
                return json.loads(execute(jump,node,["python3","-",ROOT],data=NODE.encode(),timeout=30)[-1])
            except Exception as exc:
                return {"probe_error":type(exc).__name__}
        with ThreadPoolExecutor(max_workers=3) as pool:
            reports=dict(zip(nodes,pool.map(check,nodes)))
        recovery=read("recovery.json",1024)
        for report in reports.values():
            if "active_workers" in report and "recovery" in args:
                for key in list(report):
                    if key not in ("active_workers","output","phases"):
                        del report[key]
        print(json.dumps({"status":json.loads(status) if status else None,"recovery":json.loads(recovery) if recovery else None,"frames":frames,"diagnostic":diagnostic,
                          "occupancy":read("occupancy.jsonl",900).splitlines()[-1:],"nodes":reports}))
if __name__=="__main__":
    main()
