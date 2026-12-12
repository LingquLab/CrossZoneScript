"""Assemble the compiled runtime and matching Python launcher on the leader."""
import hashlib
from pathlib import Path
import sys
import tarfile

commit = "074f32cdf932b336bfe7b3f47dc0f771d5d63f90"
base = Path("/var/tmp/tilexr-t7-host-9e2917e9-"+commit[:10])
build = base/"build"
exe = build/"src/moonep/combine_ht/tilexr_combine_ht_test"
if (base/"build.ok").read_text().split() != [commit, "deepep_test"]:
    sys.exit("Expected the verified container build")
if hashlib.sha256(exe.read_bytes()).hexdigest() != "c3c4999f6ace65cc8083b72879454e548aae58209a1e1442c68bc056dee3b6d2":
    sys.exit("The compiled binary differs from the verified build")
if not exe.is_file() or "TILEXR_ENABLE_PROFILING:BOOL=ON" not in (build/"CMakeCache.txt").read_text():
    sys.exit("The profiling build is unavailable.")
out = base/"t7-runtime.tar.gz"
files = {exe: "runtime/bin/"+exe.name,exe.with_name("tilexr_combine_ht_acl.json"):"runtime/bin/tilexr_combine_ht_acl.json"}
for p in build.rglob("*.so*"):
    if p.is_file() and p.name.startswith(("libtile","libTile")):
        files[p]="runtime/lib/"+p.name
for p in build.glob("**/tilexr/kernels/*.o"):
    files[p]="runtime/lib/tilexr/kernels/"+p.name
for rel in ("tests/moonep_combine_ht","tools/profiling/python"):
    files[base/"src"/rel]="src/"+rel
if len(set(files.values())) != len(files):
    raise RuntimeError("Duplicate runtime paths")
if not any("pipeline_kernel.o" in name for name in files.values()):
    raise RuntimeError("Missing HT pipeline kernel")
with tarfile.open(out,"w:gz",compresslevel=1,dereference=True) as tar:
    for p,name in files.items():
        tar.add(p, arcname=name)
print(hashlib.sha256(out.read_bytes()).hexdigest())
