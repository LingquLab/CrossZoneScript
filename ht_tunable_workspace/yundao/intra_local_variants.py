"""Change only the native WQE builder on the retained LocalReturn reproduction."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

os.environ["TILEXR_VALIDATION_RUN_LABEL"] = "ht-intra-local-variants"
import remote
from matrix import SHELL, compile_fixture, run_group, timed_module

ROOT = remote.root
ORIGINAL = ROOT.parent / "ht-intra-57848da6-1795965403"
BUILD = ORIGINAL / "build"
EP = BUILD / "src/ep/combine_ht"
RESULT = {"log_dir": str(ROOT), "source_revision": "1a619bd8c4e7df7d267b555a06de77b6304bf005"}


def variants(original):
    post = original.index("    __aicore__ void PostBatch")
    start = original.index("        constexpr uint32_t depth", post)
    after = original.index("        head += rows;", start)
    before_sync = original.index("        Sync<HardEvent::MTE3_S>();", start)
    tag = """        auto *diag = reinterpret_cast<__gm__ uint32_t *>(
            a.status + uint64_t(localPeer_) * kFinalReduceStatusStride * sizeof(uint32_t));
        st_dev(1U, diag + 1, 0);
        st_dev(rows, diag + 2, 0);
        st_dev(uint32_t(scratch.GetPhyAddr()), diag + 3, 0);
        st_dev(head, diag + 4, 0);
        st_dev(uint32_t(sq->bufAddr % 512), diag + 5, 0);
"""
    timed = original[:start] + tag + original[start:after] + "        st_dev(2U, diag + 1, 0);\n" + original[after:]
    redirect = original[:start] + tag + """
        TileXR::UDMAMte3CopyToSq(scratch, 0U,
            reinterpret_cast<__gm__ uint8_t *>(a.workspace + signalOffset_), rows * kReturnWqeBytes);
        Sync<HardEvent::MTE3_S>();
        st_dev(2U, diag + 1, 0);
""" + original[original.index("    }\n#endif", after):]
    method = original.index("        auto header", post)
    reference = original[:method] + """
        auto records = records_.Get<uint64_t>();
        for (uint32_t row = 0; row < rows; ++row) {
            const uint64_t source = Signal ? localBase : localBase + records.GetValue(row * kReturnDescriptorWords);
            const uint64_t target = Signal ? remoteBase : remoteBase + records.GetValue(row * kReturnDescriptorWords + 1);
            const uint32_t flag = Signal ? TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION :
                TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION;
            const auto ret = TileXR::UDMAPostSend<TileXR::UDMAOpcode::WRITE, true>(udmaInfo_, scratch,
                reinterpret_cast<GM_ADDR>(target), reinterpret_cast<GM_ADDR>(source), commPeer_, qp_, bytes,
                nullptr, flag, queue_);
            if (ret != TileXR::TILEXR_UDMA_STATUS_SUCCESS) {
                Store<uint32_t>(a.status + uint64_t(localPeer_) * kFinalReduceStatusStride * sizeof(uint32_t), ret);
                break;
            }
        }
        head = queue_.Load(sq->headAddr);
        wqeCnt_[localPeer_] = queue_.Load(sq->wqeCntAddr);
""" + original[original.index("    }\n#endif", after):]
    return [("sq_trace", timed), ("workspace_trace", redirect), ("post_send_reference", reference)]


def build_variants(source):
    target = "tilexr_ep_ht_local_return_kernel"
    filename = target + ".o"
    recipe_file = EP / "CMakeFiles" / (target + ".dir") / "build.make"
    import shlex
    recipes = [line.split(" && ", 1)[1] for line in recipe_file.read_text().splitlines()
               if " && " in line and ("/bisheng " in line or "/ld.lld " in line)]
    artifact = EP / filename
    host_library = ORIGINAL / "variants/candidate/libtilexr-ep-ht-local-return.so"
    original = source.read_text()
    built = []
    try:
        for name, body in variants(original):
            directory = ROOT / name
            directory.mkdir()
            external = directory / "tilexr/kernels"
            external.mkdir(parents=True)
            shutil.copy2(host_library, directory / host_library.name)
            rel = directory / (target + "_rel.o")
            output = external / filename
            cc, link = [shlex.split(line) for line in recipes]
            cc[-1] = str(rel)
            link[link.index("-Ttext=0") + 1] = str(rel)
            link[-1] = str(output)
            source.write_text(body)
            for phase, cmd in (("compile", cc), ("link", link)):
                if not remote.command(name + "_" + phase, SHELL + cmd, 90):
                    RESULT.setdefault("build_errors", {})[name] = [phase, remote.result.get("first_errors", [])]
                    break
            else:
                built.append((name, directory))
                RESULT.setdefault("kernels", {})[name] = sha256(output.read_bytes()).hexdigest()
    finally:
        source.write_text(original)
    RESULT["original_kernel"] = sha256(artifact.read_bytes()).hexdigest()
    for run, names in [
            ("1795965931", ("simt128", "scalar")),
            ("1795966131", ("common_publish", "early_scratch", "one_bb"))]:
        old = ROOT.parent / ("ht-intra-local-variants-" + run)
        for name in names:
            directory = old / name
            artifact_path = directory / "tilexr/kernels" / filename
            if artifact_path.is_file():
                built.append((name, directory))
                RESULT.setdefault("kernels", {})[name] = sha256(artifact_path.read_bytes()).hexdigest()
    return built


def run():
    old = json.loads((ORIGINAL / "result.json").read_text())
    if old.get("revision") != RESULT["source_revision"] or old.get("hccl", {}).get("success_sizes") != [8192, 16384, 32768, 65536]:
        raise ValueError("retained baseline provenance mismatch")
    cache = (BUILD / "CMakeCache.txt").read_text()
    source = Path(re.search(r"^CMAKE_HOME_DIRECTORY:INTERNAL=(.+)$", cache, re.M).group(1))
    built = build_variants(source / "src/ep/combine_ht/local_return_worker.h")
    if not built:
        return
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
    diagnostic_source = ROOT / "multi_jetty_modules.cpp"
    fixture_source = (Path(__file__).resolve().parent / diagnostic_source.name).read_text()
    guard = '        Check(aclrtSynchronizeStream(stream), "LocalReturn synchronize");'
    fixture_source = fixture_source.replace(guard, """        const auto syncRc = aclrtSynchronizeStream(stream);
        const auto copied = aclrtMemcpy(codes.data(), status.size, status.ptr, status.size, ACL_MEMCPY_DEVICE_TO_HOST);
        std::cout << "HT_DIAG " << syncRc << ' ' << copied;
        if (copied == ACL_SUCCESS) {
            for (auto value : codes) {
                std::cout << ' ' << value;
            }
        }
        std::cout << std::endl;
        return;""", 1)
    diagnostic_source.write_text(fixture_source)
    import matrix
    matrix.HERE = ROOT
    diag_fixture = compile_fixture("diag_fixture", diagnostic_source.name, source, BUILD, EP,
        "tilexr-ep-ht-local-return", ("-ltilexr-ep-ht-final-reduce", "-L" + str(BUILD / "src/comm"),
                                    "-Wl,-rpath," + str(BUILD / "src/comm"), "-ltile-comm"))
    rows = RESULT["cases"] = {}
    builtin = [("ub_only", ORIGINAL / "variants/candidate")]
    for name, library in builtin + built:
        env = dict(base_env, LD_LIBRARY_PATH=os.pathsep.join(filter(None,
                                      (str(library), os.environ.get("LD_LIBRARY_PATH", "")))))
        lib = library / "libtilexr-ep-ht-local-return.so"
        preload = ["env", "LD_PRELOAD=" + str(lib)]
        resolved = subprocess.run(SHELL + preload + ["ldd", str(fixture)], env=env,
                                  capture_output=True, text=True, timeout=15)
        selected = re.search(r"libtilexr-ep-ht-local-return.so => (\S+)", resolved.stdout)
        if str(lib) not in resolved.stdout:
            rows[name] = {"status": "host_library_mismatch", "ldd_exit": resolved.returncode,
                          "found_local_library": bool(selected)}
            continue
        if name not in ("sq_trace", "workspace_trace"):
            rows[name] = timed_module("run-" + name, lambda rank:
                preload + [str(fixture), "return", str(rank), "32", "32", "1", "8"], env)
            rows[name]["provenance"] = "preload_verified"
            if rows[name]["status"] == "pass":
                for tokens, chunk, cores in [(32, 32, 4), (256, 64, 8)]:
                    label = f"{name}-{tokens}-a{cores}"
                    rows[label] = timed_module("run-" + label, lambda rank: preload + [
                        str(fixture), "return", str(rank), str(tokens), str(chunk), "4", str(cores)], env)
                return
        elif diag_fixture:
            logs, row = run_group("run-" + name, lambda rank:
                preload + [str(diag_fixture), "return", str(rank), "32", "32", "1", "8"], range(8), env, 30, barriers=True)
            rows[name] = row
            diagnostic = [list(map(int, m[1].split())) for log in (logs or []) if (m := re.search(r"^HT_DIAG (.*)$", log, re.M))]
            row["runtime_codes"] = [values[:2] for values in diagnostic]
            row["rank0_sample"] = [diagnostic[0][i:i + 6] for i in range(2, len(diagnostic[0]), 8)] if diagnostic else []



try:
    run()
except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as error:
    RESULT["error_type"] = type(error).__name__
(ROOT / "result.json").write_text(json.dumps(RESULT, indent=2) + "\n")
print("TILEXR_RESULT " + json.dumps(RESULT, ensure_ascii=True, separators=(",", ":")))
