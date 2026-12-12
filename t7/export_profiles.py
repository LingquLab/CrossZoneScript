"""Export both verified selected-round profiles on the green jump host."""
from pathlib import Path
import json
import shlex
import time
from connection import connect, inputs
from profile_run import ROOT

if __name__=="__main__":
    args,_=inputs()
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        with jump.open_sftp() as sftp:
            deadline=time.monotonic()+1800
            while True:
                try:
                    with sftp.open(ROOT+"/bench-summary.json","rb") as f: bench=json.loads(f.read())
                    break
                except (FileNotFoundError,json.JSONDecodeError):
                    with sftp.open(ROOT+"/controller.log","rb") as f:
                        if b"Traceback (most recent call last)" in f.read(4096):
                            raise RuntimeError("T7 controller exited before both captures were verified")
                    if time.monotonic()>=deadline: raise TimeoutError("Waiting for completed T7 captures")
                    time.sleep(10)
            if len(bench["cases"])!=2 or any(v["profile_ranks"]!=64 for v in bench["cases"].values()):
                raise RuntimeError("Both completed T7 runs are required for trace export")
        stdin,stdout,stderr=jump.exec_command(shlex.join(["python3","-",ROOT]),timeout=3600)
        stdin.write(Path(__file__).with_name("aligned_trace.py").read_text())
        stdin.channel.shutdown_write()
        report=stdout.read().decode()
        if stdout.channel.recv_exit_status():
            tail=stderr.read().decode(errors="replace").splitlines()[-1:]
            raise RuntimeError("T7 trace export failed: "+" ".join(tail)[:250])
        print(json.dumps(json.loads(report),separators=(",",":")))
