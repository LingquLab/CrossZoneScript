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
from matrix import SHELL, timed_module

ROOT = remote.root
ORIGINAL = ROOT.parent / "ht-intra-57848da6-1795965403"
BUILD = ORIGINAL / "build"
EP = BUILD / "src/ep/combine_ht"
RESULT = {"log_dir": str(ROOT), "source_revision": "1a619bd8c4e7df7d267b555a06de77b6304bf005"}


def variants(original):
    wider = original.replace("LAUNCH_BOUND(kReturnBatchRows)", "LAUNCH_BOUND(128)", 1)
    wider = wider.replace("Simt::Dim3 {kReturnBatchRows, 1, 1}", "Simt::Dim3 {128, 1, 1}", 1)
    assert wider != original and "LAUNCH_BOUND(128)" in wider and "Simt::Dim3 {128, 1, 1}" in wider

    scalar = original.replace("#ifdef TILEXR_EP_HT_USE_SST_SEND\n    __aicore__ void FillWqeFromHeader",
                              "    __aicore__ void FillWqeFromHeader", 1)
    scalar = scalar.replace("    __aicore__ void PublishWqeSegment",
                            "#ifdef TILEXR_EP_HT_USE_SST_SEND\n    __aicore__ void PublishWqeSegment", 1)
    start = scalar.index("        auto header = headers_.Get<uint64_t>()[localPeer_ * kReturnWqeWords];")
    end = scalar.index("        constexpr uint32_t depth", start)
    scalar = scalar[:start] + '''        auto *wqes = reinterpret_cast<__ubuf__ uint64_t *>(scratch.GetPhyAddr());
        auto records = records_.Get<uint64_t>();
        for (uint32_t row = 0; row < rows; ++row) {
            const uint32_t descriptor = row * kReturnDescriptorWords;
            const uint64_t src = Signal ? localBase : localBase + records.GetValue(descriptor);
            const uint64_t dst = Signal ? remoteBase : remoteBase + records.GetValue(descriptor + 1);
            const uint32_t flag = Signal ? TileXR::TILEXR_UDMA_SQE_FLAG_ORDERED_COMPLETION :
                (row + 1 == rows ? TileXR::TILEXR_UDMA_SQE_FLAG_COMPLETION : 0);
            FillWqeFromHeader(wqes + row * kReturnWqeWords, localPeer_, head + row, flag, src, dst, bytes);
        }
        Sync<HardEvent::S_MTE3>();
''' + scalar[end:]
    return [("simt128", wider), ("scalar", scalar)]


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
    rows = RESULT["cases"] = {}
    for name, library in built:
        env = dict(base_env, LD_LIBRARY_PATH=os.pathsep.join(filter(None,
                                      (str(library), os.environ.get("LD_LIBRARY_PATH", "")))))
        rows[name] = timed_module("run-" + name, lambda rank: [str(fixture), "return", str(rank),
                                                    "32", "32", "1", "8"], env)
        if rows[name]["status"] == "pass":
            for tokens, chunk, cores in [(32, 32, 4), (256, 64, 8)]:
                label = f"{name}-{tokens}-a{cores}"
                rows[label] = timed_module("run-" + label, lambda rank: [str(fixture), "return", str(rank),
                                        str(tokens), str(chunk), "4", str(cores)], env)


try:
    run()
except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as error:
    RESULT["error_type"] = type(error).__name__
(ROOT / "result.json").write_text(json.dumps(RESULT, indent=2) + "\n")
print("TILEXR_RESULT " + json.dumps(RESULT, ensure_ascii=True, separators=(",", ":")))
