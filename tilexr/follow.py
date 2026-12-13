"""Follow or recover an existing campaign with the same saved endpoint binding."""
import json
from pathlib import Path
import sys

from build import SESSION
from connection import connect, execute
from phase import WATCH

CHECK = r'''import json, sys
from pathlib import Path
from checkpoint import recover
base=Path.cwd()
batch=base/"results/batches-50"/("batch-%03d"%int(sys.argv[1]))
suite=sys.argv[2]
cases=json.loads((batch/"cases.json").read_text())
ids=[row["id"] for row in cases if row["suite"]==suite]
hits=recover(base,batch,suite,ids)
state=json.loads((base/"results/scheduler.json").read_text())
all_checked=set(state["passed"])
for marker in (base/"results/batches-50").glob("batch-*/checkpoints/*/recovery.json"):
    meta=json.loads(marker.read_text())
    if meta["revision"]==sys.argv[3]: all_checked.add(meta["case"])
print("T7 "+json.dumps({"suite":suite,"checked_total":len(all_checked),"recovered_in_suite":len(hits),
    "unverified_in_suite":[cid for cid in ids if cid not in all_checked],
    "cooldown_until":state["next_check"]}))'''


def main():
    args=json.loads(Path(sys.argv[sys.argv.index("--args-file")+1]).read_text(encoding="utf-8"))
    endpoint=Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    binding=json.loads(endpoint.read_text(encoding="utf-8"))
    info=json.loads((SESSION/"build.json").read_text())
    base=info["base"]
    with connect(binding) as jump:
        if args.get("suite"):
            if args["suite"] not in {"T1","T2","T3","T4","T5","T6","T7a","T7b","T8","T9"}:
                raise ValueError("unknown suite")
            rows=execute(jump,binding["nodes"][0],["bash","-c",'cd "$1" && shift && exec python3 -B - "$@"',
                "tilexr",base,str(int(args["batch"])),args["suite"],info["revision"]],data=CHECK.encode(),timeout=180)
        else:
            sec=max(0,min(1200,int(args["seconds"])))
            rows=execute(jump,binding["nodes"][0],["python3","-B","-c",WATCH,base,str(int(args["cursor"])),str(sec)],timeout=sec+35)
        if len(rows)!=1: raise RuntimeError("missing progress record")
        data=json.loads(rows[0])
        for ev in data.get("events",[]):
            if ev["event"] in {"case_pass","case_measured"}:
                ev.pop("path",None)
                ev.pop("unix",None)
        print(json.dumps(data,separators=(",",":")))


if __name__=="__main__":
    main()
