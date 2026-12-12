"""Compare the running T7 occupancy probe with host npu-smi results."""
from concurrent.futures import ThreadPoolExecutor
import json
from connection import connect, execute, inputs
from profile_run import ROOT

SAMPLE = r"""
import json, os, pathlib, re, shutil, subprocess, sys, time
root=pathlib.Path(sys.argv[1])
script=root/"t7_launch.py"
def command(argv, wait):
    t=time.monotonic()
    try:
        p=subprocess.run(argv,capture_output=True,timeout=wait)
        return p.returncode,p.stdout.decode(errors="replace"),p.stderr.decode(errors="replace"),round(time.monotonic()-t,2)
    except OSError as e:
        return -int(e.errno),"","OS error",0
    except subprocess.TimeoutExpired:
        return 124,"","timeout",wait
rc,output,err,elapsed=command(["python3",str(script),"idle"],18)
probe={"exit":rc,"answer":next((s for s in output.splitlines() if s.startswith("T7_IDLE ")),"absent"),
       "elapsed":elapsed,"script_exists":script.is_file(),"error_kind":err.splitlines()[-1][:110] if err else ""}
def describe(i):
    rc,out,err,elapsed=command(["npu-smi","info","-t","proc-mem","-i",str(i)],8)
    fields=re.findall(r"(?im)^\s*([a-z][a-z0-9 ()_/-]*?)\s*:\s*([^\r\n]*)",out)
    keys=list(dict.fromkeys(k.strip() for k,_ in fields))[:18]
    ids=[v.strip()[:12] for k,v in fields if k.lower()=="npu id"]
    pids=[v.strip() for k,v in fields if k.lower()=="process id"]
    shape=["positive" if v.isdecimal() and int(v)>0 else "zero" if v=="0" else "other" for v in pids]
    msg=next((s.strip()[:100] for s in (out+"\n"+err).splitlines() if re.search(r"(?i)no (?:running )?process|not support|again|busy|error|failed|timeout|not found",s)),"")
    return dict(exit=rc,seconds=elapsed,fields=keys,npu_ids=ids,process_ids=shape,message=msg)
rc,out,err,elapsed=command(["npu-smi","info"],8)
top=[l.strip()[:140] for l in out.splitlines() if re.search(r"(?i)no (?:running )?process|process id|NPU Name",l)]
print("T7 "+json.dumps({"watch_probe":probe,"npu_smi":shutil.which("npu-smi"),"device0":describe(0),"device7":describe(7),
                         "overview":{"exit":rc,"seconds":elapsed,"process_headers_or_empty":top[:12]}}))
"""
if __name__=="__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        def probe(node):
            rows=execute(jump,node,["python3","-",ROOT],data=SAMPLE.encode(),timeout=55)
            return node,json.loads(rows[-1])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=dict(pool.map(probe,nodes))
    compact={}
    for node,sample in results.items():
        overview=sample["overview"]
        count=sum("No running processes found in NPU " in row for row in overview["process_headers_or_empty"])
        compact[node]={"watch":sample["watch_probe"],"overview_exit":overview["exit"],
                       "devices_explicitly_empty":count,"device0":sample["device0"],"device7":sample["device7"]}
    print(json.dumps(compact,separators=(",",":")))
