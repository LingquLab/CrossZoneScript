"""Read the candidate's build, idle gate, phase receipts, and leader progress."""
import json
import sys

from connection import connect, execute, inputs
from dispatch_fixed_nightly import OUT, PHASES, REV
from dispatch_run import ROOT


PROBE = r"""
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
candidate = sys.argv[2]
build = root / (candidate.removesuffix("-resume1") + "-build")
work = root / candidate
report = {"build_started":build.is_dir(), "host_linked":(build/"build/urma_bench").is_file(),
          "bundle_ready":(build/"payload.tgz").is_file(), "leader_staged":(work/"candidate.py").is_file(), "phases":{}}
for phase in sys.argv[3:]:
    launcher = work/"launcher"/phase
    if not launcher.is_dir():
        continue
    folder = work/"results"/phase
    receipt = launcher/"exit"
    rank0 = list(folder.glob("batches/*/rank0.log"))
    report["phases"][phase] = {"exit":receipt.read_text().strip() if receipt.is_file() else None,
          "leader_rank0_passes":sum(sum(line.startswith("URMA_CASE_PASS ") for line in p.read_text(errors="replace").splitlines()) for p in rank0),
          "leader_result_files":sum(1 for p in folder.glob("*/result.json"))}
print("T7 " + json.dumps(report))
"""


def main():
    args,nodes = inputs()
    output = OUT+"-resume1" if args.get("resume_run") else OUT
    names = [p for p,_ in PHASES]
    with connect(args) as client:
        leaders = execute(client,nodes[0],["python3","-B","-",ROOT,output,*names],data=PROBE.encode(),timeout=40)
        report = {"revision":REV,"leader":json.loads(leaders[-1])}
        with client.open_sftp() as sftp:
            try:
                with sftp.open(ROOT+"/"+output+"-state.json","rb") as fp:
                    state = json.load(fp)
                if "retained" in state:
                    report["retained"] = state["retained"]
                report["verified_phases"] = {p:{"nodes":len(rows),"minimum_cases":min(n["cases"] for n in rows),
                    "exits":[n.get("exit",n.get("code")) for n in rows]} for p,rows in state.items() if p in names}
            except FileNotFoundError:
                report["verified_phases"] = {}
            try:
                with sftp.open(ROOT+"/occupancy.jsonl","rb") as fp:
                    fp.seek(max(0,fp.stat().st_size-8192))
                    lines = fp.read().decode(errors="replace").splitlines()
                for line in reversed(lines):
                    if output in line and line.startswith("{"):
                        record = json.loads(line)
                        report["latest_idle_check"] = {"phase":record["phase"],"states":record["states"]}
                        break
            except FileNotFoundError:
                pass
    print(json.dumps(report))


if __name__ == "__main__":
    main()
