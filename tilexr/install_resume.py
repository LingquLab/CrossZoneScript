"""Install the case selector and materialize T1 checkpoints without starting a device job."""
import json
from build import HERE, SESSION
from connection import connect, execute, inputs

WORK = r'''from pathlib import Path
import json, sys
from checkpoint import recover
root=Path.cwd()
batch=root/"results/batches-50/batch-001"
attempt=batch/"T1-attempt-001"
ids=json.loads((attempt/"selection.json").read_text())
hits=recover(root,batch,"T1",ids)
if len(hits)!=10: raise ValueError("expected ten independently checked T1 checkpoints, found "+str(len(hits)))
for cid,p in hits.items():
    if len((p/"raw_rounds.csv").read_text().splitlines())!=161: raise ValueError("unexpected raw round count "+cid)
print("T7 "+json.dumps({"persisted":sorted(hits),"remaining_T1":[cid for cid in ids if cid not in hits],"cooldown_until":json.loads((root/"results/scheduler.json").read_text())["next_check"]}))'''


def main():
    args,nodes=inputs()
    base=json.loads((SESSION/"build.json").read_text())["base"]
    with connect(args) as jump:
        for name in ("checkpoint.py","cluster_recovery.py","selected.py"):
            execute(jump,nodes[0],["bash","-c",'set -e; cd "$1"; cat > "$2.resume-new"; mv "$2.resume-new" "$2"',"tilexr",base,name],data=(HERE/name).read_bytes())
        rows=execute(jump,nodes[0],["bash","-c",'cd "$1" && exec python3 -B -',"tilexr",base],data=WORK.encode(),timeout=90)
        if len(rows)!=1: raise RuntimeError("checkpoint installation did not return its verification")
        print(rows[0])


if __name__=="__main__":
    main()
