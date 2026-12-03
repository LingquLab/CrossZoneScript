"""在本轮目录编译原用例的独立诊断副本，候选源码、SDK 和 kernel 均不修改。"""
import base64
import hashlib
from pathlib import Path
import subprocess


def _main_source_pipeline(original):
    """只把 HBM 源传输的 Loop 包装改成同一 SourceBody 的顺序调用。"""
    first = original.index("    void SourceLoop(")
    last = original.index("    unsigned MsOperand(", first)
    code = original[:first] + "    void SourceLoop(unsigned phase, unsigned lane, unsigned count) {\n        SourceBody(phase, lane, count);\n    }\n" + original[last:]
    first = code.index("    void SourceAllHbm(")
    last = code.index("    void Forward(", first)
    section = code[first:last]
    begin = section.index("            const size_t launch = b.words.size();")
    tail = "            b.Patch(skip, branch, b.words.size());"
    end = section.index(tail, begin) + len(tail)
    section = section[:begin] + "            for (unsigned lane = 0; lane < peers; ++lane) SourceBody(phase, lane, count);" + section[end:]
    code = code[:first] + section + code[last:]
    emit_at = "    *output = std::move(code.words);"
    assert code.count(emit_at) == 1
    code = code.replace(emit_at, emit_at + '\n    unsigned nativeLoops=0;\n    for (const auto& instruction : *output) { const auto opcode=instruction.words[0]&65535U; nativeLoops += opcode==0x800U || opcode==0x801U; }\n    std::fprintf(stderr,"ccu_source_execution {\\\"mode\\\":\\\"main\\\",\\\"nativeLoopInstructions\\\":%u}\\n",nativeLoops);\n    if (nativeLoops) return TILEXR_ERROR_NOT_SUPPORT;\n    ccu_diagnostic_main_source_selected=true;')
    return '#include <cstdio>\nstatic bool ccu_diagnostic_main_source_selected=false;\nextern "C" bool tilexr_diagnostic_main_source_used() { return ccu_diagnostic_main_source_selected; }\n' + code


def _build_failure_observer(root, prefix, run, env, source_execution="native_loop"):
    assert source_execution in ("native_loop", "main")
    build = run / "observer-build"
    build.mkdir(exist_ok=False)
    original = (root / "tests/ccu/ccu_routed_send.cpp").read_text(encoding="utf-8")
    register_at = '            Check(ret,"mission");'
    capture_at = 'TileXRCcuSendCompletion completion;ret=TileXRCcuWait(owned.context,30000,&completion);'
    assert original.count(register_at) == original.count(capture_at) == 1
    header = build / "failure_observer.h"
    header.write_bytes(base64.b64decode(FAILURE_OBSERVER_SOURCE))
    code = original.replace(register_at, register_at + '\n            Check(CcuFailureObserver::Install(),"observer registration");')
    if source_execution == "main":
        code = 'extern "C" bool tilexr_diagnostic_main_source_used();\n' + code.replace(register_at,
            register_at + '\n            if (!tilexr_diagnostic_main_source_used()) throw std::runtime_error("diagnostic generator was not selected; no batch armed");')
    code = '#include "failure_observer.h"\n' + code.replace(capture_at, capture_at + '\n                try { CcuFailureObserver::Capture(owned.context,rank,ret); } catch (...) { std::cerr<<"ccu_failure_snapshot_failed rank="<<rank<<std::endl; }')
    source = build / "ccu_routed_send_observed.cpp"
    source.write_text(code, encoding="utf-8")
    cann = Path("/usr/local/Ascend/cann-9.2.0")
    includes = [root / "src/comm", root / "src/comm/ccu/host", root / "include", prefix / "include", cann / "aarch64-linux/include",
        cann / "aarch64-linux/pkg_inc", cann / "aarch64-linux/pkg_inc/runtime",
        cann / "aarch64-linux/pkg_inc/runtime/runtime", cann / "aarch64-linux/include/experiment",
        cann / "aarch64-linux/include/experiment/runtime"]
    libs = [prefix / "lib64", cann / "aarch64-linux/lib64", Path("/usr/local/Ascend/driver/lib64/driver")]
    binary = build / "ccu_routed_send_observed"
    # 候选 SDK 为该宏启用了 planner 的内部字段，诊断副本须使用同一 context 布局。
    argv = ["g++", "-O2", "-std=c++17", "-DTILEXR_CCU_TESTING=1", str(source)]
    if source_execution == "main":
        pipeline = build / "routed_pipeline_main.cpp"
        pipeline.write_text(_main_source_pipeline((root / "src/comm/ccu/host/tilexr_ccu_routed_pipeline.cpp").read_text(encoding="utf-8")), encoding="utf-8")
        argv += [str(pipeline), "-DTILEXR_CCU_DIAGNOSTIC_MAIN_SOURCE=1", "-Wl,--export-dynamic"]
    argv += ["-I" + str(path) for path in includes] + ["-L" + str(path) for path in libs]
    argv += ["-Wl,-rpath," + str(path) for path in libs]
    argv += ["-ltile-comm", "-lascendcl", "-lruntime", "-lascend_hal", "-ldl", "-pthread", "-o", str(binary)]
    with (build / "build.log").open("wb") as log:
        built = subprocess.run(argv, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=55)
    assert built.returncode == 0, "observer compilation failed; no workload launched; inspect observer-build/build.log"
    report["failureObserver"] = {"enabled": True, "binarySha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "originalCaseSha256": hashlib.sha256(original.encode()).hexdigest(), "caseArgumentsUnchanged": True,
        "kernelUnchanged": True, "sdkLibraryUnchanged": True, "sourceExecution": source_execution,
        "snapshotBeforeNativeClose": True, "unmodifiedCandidate": source_execution == "native_loop"}
    return binary
