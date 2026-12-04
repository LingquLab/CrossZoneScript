"""Compare ELF stack metadata and isolate registration on one idle card."""
import read_progress

read_progress.DEPLOYMENT = "/var/tmp/tilexr-ep16-1fe52041/sleepat-0012a68-45a8894cba"
read_progress.PROBE = r"""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import tempfile

root = Path(sys.argv[1])
elf_path = "build/src/ep/combine_ht/tilexr/kernels/tilexr_ep_combine_ht_pipeline_kernel.o"
baseline = root.with_name("sleepat-24ef327-a8dde2a7c6") / elf_path
candidate = root / elf_path

def inspect(path):
    data = path.read_bytes()
    if data[:6] != b"\x7fELF\x02\x01":
        raise ValueError("expected a little-endian ELF64 object")
    header = struct.unpack_from("<16sHHIQQQIHHHHHH", data)
    offset, size, count, names_index = header[6], header[11], header[12], header[13]
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, offset + i * size) for i in range(count)]
    names = sections[names_index]
    strings = data[names[4]:names[4] + names[5]]
    result = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "meta": {}}
    for section in sections:
        name = strings[section[0]:].split(b"\0", 1)[0].decode()
        if name == ".text":
            result["text_bytes"] = section[5]
        if not name.startswith(".ascend.meta."):
            continue
        payload = data[section[4]:section[4] + section[5]]
        entries = {}
        cursor = 0
        while cursor + 4 <= len(payload):
            tag, length = struct.unpack_from("<HH", payload, cursor)
            cursor += 4
            if cursor + length > len(payload):
                raise ValueError("ELF meta entry runs past the section")
            if tag == 8:
                entries["min_stack"] = int.from_bytes(payload[cursor:cursor + length], "little")
            entries.setdefault("tags", []).append([tag, length])
            cursor += length
        result["meta"][name[len(".ascend.meta."):]] = entries
    return result

metadata = {key: inspect(path) for key, path in (("baseline", baseline), ("candidate", candidate))}
occ = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", "0"],
                     capture_output=True, text=True, timeout=10, check=True).stdout
if re.search(r"Process id\s*:", occ) or not re.search(r"NPU ID\s*:\s*0(?:\s|$)", occ):
    print(json.dumps({"metadata": metadata, "registration": "device 0 busy or indeterminate"}))
    sys.exit(0)

source = '''
#include <acl/acl.h>
#include <runtime/kernel.h>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <vector>
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    int status = aclInit(argv[2][0] == '-' ? nullptr : argv[2]);
    std::printf("probe aclInit=%d\\n", status);
    if (status) return 3;
    status = aclrtSetDevice(0);
    std::printf("probe aclrtSetDevice=%d\\n", status);
    if (status) return 4;
    std::ifstream input(argv[1], std::ios::binary);
    std::vector<char> data((std::istreambuf_iterator<char>(input)), {});
    if (data.empty()) return 5;
    rtDevBinary_t binary{};
    binary.magic = RT_DEV_BINARY_MAGIC_ELF_AIVEC;
    binary.data = data.data();
    binary.length = data.size();
    void *handle = nullptr;
    const auto result = rtDevBinaryRegister(&binary, &handle);
    std::printf("probe rtDevBinaryRegister=%d handle=%s\\n", result, handle ? "present" : "null");
    if (result) {
        const char *message = aclGetRecentErrMsg();
        std::printf("probe recent=%.350s\\n", message ? message : "");
    }
    if (handle) rtDevBinaryUnRegister(handle);
    aclrtResetDevice(0);
    aclFinalize();
    return 0;
}
'''
toolkit = Path("/usr/local/Ascend/cann-9.2.0")
arch = toolkit / (platform.machine() + "-linux")
shell = 'source "$1" >/dev/null 2>&1 && shift && exec "$@"'
with tempfile.TemporaryDirectory(prefix="tilexr-elf-probe-") as tmp:
    cpp = Path(tmp, "probe.cpp")
    binary = Path(tmp, "probe")
    cpp.write_text(source)
    compile_cmd = [
        "g++", "-std=c++14", str(cpp), "-o", str(binary),
        *["-I" + str(arch / sub) for sub in ("include", "pkg_inc", "pkg_inc/runtime")],
        "-L" + str(arch / "lib64"), "-lruntime", "-lascendcl",
    ]
    wrapper = ["bash", "-c", shell, "--", str(toolkit / "set_env.sh")]
    build = subprocess.run(wrapper + compile_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=30)
    if build.returncode:
        print(json.dumps({"metadata": metadata, "stage": "probe_compile", "error": build.stdout[-1250:]}))
        sys.exit(1)
    minimum = max((entry.get("min_stack", 0) for entry in metadata["candidate"]["meta"].values()), default=0)
    larger_stack = max(65536, (minimum + 16383) // 16384 * 16384)
    if larger_stack > 262144:
        raise ValueError("unexpected candidate stack request")
    config = Path(tmp, "acl-stack.json")
    config.write_text(json.dumps({"StackSize": {"aicore_stack_size": larger_stack}}))
    padded = Path(tmp, "baseline-padded.o")
    original = baseline.read_bytes()
    padded.write_bytes(original + bytes(max(0, candidate.stat().st_size - len(original))))
    env = dict(os.environ, ASCEND_GLOBAL_LOG_LEVEL="3", ASCEND_SLOG_PRINT_TO_STDOUT="1",
               ASCEND_LOG_PRINT_TO_STDOUT="1")
    registration = {}
    for label, path, setting in (("baseline", baseline, "-"), ("baseline_padded", padded, "-"),
                                 ("candidate", candidate, "-"), ("candidate_more_stack", candidate, str(config))):
        obs = subprocess.run(wrapper + [str(binary), str(path), setting], capture_output=True, text=True,
                             errors="replace", timeout=20, env=env)
        lines = (obs.stdout + "\n" + obs.stderr).splitlines()
        selected = [re.sub(r"[\x00-\x1f\x7f]", " ", line)[:420] for line in lines
                    if line.startswith("probe ") or re.search(
                        r"min stack size|configured stack|Get 64bit|elfData->text_size|parse ratio failed|"
                        r"Unsupported schedMode|cached parameter count|kernels_ cannot", line, re.I)]
        registration[label] = {"process_exit": obs.returncode, "lines": selected[:10]}
    print(json.dumps({"metadata": metadata, "stack_trial_bytes": larger_stack, "registration": registration}))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main(timeout=150))
