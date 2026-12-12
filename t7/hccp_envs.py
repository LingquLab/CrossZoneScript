"""Check the CANN runtime and loader API needed by this benchmark on each node."""
from concurrent.futures import ThreadPoolExecutor
import json
import shlex
from connection import connect, execute, inputs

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
for f in /usr/local/Ascend/{cann,cann-*,ascend-toolkit,ascend-toolkit/latest}/set_env.sh /opt/{Ascend/,}cann*/set_env.sh; do
    test -r "$f" || continue
    real=$(readlink -f "$f")
    test -z "${checked[$real]}" || continue
    checked[$real]=1
    (source "$f" >/dev/null 2>&1 || true; python3 -c __PY__ "$f")
done
""".replace("__PY__",shlex.quote(SYMBOLS))

if __name__=="__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        def check(node):
            data={}
            for label,prefix in (("host",[]),("container",["docker","exec","-i","deepep_test"])):
                rows=execute(jump,node,[*prefix,"bash","-s"],data=SCRIPT.encode(),timeout=70)
                data[label]=[json.loads(s) for s in rows]
            return node,data
        with ThreadPoolExecutor(max_workers=8) as pool:
            report=dict(pool.map(check,nodes))
    groups={}
    for node,runtimes in report.items():
        groups.setdefault(json.dumps(runtimes,sort_keys=True),[]).append(node)
    print(json.dumps([{"nodes":entries,"runtimes":json.loads(key)} for key,entries in groups.items()],separators=(",",":")))
