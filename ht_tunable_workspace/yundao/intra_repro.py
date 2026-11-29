"""Build a marked test driver and isolate the EP64 intra-host failure."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
os.environ["TILEXR_VALIDATION_RUN_LABEL"] = "ht-intra-57848da6"
import remote
from matrix import compile_fixture, run_group, timed_module, SHELL

ROOT = remote.root
REPO = HERE / "source"
RESUME = sys.argv[1:] == ["resume"]
AB = sys.argv[1:] == ["ab"]
HISTORICAL = sys.argv[1:] == ["historical"]
PREVIOUS = ROOT.parent / "ht-intra-57848da6-1795964544"
BUILD = (PREVIOUS if RESUME else ROOT) / "build"
PINNED = ("1a619bd8c4e7df7d267b555a06de77b6304bf005" if AB else
          "4d37ae67cf2f6baa06b3efbe65c71649a6f24203" if HISTORICAL else
          "57848da6ff1f2e6e1b7034ce9ba8fd0d7020abe1")
RESULT = {"revision": PINNED, "log_dir": str(ROOT)}



def retained_hccl():
    log = ROOT.parent / "ht-4d37ae67-ep8-hccl-1795860540/hccl-aiv-only/launch.log"
    if AB or HISTORICAL:
        existing = sorted(ROOT.parent.glob("*/hccl-aiv-only/launch.log"))
        completed = BASELINE_RESULT = None
        if not existing:
            completed = subprocess.run([sys.executable, str(HERE / "hccl_baseline.py")],
                env=dict(os.environ, TILEXR_VALIDATION_RUN_LABEL="ht-intra-hccl"), capture_output=True, timeout=460)
            message = next((line.removeprefix("TILEXR_RESULT ")
                            for line in completed.stdout.decode(errors="replace").splitlines()
                            if line.startswith("TILEXR_RESULT ")), None)
            BASELINE_RESULT = json.loads(message) if message else {"exit": completed.returncode}
            if BASELINE_RESULT.get("log_dir"):
                log = Path(BASELINE_RESULT["log_dir"]) / "hccl-aiv-only/launch.log"
        else:
            log = existing[-1]
        if not log.is_file():
            RESULT["hccl"] = BASELINE_RESULT
            raise ValueError("matching HCCL log unavailable")
    lines = log.read_text(errors="replace").splitlines()
    success = [int(m[1]) for line in lines
               if (m := re.search(r"(?:^|<stdout>:)\s*(\d+)\s*\|.*\|\s*success\s*$", line, re.I))]
    # Match the exact component and source line in green-local evidence; the
    # source file used by the official test is available on the host.
    locations = Counter()
    proc_ids = set()
    for i, line in enumerate(lines):
        if "Exec failed, ret(-1)." not in line:
            continue
        for nearby in lines[i:i + 2]:
            match = re.search(r"\[([A-Za-z_][A-Za-z0-9_.-]+),(149|385)\]", nearby)
            if match:
                locations[tuple(match.groups())] += 1
        pid = re.search(r"\[PID\s+(\d+)\]", line, re.I)
        if pid:
            proc_ids.add(pid[1])
    known_files = {}
    sdk = Path(remote.TOOLKIT)
    for name, line in locations:
        hits = list((sdk / "tools/hccl_test").rglob(name))
        if hits:
            text = hits[0].read_text(errors="replace").splitlines()
            if len(text) >= int(line):
                excerpt = " ".join(text[max(0, int(line) - 4):int(line) + 4])
                tags = [tag for tag in ("gettid", "readlink", "dmesg", "npu-smi", "exec", "popen",
                                         "gethostname", "setenv", "fork", "save", "GetHccl",
                                         "all_reduce", "HcclAllReduce", "hal", "Device")
                        if re.search(re.escape(tag), excerpt, re.I)]
                known_files[line] = tags
    # Raw log lines, process IDs and host paths remain green-local.
    RESULT["hccl"] = dict(success_sizes=success, locations=[list(loc) + [n]
        for loc, n in locations.items()], source_tags=known_files)
    if success != [8192, 16384, 32768, 65536]:
        raise ValueError("retained HCCL numerical check failed")


def instrument():
    fixture = REPO / "tests/moonep_combine_ht/integration.cpp"
    source = fixture.read_text()
    def mark(target, name, before=False):
        nonlocal source
        start = source.index("void RunDevice(")
        pos = source.index(target, start)
        at = pos if before else source.index("\n", pos) + 1
        source = source[:at] + 'std::cerr << "HT_STAGE ' + name + '" << std::endl;\n' + source[at:]
    mark('Check(aclInit(nullptr), "aclInit");', "acl_init")
    mark('Check(aclrtCreateStream(&stream), "stream");', "stream")
    mark('Check(TileXRCommInitRankWithSharedQpDomain(domain, commWorld, commRank, &comm)', "communicator")
    mark('Check(TileXRUDMARegister(comm, static_cast<GM_ADDR>(workspace.data)', "registered")
    mark('Check(TileXRMoonEpCombineHTPrepare(&c, workspace.data', "prepared")
    mark('            launch();', "kernel_submitted")
    mark('Check(aclrtSynchronizeStream(stream), "complete");', "stream_complete")
    ctor = "Fixture fixture(c);" if HISTORICAL else "Fixture fixture(c, experts, routeFile);"
    if ctor not in source:
        raise ValueError("fixture constructor missing")
    source = source.replace("        " + ctor,
                            '        std::cerr << "HT_STAGE fixture_begin" << std::endl;\n'
                            + "        " + ctor + '\n'
                            '        std::cerr << "HT_STAGE fixture_ready" << std::endl;')
    fixture.write_text(source)


def build_new():
    if (HERE / "revision.txt").read_text().strip() != PINNED:
        raise ValueError("unexpected candidate revision")
    instrument()
    driver = ROOT / "driver-link"
    (driver / "lib64").mkdir(parents=True)
    (driver / "lib64/driver").symlink_to("/usr/local/Ascend/driver/lib64/driver", target_is_directory=True)
    steps = (
        ("configure", ["cmake", "-S", str(REPO), "-B", str(BUILD), "-DCMAKE_BUILD_TYPE=Release",
                       "-DBUILD_TESTING=ON", "-DTILEXR_BUILD_COMBINE_HT=ON", "-DTILEXR_BUILD_UNITEST=OFF",
                       "-DTILEXR_COMBINE_HT_SIM_SEND=OFF", "-DTILEXR_COMBINE_HT_SST_FP32=OFF",
                       "-DASCEND_DRIVER_PATH=" + str(driver)], 65),
        ("build", ["cmake", "--build", str(BUILD), "--target", "tilexr_combine_ht_test", "-j6"], 420),
    )
    for name, args, timeout in steps:
        if not remote.command(name, SHELL + args, timeout):
            RESULT.update(stage=name, failure=remote.result.get("failure_kind"),
                          first_errors=remote.result.get("first_errors", []))
            return False
    return True


def local_return_ab(env):
    ep = BUILD / "src/ep/combine_ht"
    comm = BUILD / "src/comm"
    target = ["cmake", "--build", str(BUILD), "--target", "tilexr-ep-ht-local-return",
              "tilexr-ep-ht-final-reduce", "-j4"]
    if not remote.command("local_build_candidate", SHELL + target, 110):
        RESULT["local_ab"] = {"stage": "candidate_build", "first_errors": remote.result.get("first_errors")}
        return
    fixture = compile_fixture("multi_jetty_modules", "multi_jetty_modules.cpp", REPO, BUILD, ep,
        "tilexr-ep-ht-local-return", ("-ltilexr-ep-ht-final-reduce", "-L" + str(comm),
                                    "-Wl,-rpath," + str(comm), "-ltile-comm"))
    if not fixture:
        RESULT["local_ab"] = {"stage": "fixture_build", "first_errors": remote.result.get("first_errors")}
        return
    variants = ROOT / "variants"
    variants.mkdir()
    candidate = variants / "candidate"
    candidate.mkdir()
    for name in ("libtilexr-ep-ht-local-return.so",):
        shutil.copy2(ep / name, candidate / name)
    (candidate / "tilexr").symlink_to(ep / "tilexr", target_is_directory=True)
    source = REPO / "src/ep/combine_ht/local_return_host.cpp"
    original = source.read_text()
    fix = ('#if !defined(TILEXR_COMBINE_HT_SIM_SEND) || TILEXR_COMBINE_HT_SIM_SEND == 0\n'
           '    // Match the A5 HT pipeline\'s dynamic UB budget for the SIMT WQE builder and MTE3.\n'
           '    task.localMemorySize = kInterSendUbBytes;\n#endif\n')
    if original.count(fix) != 1:
        raise ValueError("expected single launch-config patch")
    source.write_text(original.replace(fix, "", 1))
    try:
        ok = remote.command("local_build_baseline", SHELL + target, 70)
    finally:
        source.write_text(original)
    if not ok:
        RESULT["local_ab"] = {"stage": "baseline_build", "first_errors": remote.result.get("first_errors")}
        return
    rows = RESULT["local_ab"] = {}
    libraries = os.environ.get("LD_LIBRARY_PATH", "")
    for name, library, tokens, splits in [
            ("baseline_bs32", ep, 32, 1), ("candidate_bs32", candidate, 32, 1),
            ("candidate_bs256", candidate, 256, 4)]:
        case_env = dict(env, TILEXR_UDMA_SHARED_QP_COUNT="32",
                        LD_LIBRARY_PATH=os.pathsep.join(filter(None, (str(library), libraries))))
        rows[name] = timed_module(name, lambda rank: [
            str(fixture), "return", str(rank), str(tokens), "64" if splits == 4 else "32", str(splits), "8"],
            case_env)

def run():
    if RESUME:
        snapshot = json.loads((PREVIOUS / "result.json").read_text())
        if snapshot.get("revision") != PINNED or snapshot.get("build") != "pass":
            raise ValueError("unexpected retained build")
    elif not build_new():
        return
    RESULT["build"] = "pass"
    deadline = time.monotonic() + (240 if RESUME else 0)
    while True:
        occupancy = remote.device_status()
        RESULT["devices"] = occupancy
        if occupancy["idle_devices"] == list(range(8)):
            break
        if time.monotonic() >= deadline:
            return
        print("Waiting for free NPU devices", flush=True)
        time.sleep(10)
    retained_hccl()
    rootinfo = remote.write_eid_rootinfo()
    env = dict(os.environ, TILEXR_UDMA_ROOTINFO_PATH=str(rootinfo),
               TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16")
    executable = str(BUILD / "src/moonep/combine_ht/tilexr_combine_ht_test")
    if AB:
        local_return_ab(env)
    rows = RESULT["gather"] = {}
    if HISTORICAL:
        cases = [(64, "fused", 39, 32, 8, 4), (64, "fused", 48, 256, 4, 4)]
    else:
        cases = [(world, mode, total, 32, 8, 1) for world, mode, total in
                 [(8, "fused", 32), (64, "reduce", 32), (64, "send", 32),
                  (64, "fused", 32), (64, "fused", 39)]]
    for world, mode, total, tokens, cores, rounds in cases:
        name = f"w{world}-{mode}-q{total}-t{tokens}-a{cores}"
        ranks = [0] if mode == "reduce" else list(range(8))
        def args(rank):
            return [executable, "--mode", mode, "--world", str(world), "--rank", str(rank),
                    "--device", str(rank), "--local-comm", "1", "--tokens", str(tokens), "--hidden", "128",
                    "--topk", "4", "--chunk", "32", "--splits", "4", "--reduce-begin", "8",
                    "--intra-cores", str(cores), "--reducers", "16", "--iterations", str(rounds), "--domain", "0"]
        logs, row = run_group(name, args, ranks, dict(env, TILEXR_UDMA_SHARED_QP_COUNT=str(total)), 60 if HISTORICAL else 35)
        rows[name] = row
        if logs:
            stages = [(re.findall(r"^HT_STAGE (\w+)", log, re.M) or ["none"])[-1] for log in logs]
            row["last_stages"] = dict(Counter(stages))
            row["checked_rounds"] = sum(log.count("correctness=pass") for log in logs)


try:
    run()
except (OSError, ValueError, subprocess.SubprocessError) as error:
    RESULT["error_type"] = type(error).__name__
(ROOT / "result.json").write_text(json.dumps(RESULT, indent=2) + "\n")
print("TILEXR_RESULT " + json.dumps(RESULT, ensure_ascii=True, separators=(",", ":")))
