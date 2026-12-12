"""Report the first verified rank activity from the existing dispatch run."""
import json
import time
from connection import connect, inputs, execute
from dispatch_run import ROOT
from dispatch_evidence import NODE

def main():
    args,nodes=inputs()
    with connect(args) as jump, jump.open_sftp() as sftp:
        jump.get_transport().set_keepalive(30)
        deadline=time.monotonic()+12*3600+300
        while time.monotonic()<deadline:
            with sftp.open(ROOT+"/status.json","rb") as stream:
                state=json.load(stream)
            if state["state"] in ("failed","passed"):
                print(json.dumps(state))
                return
            if state["state"]=="running":
                report=json.loads(execute(jump,nodes[0],["python3","-",ROOT],data=NODE.encode(),timeout=30)[-1])
                if report["active_workers"] or report["phases"]:
                    print(json.dumps({"controller":state,"leader_workers":report["active_workers"],"leader_phases":report["phases"]}))
                    return
            time.sleep(15)
        print(json.dumps({"controller":state,"watch":"window ended"}))

if __name__=="__main__":
    main()
