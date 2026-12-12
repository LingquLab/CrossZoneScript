"""Run the verified EP64 job via the green jump host and keep detailed evidence there."""
from pathlib import Path
import shlex
import sys
from connection import connect, inputs

ROOT = "/var/tmp/tilexr-t7-run-9e2917e9-074f32cdf9-mte10s"
FILES = ("run_jump.py", "t7_launch.py", "bundle.py", "prepare_node.sh")


def main():
    args, nodes = inputs()
    return launch(args, nodes)


def launch(args, nodes):
    with connect(args) as jump:
        jump.get_transport().set_keepalive(25)
        with jump.open_sftp() as sftp:
            # Exclusive creation avoids staging over a live run or an existing result.
            sftp.mkdir(ROOT, mode=0o700)
            for name in FILES:
                local = Path(__file__).with_name(name)
                with sftp.open(ROOT+"/"+name,"wb") as dst:
                    dst.write(local.read_bytes().replace(b"\r\n",b"\n"))
            sftp.chmod(ROOT+"/t7_launch.py",0o750)
            with sftp.open(ROOT+"/hosts","wb") as dst:
                dst.write("".join(f"{node} slots=8\n" for node in nodes).encode())
        command = 'cd "$1" && umask 077 && exec timeout 55800 python3 -u run_jump.py > controller.log 2>&1'
        _stdin, stdout, _stderr = jump.exec_command(shlex.join(["bash","-c",command,"t7",ROOT]),timeout=56400)
        status = stdout.channel.recv_exit_status()
        with jump.open_sftp() as sftp:
            if status:
                with sftp.open(ROOT+"/controller.log","rb") as log:
                    tail=log.readlines()[-2:]
                # The terminal diagnostic is task-local; keep full tracebacks on the jump host.
                print(f"T7 controller exit {status}; logs {ROOT}/controller.log",file=sys.stderr,flush=True)
                for line in tail:
                    if isinstance(line,bytes):
                        line=line.decode("utf-8","replace")
                    if line.startswith(("RuntimeError:", "FileNotFoundError:", "ValueError:", "ImportError:", "ModuleNotFoundError:")):
                        print(line.strip()[:450],file=sys.stderr)
                from connection import execute
                from failure_evidence import READER
                import json
                for node in (nodes[0],nodes[-1]):
                    try:
                        rows=execute(jump,node,["python3","-",ROOT,"node"],data=READER.encode(),timeout=20)
                        stages=json.loads(rows[-1])
                        for name,stage in stages.items():
                            if "rank_errors" in stage:
                                print(node,name,"records",stage["record_files"],"clock_files",stage["clock_files"],
                                      " ".join(stage["rank_errors"])[:700],file=sys.stderr)
                                if stage.get("drift"):
                                    print(node,"clock",json.dumps(stage["drift"]),file=sys.stderr)
                    except (OSError,RuntimeError,ValueError):
                        print(node,"diagnostic unavailable",file=sys.stderr)
                return status
            with sftp.open(ROOT+"/bench-summary.json","rb") as stream:
                print(stream.read(16384).decode())
    return 0


if __name__=="__main__":
    try:
        code=main()
    except Exception as error:
        print(f"T7 bridge run failed ({type(error).__name__}); inspect {ROOT} before retrying.")
        code=1
    sys.exit(code)
