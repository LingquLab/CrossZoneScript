"""Observe rank zero until it records its first timing round or reports a failure."""
import json
from connection import connect, execute, inputs
from profile_run import ROOT

PROBE=r"""
import json, pathlib, re, sys, time
base=pathlib.Path(sys.argv[1])/"results"/"T7-2-dedicated-final24"/"performance"
rank=base/"rank-0"
deadline=time.monotonic()+220
while True:
    clocks=list((rank/"capture.clock/rank0").glob("clock_sync_generation*.json"))
    records=list(rank.glob("*.records"))
    log=rank/"stdout.log"
    lines=[]
    if log.is_file():
        with log.open("rb") as stream:
            stream.seek(max(0,log.stat().st_size-16384))
            lines=stream.read().decode(errors="replace").splitlines()
    errors=[s[:230] for s in lines if re.search(r"\[error\]|RaInit failed|environment check failed|^FAIL|^.*what\(\):",s,re.I)]
    if records or errors or time.monotonic()>=deadline:
        print("T7 "+json.dumps({"scope":"dedicated/performance/rank-0","rank0_log":log.is_file(),
              "node_rank_logs":len(list(base.glob("rank-*/stdout.log"))),"clock_generations":len(clocks),
              "timing_captures":len(records),"ra_attach_logged":any("attaching to existing RA" in s for s in lines),
              "errors":errors[:3]}),flush=True)
        break
    time.sleep(5)
"""
if __name__=="__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        rows=execute(jump,nodes[0],["python3","-",ROOT],data=PROBE.encode(),timeout=235)
        print(json.dumps(json.loads(rows[-1]),separators=(",",":")))
