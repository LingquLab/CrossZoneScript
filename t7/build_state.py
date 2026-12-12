import json
from pathlib import Path
from connection import inputs, connect, execute

key = "0f0d98c0fb"
root = Path.cwd()/("t7-host-source-"+key)
state = {}
for name in ("TileXR","spdlog","picojson"):
    repo=root/name
    objects=repo/"objects"
    state[name]={"git_dir":repo.is_dir(),"object_files":sum(1 for f in objects.rglob("*") if f.is_file()) if objects.is_dir() else 0}
    archive=root/(name+".tar.gz")
    state[name]["archive_bytes"]=archive.stat().st_size if archive.is_file() else 0
state["tool_packages"]={x.name:x.stat().st_size for x in root.glob("cmake*") if x.is_file()}
check=r"""
base=/var/tmp/tilexr-t7-host-9e2917e9-0f0d98c0fb
for f in src/CMakeLists.txt src/3rdparty/spdlog/include/spdlog/spdlog.h src/3rdparty/picojson/picojson.h tools/cmake/bin/cmake build.log build/CMakeCache.txt build/src/moonep/combine_ht/tilexr_combine_ht_test; do
 if test -f "$base/$f"; then printf 'T7 %s (%s bytes)\n' "$f" "$(stat -c %s "$base/$f")"; fi
done
if test -d "$base/build"; then printf 'T7 objects %s\n' "$(find "$base/build" -name '*.o' -type f | wc -l)"; fi
if test -s "$base/build.log"; then
 grep -E '^\[[[:space:]0-9]+%\]|^-- (Configuring|Generating|The CXX compiler)|error:|CMake Error' "$base/build.log" | tail -3 | cut -c1-230 | sed 's/^/T7 /'
fi
true
"""
args,nodes=inputs()
with connect(args) as jump:
    host=execute(jump,nodes[0],["bash","-s"],data=check.encode(),timeout=15)
print(json.dumps({"green_staging":state,"leader":host},separators=(",",":")))
