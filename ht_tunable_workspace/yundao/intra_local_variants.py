"""Change only the native WQE builder on the retained LocalReturn reproduction."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import time

os.environ["TILEXR_VALIDATION_RUN_LABEL"] = "ht-intra-local-variants"
import remote
from matrix import SHELL, timed_module

ROOT = remote.root
ORIGINAL = ROOT.parent / "ht-intra-57848da6-1795965403"
BUILD = ORIGINAL / "build"
EP = BUILD / "src/ep/combine_ht"
RESULT = {"log_dir": str(ROOT), "source_revision": "1a619bd8c4e7df7d267b555a06de77b6304bf005"}


def run():
    old = json.loads((ORIGINAL / "result.json").read_text())
    if old.get("revision") != RESULT["source_revision"] or old.get("hccl", {}).get("success_sizes") != [8192, 16384, 32768, 65536]:
        raise ValueError("retained baseline provenance mismatch")
    candidates = [("original_host", EP, 32, 32, 1, 8, 32),
                  ("fixed_bs32", ORIGINAL / "variants/candidate", 32, 32, 1, 8, 32),
                  ("fixed_bs32_direct", ORIGINAL / "variants/candidate", 32, 32, 4, 8, 39),
                  ("fixed_bs256_direct", ORIGINAL / "variants/candidate", 256, 64, 4, 4, 39)]
    filename = "libtilexr-ep-ht-local-return.so"
    kernel = "tilexr/kernels/tilexr_ep_ht_local_return_kernel.o"
    RESULT["artifacts"] = {
        name: {"host_sha256": sha256((library / filename).read_bytes()).hexdigest(),
               "kernel_sha256": sha256((library / kernel).read_bytes()).hexdigest()}
        for name, library in [("original", EP), ("fixed", ORIGINAL / "variants/candidate")]
    }
    if RESULT["artifacts"]["original"]["kernel_sha256"] != RESULT["artifacts"]["fixed"]["kernel_sha256"]:
        raise ValueError("kernel objects differ")
    if RESULT["artifacts"]["original"]["host_sha256"] == RESULT["artifacts"]["fixed"]["host_sha256"]:
        raise ValueError("host libraries are identical")
    deadline = time.monotonic() + 120
    while True:
        state = remote.device_status()
        RESULT["devices"] = state
        if state["idle_devices"] == list(range(8)) or time.monotonic() >= deadline:
            break
        print("Waiting for local-return slots", flush=True)
        time.sleep(10)
    if state["idle_devices"] != list(range(8)):
        return
    rootinfo = remote.write_eid_rootinfo()
    base_env = dict(os.environ, TILEXR_UDMA_ROOTINFO_PATH=str(rootinfo),
                    TILEXR_UDMA_SHARED_QP_COUNT="32", TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16")
    fixture = ORIGINAL / "multi_jetty_modules"
    rows = RESULT["cases"] = {}
    for name, library, tokens, chunk, splits, cores, qps in candidates:
        lib = library / filename
        preload = ["env", "LD_PRELOAD=" + str(lib)]
        env = dict(base_env, TILEXR_UDMA_SHARED_QP_COUNT=str(qps))
        resolved = subprocess.run(SHELL + preload + ["ldd", str(fixture)], env=env,
                                  capture_output=True, text=True, timeout=15)
        if str(lib) not in resolved.stdout:
            rows[name] = {"status": "host_library_mismatch", "ldd_exit": resolved.returncode}
            continue
        rows[name] = timed_module("run-" + name, lambda rank: preload + [
            str(fixture), "return", str(rank), str(tokens), str(chunk), str(splits), str(cores)], env)
        rows[name]["provenance"] = "preload_verified"



try:
    run()
except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as error:
    RESULT["error_type"] = type(error).__name__
(ROOT / "result.json").write_text(json.dumps(RESULT, indent=2) + "\n")
print("TILEXR_RESULT " + json.dumps(RESULT, ensure_ascii=True, separators=(",", ":")))
