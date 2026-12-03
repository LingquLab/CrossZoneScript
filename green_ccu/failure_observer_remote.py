"""在本轮目录编译原用例的独立诊断副本，候选源码、SDK 和 kernel 均不修改。"""
import base64
import hashlib
from pathlib import Path
import subprocess


def _build_failure_observer(root, prefix, run, env):
    build = run / "observer-build"
    build.mkdir(exist_ok=False)
    original = (root / "tests/ccu/ccu_routed_send.cpp").read_text(encoding="utf-8")
    register_at = '            Check(ret,"mission");'
    capture_at = 'TileXRCcuSendCompletion completion;ret=TileXRCcuWait(owned.context,30000,&completion);'
    assert original.count(register_at) == original.count(capture_at) == 1
    header = build / "failure_observer.h"
    header.write_bytes(base64.b64decode(FAILURE_OBSERVER_SOURCE))
    code = original.replace(register_at, register_at + '\n            Check(CcuFailureObserver::Install(),"observer registration");')
    code = '#include "failure_observer.h"\n' + code.replace(capture_at, capture_at + '\n                try { CcuFailureObserver::Capture(owned.context,rank,ret); } catch (...) { std::cerr<<"ccu_failure_snapshot_failed rank="<<rank<<std::endl; }')
    source = build / "ccu_routed_send_observed.cpp"
    source.write_text(code, encoding="utf-8")
    cann = Path("/usr/local/Ascend/cann-9.2.0")
    includes = [root / "src/comm", root / "include", prefix / "include", cann / "aarch64-linux/include",
        cann / "aarch64-linux/pkg_inc", cann / "aarch64-linux/pkg_inc/runtime",
        cann / "aarch64-linux/pkg_inc/runtime/runtime", cann / "aarch64-linux/include/experiment",
        cann / "aarch64-linux/include/experiment/runtime"]
    libs = [prefix / "lib64", cann / "aarch64-linux/lib64", Path("/usr/local/Ascend/driver/lib64/driver")]
    binary = build / "ccu_routed_send_observed"
    # 候选 SDK 为该宏启用了 planner 的内部字段，诊断副本须使用同一 context 布局。
    argv = ["g++", "-O2", "-std=c++17", "-DTILEXR_CCU_TESTING=1", str(source)]
    argv += ["-I" + str(path) for path in includes] + ["-L" + str(path) for path in libs]
    argv += ["-Wl,-rpath," + str(path) for path in libs]
    argv += ["-ltile-comm", "-lascendcl", "-lruntime", "-lascend_hal", "-ldl", "-pthread", "-o", str(binary)]
    with (build / "build.log").open("wb") as log:
        built = subprocess.run(argv, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=55)
    assert built.returncode == 0, "observer compilation failed; no workload launched; inspect observer-build/build.log"
    report["failureObserver"] = {"enabled": True, "binarySha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "originalCaseSha256": hashlib.sha256(original.encode()).hexdigest(), "caseArgumentsUnchanged": True,
        "kernelUnchanged": True, "sdkUnchanged": True, "snapshotBeforeNativeClose": True}
    return binary
