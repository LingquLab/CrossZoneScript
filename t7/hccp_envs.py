"""Check the CANN runtime and loader API needed by this benchmark on each node."""
import json
import shlex
from connection import connect, inputs

SYMBOLS = r"""
import ctypes, hashlib, json, os, re, shutil, sys
from pathlib import Path
names="RaInit RaDeinit RaGetDevEidInfoNum RaGetDevEidInfoList RaCtxInit RaCtxChanCreate RaCtxCqCreate RaCtxQpCreate RaCtxTokenIdAlloc RaCtxQpImport RaCtxQpBind RaCtxLmemRegister RaCtxRmemImport RaCtxRmemUnimport RaCtxLmemUnregister RaCtxQpUnbind RaCtxQpUnimport RaCtxTokenIdFree RaCtxQpDestroy RaCtxCqDestroy RaCtxChanDestroy RaCtxDeinit"
result={"env":sys.argv[1],"rootinfo":Path("/etc/hccl_rootinfo.json").is_file(),"rootinfo_tool":shutil.which("mindcluster-tools"),
        "cmake":shutil.which("cmake"),"compile":shutil.which("bisheng"),"missing":[]}
for so,symbols in (("libra.so",names),("libtsdclient.so","TsdProcessOpen TsdProcessClose")):
    try:
        library=ctypes.CDLL(so)
    except OSError as e:
        result["missing"].append(so)
        continue
    for key in symbols.split():
        fallback=re.sub(r"(?<!^)(?=[A-Z])","_",key).lower()
        if not(hasattr(library,key) or hasattr(library,fallback)):
            result["missing"].append(key)
    mapped=[line.split(None,5)[-1].strip() for line in Path("/proc/self/maps").read_text().splitlines() if "/"+so in line]
    if mapped and Path(mapped[0]).is_file():
        result[so]={"path":mapped[0],"sha256":hashlib.sha256(Path(mapped[0]).read_bytes()).hexdigest()[:16]}
print("T7 "+json.dumps(result))
"""

SCRIPT = r"""
set -e
declare -A checked
for f in /usr/local/Ascend/{cann,cann-*,ascend-toolkit,ascend-toolkit/*}/set_env.sh /opt/{Ascend/,}cann*/set_env.sh; do
    test -r "$f" || continue
    real=$(readlink -f "$f")
    test -z "${checked[$real]}" || continue
    checked[$real]=1
    (source "$f" >/dev/null 2>&1 || true; python3 -c __PY__ "$f")
done
""".replace("__PY__",shlex.quote(SYMBOLS))

RUN_ON_JUMP = r"""
import json, shlex, subprocess, time
from pathlib import Path
root=Path("/var/tmp/tilexr-t7-run-9e2917e9-074f32cdf9")
groups={}
for node in nodes:
    data={}
    for label,command in (("host",["bash","-s"]),("container",["docker","exec","-i","deepep_test","bash","-s"])):
        cmd=["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","UpdateHostKeys=no",
             "-o","ConnectTimeout=6","root@"+node,shlex.join(command)]
        for attempt in range(2):
            try:
                p=subprocess.run(cmd,input=script.encode(),capture_output=True,timeout=28)
                data[label]=[json.loads(s[3:]) for s in p.stdout.decode(errors="replace").splitlines() if s.startswith("T7 ")]
                if p.returncode==0 and data[label]: break
                data[label]={"probe_exit":p.returncode,"rows":data[label]}
            except subprocess.TimeoutExpired:
                data[label]={"probe_timeout":True}
            if attempt==0: time.sleep(1)
    (root/("cann-inventory-"+node+".json")).write_text(json.dumps(data,indent=2))
    groups.setdefault(json.dumps(data,sort_keys=True),[]).append(node)
print(json.dumps([{"nodes":entries,"runtimes":json.loads(key)} for key,entries in groups.items()],separators=(",",":")))
"""

if __name__=="__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        stdin,stdout,_=jump.exec_command("python3 -",timeout=1050)
        stdin.write("nodes="+repr(nodes)+"\nscript="+repr(SCRIPT)+"\n"+RUN_ON_JUMP)
        stdin.channel.shutdown_write()
        reply=json.loads(stdout.read())
        if stdout.channel.recv_exit_status() or sorted(n for item in reply for n in item["nodes"])!=sorted(nodes):
            raise RuntimeError("incomplete single-channel inventory")
        print(json.dumps(reply,separators=(",",":")))
