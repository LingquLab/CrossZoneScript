"""Read host build progress and benchmark stage from the task's existing directories."""
import json
import shlex
from connection import connect, execute, inputs
from profile_run import ROOT
from profile_state import PROBE

LEADER = r"""
import json, pathlib, re
base=pathlib.Path("/var/tmp/tilexr-t7-cann92-build-9e2917e9-074f32cdf9")
log=base/"build.log"
status={"source":(base/"src/CMakeLists.txt").is_file(),
        "native_cmake":(base/"tools/cmake/bin/cmake").is_file(),
        "cmake_cache":(base/"build/CMakeCache.txt").is_file(),
        "build_ok":(base/"build.ok").is_file()}
if log.exists():
    with log.open("rb") as stream:
        stream.seek(max(log.stat().st_size-12000,0))
        lines=stream.read().decode(errors="replace").splitlines()
    status["last_build_lines"]=[s[:180] for s in lines if re.match(r"^\[\s*\d+%|^-- (?:Configuring|Generating)",s) or re.search("CMake Error|fatal error|undefined reference",s)][-3:]
if (base/"binary.sha256").exists(): status["binary_sha256"]=(base/"binary.sha256").read_text().split()[0]
print("T7 "+json.dumps(status))
"""
if __name__=="__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        leader=execute(jump,nodes[0],["python3","-"],data=LEADER.encode(),timeout=20)
        stdin,stdout,_=jump.exec_command(shlex.join(["python3","-",ROOT]),timeout=20)
        stdin.write(PROBE)
        stdin.channel.shutdown_write()
        job=json.loads(stdout.read())
        if stdout.channel.recv_exit_status() or len(leader)!=1: raise RuntimeError("host status read failed")
    print(json.dumps({"build":json.loads(leader[0]),"job":job},separators=(",",":")))
