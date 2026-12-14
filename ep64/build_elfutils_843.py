"""Continue the existing build with the container's elfutils development headers."""
import json
from pathlib import Path
import shlex
import subprocess
from prepare_843 import ROOT, REV, SSH

REMOTE = "/home/codex-megamoe-ep64-843-20261214"
CODE = r'''
import hashlib,json,os,shutil,subprocess
from pathlib import Path
r=Path(REMOTE);source=r/'source';prefix=r/'gcc14';sdk=Path('/usr/local/Ascend/cann-9.3.0')
assert json.loads((r/'owner.json').read_text())['revision']==REV
assert source.is_dir() and (prefix/'conda-meta/history').is_file()
assert not (r/'build-result.json').exists(),'Build already complete; inspect result'
prior=json.loads((r/'build-started.json').read_text())
cmd=Path('/proc')/str(prior['pid'])/'cmdline'
assert not (cmd.is_file() and str(r).encode() in cmd.read_bytes()),'Prior build still running'
for p in Path('/proc').glob('[0-9]*/cwd'):
 try:
  if p.resolve()==source and p.parent.joinpath('comm').read_text().strip() in ('ninja','cc1plus','g++','python3'):
   raise AssertionError('Existing build process in candidate source directory')
 except (FileNotFoundError,PermissionError):pass
receipt=r/'build-elfutils-started.json'
with receipt.open('x') as out:json.dump(dict(pid=os.getpid(),revision=REV),out)
host=Path('/usr/include');assert (host/'elfutils/libdwfl.h').is_file()
includes=r/'host-includes-elfutils';includes.mkdir(exist_ok=False)
shutil.copytree(host/'elfutils',includes/'elfutils')
for name in ('libelf.h','gelf.h','dwarf.h','nlist.h'):
 if (host/name).is_file():shutil.copy2(host/name,includes/name)
cxxs=list((prefix/'bin').glob('*-g++'));assert len(cxxs)==1
cxx=cxxs[0];cc=cxx.with_name(cxx.name[:-3]+'gcc')
tmp=r/'tmp';tmp.mkdir(exist_ok=True)
env=dict(os.environ,TMPDIR=str(tmp),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',
         CXX=str(cxx),CC=str(cc),CPLUS_INCLUDE_PATH=str(includes),MAX_JOBS='2',DG_USE_LOCAL_VERSION='0',
         PATH=str(prefix/'bin')+':'+os.environ['PATH'],
         LD_LIBRARY_PATH=str(prefix/'lib')+':'+str(sdk/'lib64')+':'+os.environ.get('LD_LIBRARY_PATH',''))
def run(argv,name,timeout,cwd=None):
 with (r/(name+'.log')).open('wb') as out:
  p=subprocess.run([str(x) for x in argv],stdout=out,stderr=subprocess.STDOUT,timeout=timeout,env=env,cwd=cwd)
 assert p.returncode==0,'Failed '+name+'; inspect saved log'
probe=r/'elfutils-probe.cpp';probe.write_text('#include <elfutils/libdwfl.h>\nint main(){return 0;}\n')
run([cxx,'-std=c++20','-fsyntax-only',probe],'compile-elfutils',30)
run(['/usr/local/python3.12.13/bin/python3','setup.py','build_ext','--inplace'],'build-extension-elfutils',600,source)
extensions=list((source/'deep_gemm').glob('_C*.so'));assert len(extensions)==1
run(['/usr/local/python3.12.13/bin/python3','-c','import deep_gemm; print(deep_gemm._C.__file__)'],'import-extension-elfutils',60,source)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
headers={str(p.relative_to(source)):digest(p) for p in (source/'deep_gemm/include').rglob('*.hpp')}
expected=json.loads((r/'offline/toolchain-manifest.json').read_text())
version=subprocess.run([str(cxx),'--version'],capture_output=True,text=True,timeout=10,env=env).stdout.splitlines()[0]
result=dict(status='PASS',revision=REV,host='ep64-57',container='deepep_test',root=str(r),compiler=str(cxx),compiler_version=version,
 extension=str(extensions[0]),extension_sha256=digest(extensions[0]),source_archive_sha256=expected['source_sha256'],
 headers=headers,host_include_path=str(includes),format_compile_and_run=True,elfutils_header_compile=True,npu_workload_started=False)
(r/'build-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''
code = "REMOTE=" + repr(REMOTE) + "\nREV=" + repr(REV) + "\n" + CODE
command = "docker exec deepep_test python3 -c " + shlex.quote(code)
p = subprocess.run([SSH, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                    "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=6", "ep64-57", command],
                   capture_output=True, timeout=760)
(ROOT / "build57-elfutils.stdout").write_bytes(p.stdout)
(ROOT / "build57-elfutils.stderr").write_bytes(p.stderr)
assert p.returncode == 0, "Elfutils build continuation failed; inspect saved phase logs"
lines = [line for line in p.stdout.decode("utf-8", errors="replace").splitlines() if line.startswith("{")]
assert lines
result = json.loads(lines[-1])
expected = json.loads((ROOT / "candidate-manifest.json").read_text())
assert result["revision"] == expected["revision"] == REV
assert result["headers"] == expected["headers"], "Candidate header identity mismatch"
(ROOT / "container-build-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps({key: value for key, value in result.items() if key != "headers"}))
