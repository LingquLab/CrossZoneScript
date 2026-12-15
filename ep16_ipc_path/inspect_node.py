"""Read target SDK contracts and dynamic symbols; never initialize an NPU."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re

root = Path(os.environ["ASCEND_HOME_PATH"])
header = root / "include/acl/acl_rt.h"
source = header.read_text(errors="replace")
names = ["aclrtIpcMemGetExportKey", "aclrtIpcMemClose", "aclrtIpcMemImportByKey",
         "aclrtIpcMemSetImportPid", "aclrtIpcMemSetAttr",
         "aclrtIpcMemImportPidInterServer", "aclrtDeviceGetBareTgid",
         "aclrtGetDeviceInfo", "aclrtGetDevicePhyIdByIndex"]
declarations = {}
for name in names:
    match = re.search(r"ACL_FUNC_VISIBILITY[^;\n]*\b" + name + r"\([^;]*;", source)
    if match:
        declarations[name] = " ".join(match.group().split())
macros = [line.strip() for line in source.splitlines()
          if line.startswith("#define ACL_RT_IPC_MEM_")]
struct = re.search(r"typedef struct\s*\{[^{}]*\}\s*aclrtServerPid;", source)
assert struct and len(struct.group().splitlines()) < 10
assert "aclrtIpcMemSetAttr" in declarations
runtime_declarations = {}
runtime_names = ["rtDeviceGetBareTgid", "rtGetDeviceInfo", "rtIpcCloseMemory",
                 "rtIpcDestroyMemoryName", "rtIpcSetMemoryName"]
for path in sorted((root / "include").glob("runtime/**/*.h")):
    text = path.read_text(errors="replace")
    for name in runtime_names:
        match = re.search(r"[^\n;{}]*\b" + name + r"\([^;{}]*;", text)
        if match:
            runtime_declarations[name] = " ".join(match.group().split())
symbols = {}
for library in ["libascendcl.so", "libruntime.so"]:
    handle = ctypes.CDLL(library)
    symbols[library] = {name: hasattr(handle, name) for name in names + runtime_names}
record = dict(node=int(os.environ["EP16_NODE"]), sdk=str(root),
              header_sha256=hashlib.sha256(header.read_bytes()).hexdigest(),
              declarations=declarations, macros=macros,
              server_pid_struct=struct.group(), runtime_declarations=runtime_declarations,
              symbols=symbols, npu_initialized=False)
destination = Path("/dev/shm/ep16-send-4abdd6b8-v1-node" + os.environ["EP16_NODE"])
(destination / "ipc-api-inspect.json").write_text(json.dumps(record, indent=2))
print(json.dumps(record))
