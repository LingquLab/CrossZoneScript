"""Start the jump-host nightly controller and return its verified terminal result."""
import json
from pathlib import Path
import shlex
import sys

from connection import connect, inputs

ROOT = "/var/tmp/tilexr-nightly-9e2917e9-8d90bdcbc22a"

def main():
    args, nodes = inputs()
    reuse = args.get("reuse_staged", False)
    resume = args.get("resume_cases", False)
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        with jump.open_sftp() as sftp:
            if reuse or resume:
                with sftp.open(ROOT + "/status.json", "rb") as stream:
                    state = json.load(stream).get("state")
                    if state != ("failed" if resume else "staging"):
                        raise RuntimeError("Unexpected nightly controller checkpoint: " + str(state))
            else:
                sftp.mkdir(ROOT, mode=0o700)
            files = ["dispatch_cluster.py", "t7_launch.py"]
            if resume:
                files += ["dispatch_recover_cases.py", "dispatch_prepare_resume.py"]
            for name in files:
                with sftp.open(ROOT + "/" + name, "wb") as dest:
                    dest.write(Path(__file__).with_name(name).read_text(encoding="utf-8").encode())
            with sftp.open(ROOT + "/hosts", "wb") as dest:
                dest.write(("\n".join(nodes) + "\n").encode())
        command = 'cd "$1" && shift && umask 077 && exec flock -n controller.lock python3 -Bu dispatch_cluster.py "$@" >>controller.log 2>&1'
        argv = ["bash", "-c", command, "nightly", ROOT] + (["--reuse-staged"] if reuse else [])
        if resume:
            argv.append("--resume-cases")
        _, out, _ = jump.exec_command(shlex.join(argv), timeout=222000)
        code = out.channel.recv_exit_status()
        with jump.open_sftp() as sftp:
            if code:
                with sftp.open(ROOT + "/controller.log", "rb") as log:
                    log.seek(max(0, log.stat().st_size - 2500))
                    lines = log.read().decode(errors="replace").splitlines()
                print("Nightly controller exit %s. Diagnostics %s/controller.log" % (code, ROOT), file=sys.stderr)
                for line in lines[-5:]:
                    if line.startswith(("RuntimeError:", "ValueError:", "TimeoutError:", "FileExistsError:")):
                        print(line[:400], file=sys.stderr)
                return 1
            with sftp.open(ROOT + "/status.json", "rb") as stream:
                report = json.load(stream)
            if report["state"] != "passed" or sum(x["passed"] for x in report["completed"].values()) != 528:
                raise RuntimeError("Incomplete nightly result in " + ROOT)
            print(json.dumps(report))
    return 0

if __name__ == "__main__":
    sys.exit(main())
