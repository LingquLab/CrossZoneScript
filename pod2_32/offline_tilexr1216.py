"""把诊断夹具放到节点65，单卡验证后仅返回计数与判据结果。"""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base, OPTS
from tilexr_reduce1216 import OUTPUT


def main():
    names=('node_sentinel_offline.py','sentinel_reduce_offline.asc','sentinel_reduce_offline_host.cpp')
    files={name:Path(__file__).with_name(name).read_text(encoding='utf-8') for name in names}
    compile(files['node_sentinel_offline.py'],'node_sentinel_offline.py','exec')
    node='import pathlib,subprocess as sp,sys\nroot=pathlib.Path("/home/cyj/combine32-compare/tilexr1216/offline-v3")\nroot.mkdir(parents=True,exist_ok=True)\n'
    node+='files='+repr(files)+'\nfor name,text in files.items():(root/name).write_text(text)\n'
    node+='raise SystemExit(sp.run([sys.executable,str(root/"node_sentinel_offline.py")],timeout=700).returncode)\n'
    program='import subprocess as sp,sys\nopts='+repr(OPTS)+'\nsource='+repr(node)+'\n'
    program+='result=sp.run(["ssh",*opts,"root@7.248.102.65",\'python3 -c "import sys;exec(sys.stdin.read())"\'],input=source,capture_output=True,text=True,timeout=730)\n'
    program+='sys.stdout.write(result.stdout)\nif result.returncode:sys.stderr.write("OFFLINE_NODE_FAILED\\n")\nraise SystemExit(result.returncode)\n'
    compile(program,'<offline-relay>','exec')
    result=sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input=program,
        capture_output=True,text=True,timeout=760)
    (OUTPUT/'offline-relay-v3.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:print(json.dumps(row,separators=(',',':')),flush=True)
    if result.returncode:
        print('OFFLINE_VALIDATION_FAILED',json.dumps(rows[-1] if rows else {})[:2500],file=sys.stderr)
    return result.returncode


if __name__=='__main__':
    raise SystemExit(main())
