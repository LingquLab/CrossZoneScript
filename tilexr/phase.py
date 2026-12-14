"""Execute a benchmark phase in the foreground, or wait for its next journal event."""
import json
from pathlib import Path
import sys

from build import HERE, REV, SESSION
from connection import connect, execute, inputs

WATCH = r"""
import json, sys, time
from pathlib import Path
root = Path(sys.argv[1]) / "results"
cursor = int(sys.argv[2])
until = time.monotonic() + int(sys.argv[3])
types = {"case_measured","case_pass","killed","batch_fail","phase_complete","interrupted","phase_fail"}
while True:
    lines = (root/"events.jsonl").read_text().splitlines() if (root/"events.jsonl").exists() else []
    events = []
    for index in range(cursor, len(lines)):
        try: row=json.loads(lines[index])
        except ValueError: break
        cursor=index+1
        if row["event"] in types:
            events.append(row)
        if len(events) >= 24: break
    if events or time.monotonic() >= until:
        last = json.loads(lines[cursor-1]) if cursor else {}
        print("T7 "+json.dumps({"cursor":cursor,"events":events,"last":last.get("event"),"batch":last.get("batch")}),flush=True)
        break
    time.sleep(2)
"""


def main(retest_case=None, msprof=False, pipeline=False):
    args, nodes = inputs()
    info = json.loads((SESSION/"build.json").read_text())
    if info["revision"] != REV or info["shared_nodes"] != 8:
        raise RuntimeError("missing the shared, verified EP64 build")
    base = info["base"]
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        if args["mode"] == "watch":
            seconds = max(0, min(1200, int(args.get("seconds",240))))
            rows = execute(jump,nodes[0],["python3","-c",WATCH,base,str(int(args.get("cursor",0))),str(seconds)],timeout=seconds+30)
        else:
            campaign = args["mode"] == "campaign50"
            suites = [] if campaign else args["suites"]
            if not campaign and (not suites or not set(suites) <= {"T1","T2","T3","T7a"}):
                raise ValueError("expected a local suite")
            files = ["local_run.py","matrix.py","occupancy.py"]
            if campaign:
                files.extend(["checkpoint.py","cluster_recovery.py","selected.py","campaign.py","batch50.py","mpi_rank.py"])
            scripts = base
            if msprof:
                if not campaign:
                    raise ValueError("msprof requires the EP64 campaign endpoint binding")
                scripts = base + "/results/msprof-01/controller"
                execute(jump, nodes[0], ["mkdir", "-p", scripts])
                files.remove("mpi_rank.py")
                files.append("campaign_report.py")
                if pipeline:
                    files.insert(0,"msprof_pipeline.py")
                    files.insert(0,"batch_devices.py")
            for name in files:
                execute(jump,nodes[0],["bash","-c",'set -e; cd "$1"; tmp=$(mktemp .install.XXXXXXXX); cat > "$tmp"; mv "$tmp" "$2"',"tilexr",scripts,name],data=(HERE/name).read_bytes())
            runner = r'''set -eo pipefail
cd "$1"
shift
source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 || test -n "$ASCEND_HOME_PATH"
export TILEXR_UDMA_ATTACH_EXISTING_RA=1 TILEXR_CLOCK_TRANSPORT=mte TMPDIR="$PWD/tmp" PYTHONDONTWRITEBYTECODE=1
export PATH="/usr/local/mpi/bin:$PATH" LD_LIBRARY_PATH="/usr/local/mpi/lib:$LD_LIBRARY_PATH"
if [[ ${TILEXR_CAMPAIGN_TIMING:-} != msprof ]]; then chmod 700 mpi_rank.py; fi
exec python3 -u "$@"'''
            script = "campaign.py" if campaign else "local_run.py"
            if pipeline:
                script = "msprof_pipeline.py"
            selection = ["--retest-case", retest_case] if campaign and retest_case else suites
            budget = 7 * 86400 if msprof else 85400
            env = ["env","TILEXR_CAMPAIGN_TIMING=msprof"] if msprof else []
            rows = execute(jump,nodes[0],["timeout",str(budget),*env,"bash","-c",runner,"tilexr",base,scripts+"/"+script,*selection], timeout=budget+100)
        if not rows:
            raise RuntimeError("no benchmark status returned")
        print(rows[-1])


if __name__ == "__main__":
    try: main()
    except Exception as error: sys.exit(str(error)[:1400])
